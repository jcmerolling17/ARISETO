"""Past harvests (Phase 16): blocking rules, warnings with "save anyway", owners only, admin
counts, deletion with the member's account, the anonymized export, and proof that they change
nothing else (crop cycles, tasks, notifications, totals, reports)."""

import csv
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from app import cli
from app.core.seasons import philippine_today
from app.db.session import engine
from app.models import (
    Crop,
    CropActivity,
    CropCycle,
    Expense,
    FarmAssignment,
    HarvestRecord,
    Notification,
    PastHarvest,
    User,
)
from app.models.enums import CropSeason, FarmRole
from app.services import past_harvest_service
from app.services.past_harvest_service import EXPORT_COLUMNS
from tests.conftest import (
    MEMBER_PASSWORD,
    OUTSIDER_MOBILE,
    FarmSetup,
    auth_header,
    create_active_member,
    login_token,
)

TODAY = date(2026, 12, 15)
SECOND_OWNER_MOBILE = "+639173333333"


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(past_harvest_service, "philippine_today", lambda: TODAY)


@pytest.fixture
def crop_ids(db) -> dict[str, int]:
    return {crop.crop_name: crop.crop_id for crop in db.scalars(select(Crop))}


@pytest.fixture
def second_owner_token(client: TestClient, db, farm: FarmSetup) -> str:
    owner = create_active_member(
        db,
        first_name="Lorna",
        last_name="Bautista",
        mobile_no=SECOND_OWNER_MOBILE,
        email="lorna@example.com",
        member_no="MPMPC-0055",
    )
    db.add(FarmAssignment(farm_id=farm.farm_id, user_id=owner.user_id, role_on_farm=FarmRole.OWNER))
    db.commit()
    return login_token(client, SECOND_OWNER_MOBILE, MEMBER_PASSWORD)


@pytest.fixture
def body(farm: FarmSetup, crop_ids, variety_ids):
    """A record with no warnings: rice RC-402 (110 days) on Field B, planted June 2023 and
    harvested October 2023, 4 tons from 1 hectare."""

    def build(**overrides) -> dict:
        record = {
            "field_id": farm.field_ids["Field B"],
            "crop_id": crop_ids["Rice"],
            "variety_id": variety_ids["RC-402"],
            "area_planted_ha": 1,
            "planted_month": "2023-06",
            "harvested_month": "2023-10",
            "amount": 4000,
            "amount_unit": "kg",
            "data_source": "written_record",
        }
        record.update(overrides)
        return record

    return build


def post(client: TestClient, token: str, farm_id: int, record: dict):
    return client.post(
        f"/api/v1/farms/{farm_id}/past-harvests", json=record, headers=auth_header(token)
    )


def code(response) -> str:
    return response.json()["detail"]["code"]


def warning_codes(response) -> list[str]:
    return [warning["code"] for warning in response.json()["detail"]["warnings"]]


# ---------- Saving ----------


def test_kg_record(client: TestClient, db, member_token: str, farm: FarmSetup, body) -> None:
    response = post(
        client,
        member_token,
        farm.farm_id,
        body(fertilizer_bags=6, total_cost_php=35000, notes="  Good rain  "),
    )
    assert response.status_code == 201
    item = response.json()
    assert item["field_name"] == "Field B"
    assert (item["crop_name"], item["variety_name"]) == ("Rice", "RC-402")
    assert (item["planted_month"], item["harvested_month"]) == ("2023-06", "2023-10")
    assert (item["season"], item["season_year"]) == ("wet", 2023)
    assert (item["amount"], item["amount_unit"], item["kg_per_sack"]) == (4000, "kg", None)
    assert (item["quantity_kg"], item["yield_t_ha"]) == (4000, 4.0)
    assert (item["fertilizer_bags"], item["total_cost_php"]) == (6, 35000)
    assert item["notes"] == "Good rain"
    record = db.get(PastHarvest, item["past_harvest_id"])
    assert record.recorded_by == db.scalar(
        select(User.user_id).where(User.mobile_no == "+639171234567")
    )


def test_sacks_convert_to_kg(client: TestClient, member_token: str, farm: FarmSetup, body) -> None:
    item = post(
        client, member_token, farm.farm_id, body(amount=80, amount_unit="sack", kg_per_sack=48.5)
    ).json()
    assert (item["amount"], item["amount_unit"], item["kg_per_sack"]) == (80, "sack", 48.5)
    assert item["quantity_kg"] == 3880
    assert item["yield_t_ha"] == 3.88


def test_other_or_not_sure_variety(
    client: TestClient, member_token: str, farm: FarmSetup, body
) -> None:
    response = post(client, member_token, farm.farm_id, body(variety_id=None))
    assert response.status_code == 201
    assert (response.json()["variety_id"], response.json()["variety_name"]) == (None, None)


def test_dry_season_is_named_by_its_first_year(
    client: TestClient, member_token: str, farm: FarmSetup, body
) -> None:
    item = post(
        client, member_token, farm.farm_id, body(planted_month="2023-01", harvested_month="2023-05")
    ).json()
    assert (item["season"], item["season_year"]) == ("dry", 2022)


def test_list_newest_harvest_first(
    client: TestClient, member_token: str, farm: FarmSetup, body
) -> None:
    for planted, harvested in (("2022-06", "2022-10"), ("2024-06", "2024-10")):
        record = body(planted_month=planted, harvested_month=harvested)
        assert post(client, member_token, farm.farm_id, record).status_code == 201
    response = client.get(
        f"/api/v1/farms/{farm.farm_id}/past-harvests", headers=auth_header(member_token)
    )
    assert [item["harvested_month"] for item in response.json()] == ["2024-10", "2022-10"]


# ---------- Blocking rules ----------


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({"crop_id": 999}, "crop_not_found"),
        ({"variety_id": "NK6410"}, "variety_not_found"),  # a corn variety on a rice record
        ({"variety_id": 99999}, "variety_not_found"),
        ({"area_planted_ha": 1.2501}, "area_exceeds_field"),
        ({"planted_month": "2019-08", "harvested_month": "2019-12"}, "month_out_of_range"),
        ({"planted_month": "2026-09", "harvested_month": "2027-01"}, "harvest_in_future"),
        ({"harvested_month": "2023-06"}, "harvest_not_after_planting"),
        ({"harvested_month": "2023-05"}, "harvest_not_after_planting"),
        ({"planted_month": "2022-01", "harvested_month": "2023-02"}, "months_too_far_apart"),
        ({"amount_unit": "sack"}, "kg_per_sack_required"),
        ({"kg_per_sack": 50}, "kg_per_sack_not_allowed"),
        ({"amount_unit": "sack", "kg_per_sack": 4.99}, "kg_per_sack_out_of_range"),
        ({"amount_unit": "sack", "kg_per_sack": 100.01}, "kg_per_sack_out_of_range"),
    ],
)
def test_blocking_rules(
    client: TestClient, db, member_token: str, farm: FarmSetup, body, variety_ids, change, expected
) -> None:
    if change.get("variety_id") in variety_ids:
        change = {**change, "variety_id": variety_ids[change["variety_id"]]}
    response = post(client, member_token, farm.farm_id, body(confirm=True, **change))
    assert response.status_code == 422
    assert code(response) == expected
    assert db.scalar(select(func.count()).select_from(PastHarvest)) == 0


def test_field_must_be_on_the_farm(
    client: TestClient, member_token: str, farm: FarmSetup, other_farm: FarmSetup, body
) -> None:
    response = post(
        client, member_token, farm.farm_id, body(field_id=other_farm.field_ids["Field A"])
    )
    assert (response.status_code, code(response)) == (422, "field_not_in_farm")


@pytest.mark.parametrize(
    "change",
    [
        {"planted_month": "2019-11", "harvested_month": "2020-01"},  # earliest harvest month
        {"planted_month": "2026-08", "harvested_month": "2026-12"},  # the current month
        {"amount": 800, "amount_unit": "sack", "kg_per_sack": 5},
        {"amount": 40, "amount_unit": "sack", "kg_per_sack": 100},
    ],
)
def test_limits_are_allowed(
    client: TestClient, member_token: str, farm: FarmSetup, body, change
) -> None:
    response = post(client, member_token, farm.farm_id, body(confirm=True, **change))
    assert response.status_code == 201


@pytest.mark.parametrize(
    "change",
    [
        {"area_planted_ha": 0},
        {"amount": 0},
        {"amount_unit": "liter"},
        {"planted_month": "2023-13"},
        {"planted_month": "2023-06-01"},
        {"data_source": "guess"},
        {"fertilizer_bags": -1},
        {"fertilizer_bags": 1000},
        {"fertilizer_bags": 2.5},
        {"total_cost_php": 0},
        {"notes": "x" * 501},
        {"farm_name": "not a field"},
    ],
)
def test_invalid_values(
    client: TestClient, member_token: str, farm: FarmSetup, body, change
) -> None:
    assert post(client, member_token, farm.farm_id, body(**change)).status_code == 422


def test_database_checks() -> None:
    """The table itself refuses what the API blocks."""
    insert = (
        "INSERT INTO past_harvest (field_id, recorded_by, crop_id, area_planted_ha, "
        "planted_month, harvested_month, season, season_year, amount, amount_unit, kg_per_sack, "
        "data_source) VALUES (1, 1, 1, 1, {planted}, {harvested}, 'wet', 2023, 10, {unit}, {kg}, "
        "'memory')"
    )
    good = {"planted": "'2023-06-01'", "harvested": "'2023-10-01'", "unit": "'kg'", "kg": "NULL"}
    for change in (
        {"kg": "50"},
        {"unit": "'sack'"},
        {"unit": "'sack'", "kg": "101"},
        {"unit": "'liter'"},
        {"harvested": "'2023-10-02'"},
        {"harvested": "'2023-06-01'"},
        {"harvested": "'2024-07-01'"},
        {"planted": "'2019-08-01'", "harvested": "'2019-12-01'"},
    ):
        with engine.connect() as connection, pytest.raises(IntegrityError) as error:
            connection.execute(text(insert.format(**{**good, **change})))
        assert "ck_past_harvest" in str(error.value.orig)


# ---------- Warnings ----------


@pytest.mark.parametrize(
    ("change", "t_ha"),
    [({"amount": 900}, 0.9), ({"amount": 10100}, 10.1)],
)
def test_unusual_yield_warns_and_can_be_saved(
    client: TestClient, db, member_token: str, farm: FarmSetup, body, change, t_ha
) -> None:
    response = post(client, member_token, farm.farm_id, body(**change))
    assert (response.status_code, code(response)) == (409, "confirm_warnings")
    assert response.json()["detail"]["warnings"] == [
        {"code": "yield_unusual", "t_ha": t_ha, "crop": "Rice", "low": 1.0, "high": 10.0}
    ]
    assert db.scalar(select(func.count()).select_from(PastHarvest)) == 0
    saved = post(client, member_token, farm.farm_id, body(confirm=True, **change))
    assert saved.status_code == 201


@pytest.mark.parametrize(("amount", "warns"), [(1000, False), (10000, False), (30100, True)])
def test_yield_limits_per_crop(
    client: TestClient, member_token: str, farm: FarmSetup, body, crop_ids, amount, warns
) -> None:
    crop = "Onion" if warns else "Corn"
    response = post(
        client,
        member_token,
        farm.farm_id,
        body(crop_id=crop_ids[crop], variety_id=None, amount=amount),
    )
    assert (response.status_code == 409) is warns


def test_unusual_duration_warns(
    client: TestClient, member_token: str, farm: FarmSetup, body
) -> None:
    # RC-402 takes 110 days; January to September is 243 days, more than 60 days off.
    response = post(
        client, member_token, farm.farm_id, body(planted_month="2023-01", harvested_month="2023-09")
    )
    assert warning_codes(response) == ["duration_unusual"]
    assert response.json()["detail"]["warnings"][0] == {
        "code": "duration_unusual",
        "months": 8,
        "days": 110,
        "variety": "RC-402",
    }


def test_duration_within_60_days_does_not_warn(
    client: TestClient, member_token: str, farm: FarmSetup, body
) -> None:
    # June to November is 153 days, 43 more than RC-402's 110.
    response = post(client, member_token, farm.farm_id, body(harvested_month="2023-11"))
    assert response.status_code == 201


def test_duplicate_warns(client: TestClient, member_token: str, farm: FarmSetup, body) -> None:
    assert post(client, member_token, farm.farm_id, body()).status_code == 201
    response = post(client, member_token, farm.farm_id, body(amount=4100))
    assert response.json()["detail"]["warnings"] == [
        {"code": "duplicate", "field": "Field B", "month": "2023-06"}
    ]


def test_overlap_with_an_ariseto_cycle_warns(
    client: TestClient, db, member_token: str, farm: FarmSetup, body
) -> None:
    cycle = db.get(CropCycle, farm.cycle_ids["Field B"])
    cycle.season, cycle.planting_date = CropSeason.WET, date(2025, 6, 15)
    db.commit()
    response = post(
        client, member_token, farm.farm_id, body(planted_month="2025-07", harvested_month="2025-11")
    )
    assert response.json()["detail"]["warnings"] == [{"code": "overlaps_cycle", "field": "Field B"}]
    # The same season on the other field is not an overlap.
    other = body(
        field_id=farm.field_ids["Field A"], planted_month="2025-07", harvested_month="2025-11"
    )
    assert post(client, member_token, farm.farm_id, other).status_code == 201


def test_overlap_uses_the_sowing_date_when_another_season_was_chosen(
    client: TestClient, db, member_token: str, farm: FarmSetup, body
) -> None:
    cycle = db.scalar(select(CropCycle).where(CropCycle.field_id == farm.field_ids["Field B"]))
    cycle.season = CropSeason.DRY
    cycle.planting_date = date(2025, 11, 28)
    db.commit()
    record = body(planted_month="2025-11", harvested_month="2026-03")
    assert warning_codes(post(client, member_token, farm.farm_id, record)) == ["overlaps_cycle"]


# ---------- Who ----------


def test_only_owners(
    client: TestClient,
    member_token: str,
    worker_token: str,
    outsider_token: str,
    farm: FarmSetup,
    body,
) -> None:
    saved = post(client, member_token, farm.farm_id, body()).json()["past_harvest_id"]
    url = f"/api/v1/past-harvests/{saved}"
    for token, farm_error, record_error in (
        (worker_token, (403, "not_farm_owner"), (403, "not_farm_owner")),
        (outsider_token, (403, "not_farm_member"), (404, "past_harvest_not_found")),
    ):
        headers = auth_header(token)
        listed = client.get(f"/api/v1/farms/{farm.farm_id}/past-harvests", headers=headers)
        created = post(client, token, farm.farm_id, body())
        edited = client.patch(url, json=body(), headers=headers)
        deleted = client.delete(url, headers=headers)
        assert (listed.status_code, code(listed)) == farm_error
        assert (created.status_code, code(created)) == farm_error
        assert (edited.status_code, code(edited)) == record_error
        assert (deleted.status_code, code(deleted)) == record_error


def test_any_current_owner_edits_and_deletes(
    client: TestClient, db, member_token: str, second_owner_token: str, farm: FarmSetup, body
) -> None:
    item = post(client, member_token, farm.farm_id, body()).json()
    recorder = db.scalar(select(PastHarvest.recorded_by))
    url = f"/api/v1/past-harvests/{item['past_harvest_id']}"
    # Saving the same record again is not a duplicate of itself.
    edited = client.patch(url, json=body(amount=4200), headers=auth_header(second_owner_token))
    assert edited.status_code == 200
    assert edited.json()["quantity_kg"] == 4200
    assert (item["recorded_by_me"], edited.json()["recorded_by_me"]) == (True, False)
    db.expire_all()
    record = db.get(PastHarvest, item["past_harvest_id"])
    assert record.recorded_by == recorder
    assert record.updated_at > record.created_at
    deleted = client.delete(url, headers=auth_header(second_owner_token))
    assert deleted.status_code == 204
    assert client.delete(url, headers=auth_header(member_token)).status_code == 404


def test_edit_applies_the_same_rules(
    client: TestClient, member_token: str, farm: FarmSetup, body
) -> None:
    item = post(client, member_token, farm.farm_id, body()).json()
    url = f"/api/v1/past-harvests/{item['past_harvest_id']}"
    headers = auth_header(member_token)
    blocked = client.patch(url, json=body(harvested_month="2023-06"), headers=headers)
    assert code(blocked) == "harvest_not_after_planting"
    warned = client.patch(url, json=body(amount=500), headers=headers)
    assert warning_codes(warned) == ["yield_unusual"]
    assert (
        client.patch(url, json=body(amount=500, confirm=True), headers=headers).json()["yield_t_ha"]
        == 0.5
    )


def test_an_owner_who_leaves_the_farm_loses_access(
    client: TestClient, db, member_token: str, second_owner_token: str, farm: FarmSetup, body
) -> None:
    item = post(client, second_owner_token, farm.farm_id, body()).json()
    db.query(FarmAssignment).filter(
        FarmAssignment.farm_id == farm.farm_id,
        FarmAssignment.user_id
        == db.scalar(select(User.user_id).where(User.mobile_no == SECOND_OWNER_MOBILE)),
    ).delete()
    db.commit()
    url = f"/api/v1/past-harvests/{item['past_harvest_id']}"
    assert client.delete(url, headers=auth_header(second_owner_token)).status_code == 404
    assert client.delete(url, headers=auth_header(member_token)).status_code == 204


# ---------- Nothing else changes ----------


def test_past_harvests_change_nothing_else(
    client: TestClient, db, member_token: str, admin_token: str, farm: FarmSetup, body
) -> None:
    # Planted this season on the same field as an active cycle: the closest case to a leak.
    today = philippine_today()
    month = f"{today.year:04d}-{today.month:02d}"
    tables = (CropCycle, CropActivity, Notification, HarvestRecord, Expense)
    urls = [
        (f"/api/v1/farms/{farm.farm_id}/summary", member_token),
        (f"/api/v1/farms/{farm.farm_id}/harvests", member_token),
        (f"/api/v1/farms/{farm.farm_id}/report", member_token),
        (f"/api/v1/farms/{farm.farm_id}/fields", member_token),
        (f"/api/v1/farms/{farm.farm_id}/activities", member_token),
        ("/api/v1/admin/reports/cooperative", admin_token),
    ]

    def snapshot() -> tuple:
        rows = tuple(db.scalar(select(func.count()).select_from(t)) for t in tables)
        answers = tuple(client.get(url, headers=auth_header(tok)).json() for url, tok in urls)
        return rows, answers

    before = snapshot()
    planted = today.replace(year=today.year - 1)
    for record in (
        body(
            planted_month=f"{planted.year:04d}-{planted.month:02d}",
            harvested_month=month,
            confirm=True,
        ),
        body(confirm=True),
        body(field_id=farm.field_ids["Field A"], variety_id=None, confirm=True),
    ):
        assert post(client, member_token, farm.farm_id, record).status_code == 201
    db.expire_all()
    assert snapshot() == before


# ---------- Admin counts ----------


def test_admin_counts(
    client: TestClient, member_token: str, admin_token: str, farm: FarmSetup, body, crop_ids
) -> None:
    for record in (
        body(),
        body(planted_month="2022-06", harvested_month="2022-10", data_source="memory"),
        body(
            crop_id=crop_ids["Corn"],
            variety_id=None,
            planted_month="2021-06",
            harvested_month="2021-10",
        ),
    ):
        assert post(client, member_token, farm.farm_id, record).status_code == 201
    url = "/api/v1/admin/past-harvests/counts"
    assert client.get(url, headers=auth_header(member_token)).json()["detail"]["code"] == (
        "not_admin"
    )
    assert client.get(url, headers=auth_header(admin_token)).json() == {
        "total": 3,
        "by_crop": [{"name": "Rice", "count": 2}, {"name": "Corn", "count": 1}],
        "by_municipality": [{"name": "Mamburao", "count": 3}],
        "by_data_source": [
            {"name": "written_record", "count": 2},
            {"name": "memory", "count": 1},
        ],
    }


def test_admin_counts_empty(client: TestClient, admin_token: str) -> None:
    response = client.get("/api/v1/admin/past-harvests/counts", headers=auth_header(admin_token))
    assert response.json() == {
        "total": 0,
        "by_crop": [],
        "by_municipality": [],
        "by_data_source": [],
    }


# ---------- Deletion with the member's account ----------


def test_processed_deletion_removes_what_the_member_recorded(
    client: TestClient,
    db,
    admin_token: str,
    member_token: str,
    second_owner_token: str,
    farm: FarmSetup,
    body,
) -> None:
    mine = post(client, member_token, farm.farm_id, body()).json()["past_harvest_id"]
    other = post(
        client,
        second_owner_token,
        farm.farm_id,
        body(planted_month="2022-06", harvested_month="2022-10"),
    ).json()["past_harvest_id"]
    client.post("/api/v1/users/me/deletion-request", headers=auth_header(member_token))
    user_id = db.scalar(select(User.user_id).where(User.mobile_no == "+639171234567"))
    processed = client.post(
        f"/api/v1/admin/users/{user_id}/process-deletion", headers=auth_header(admin_token)
    )
    assert processed.status_code == 200
    db.expire_all()
    assert db.get(PastHarvest, mine) is None
    assert db.get(PastHarvest, other) is not None


# ---------- Export ----------


def test_export_has_the_columns_and_no_personal_data(
    client: TestClient, db, member_token: str, farm: FarmSetup, body, tmp_path, capsys
) -> None:
    # Two deleted records first, so row numbers and database IDs can't coincide.
    for _ in range(2):
        used = post(client, member_token, farm.farm_id, body()).json()["past_harvest_id"]
        client.delete(f"/api/v1/past-harvests/{used}", headers=auth_header(member_token))
    saved = [
        post(client, member_token, farm.farm_id, record).json()["past_harvest_id"]
        for record in (
            body(fertilizer_bags=5, total_cost_php=41000.5, notes="Ma. Cristina sprayed twice"),
            body(
                amount=80,
                amount_unit="sack",
                kg_per_sack=50,
                variety_id=None,
                planted_month="2022-06",
                harvested_month="2022-10",
                data_source="memory",
            ),
        )
    ]
    out = tmp_path / "past_harvests.csv"
    assert cli.main(["export-past-harvests", str(out)]) == 0
    assert capsys.readouterr().out.strip() == f"Exported 2 past harvests to {out}."
    content = out.read_text(encoding="utf-8")
    with out.open(encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        assert reader.fieldnames == EXPORT_COLUMNS
        rows = list(reader)

    older, newer = rows
    assert [row["record_ref"] for row in rows] == ["1", "2"]
    assert not {int(row["record_ref"]) for row in rows} & set(saved)
    assert older == {
        "record_ref": "1",
        "farm_ref": "1",
        "crop": "Rice",
        "variety": "",
        "maturity_class": "",
        "maturity_days": "",
        "area_planted_ha": "1.0000",
        "planted_month": "2022-06",
        "harvested_month": "2022-10",
        "months_to_harvest": "4",
        "season": "wet",
        "season_year": "2022",
        "quantity_kg": "4000.00",
        "yield_t_ha": "4.00",
        "entered_unit": "sack",
        "kg_per_sack": "50.00",
        "data_source": "memory",
        "fertilizer_bags": "",
        "fertilizer_bags_per_ha": "",
        "total_cost_php": "",
        "barangay": "Tangkalan",
        "psgc_code": "1705106006",
        "municipality": "Mamburao",
        "barangay_center_lat": "13.271995",
        "barangay_center_lon": "120.624727",
    }
    assert (newer["variety"], newer["maturity_class"], newer["maturity_days"]) == (
        "RC-402",
        "early",
        "110",
    )
    assert (newer["fertilizer_bags"], newer["fertilizer_bags_per_ha"], newer["total_cost_php"]) == (
        "5",
        "5.00",
        "41000.50",
    )
    assert "notes" not in EXPORT_COLUMNS
    for personal in (
        "Cristina",
        "Dela Cruz",
        "9171234567",
        "MPMPC-0042",
        "cristina@example.com",
        "MPMPC Farm",
        "Field A",
        "Field B",
        "sprayed",
    ):
        assert personal not in content


def test_export_farm_refs_group_by_farm(
    client: TestClient,
    member_token: str,
    outsider_token: str,
    farm: FarmSetup,
    other_farm: FarmSetup,
    body,
    tmp_path,
) -> None:
    for token, setup, harvested in (
        (outsider_token, other_farm, "2021-10"),
        (member_token, farm, "2022-10"),
        (outsider_token, other_farm, "2023-10"),
    ):
        record = body(
            field_id=setup.field_ids["Field B"],
            planted_month=f"{harvested[:4]}-06",
            harvested_month=harvested,
        )
        assert post(client, token, setup.farm_id, record).status_code == 201
    out = tmp_path / "out.csv"
    cli.main(["export-past-harvests", str(out)])
    with out.open(encoding="utf-8", newline="") as f:
        assert [row["farm_ref"] for row in csv.DictReader(f)] == ["1", "2", "1"]
    assert OUTSIDER_MOBILE[4:] not in out.read_text(encoding="utf-8")
