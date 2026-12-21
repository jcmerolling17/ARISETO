"""Farm members (Phase 17B): invitations, accept and decline, cancel, remove and leave, the
last-owner rule, privacy (no mobile numbers, one answer for every number that can't be
invited, the daily limit), nothing shared before Accept, workers never reaching owner
actions, workers seeing only their own expenses, account deletion and the admin farm list.
Run only on the test database; accounts and numbers here are made up."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.core.errors import AppError
from app.core.seasons import philippine_today, season_of
from app.models import (
    Expense,
    FarmAssignment,
    FarmInvitation,
    FarmInvitationAttempt,
    Notification,
    User,
)
from app.models.enums import AccountStatus, FarmRole, InvitationStatus
from app.services import chat_service, member_service
from tests.conftest import (
    MEMBER_PASSWORD,
    FarmSetup,
    auth_header,
    create_active_member,
    login_token,
)

OWNER_MOBILE = "+639171234567"
INVITEE_MOBILE = "+639175550001"
SECOND_MOBILE = "+639175550002"


def _make_member(db, mobile: str, first: str, last: str, n: int) -> User:
    return create_active_member(
        db,
        first_name=first,
        last_name=last,
        mobile_no=mobile,
        email=f"member{n}@example.com",
        member_no=f"MPMPC-1{n:03d}",
    )


@pytest.fixture
def invitee_token(client: TestClient, db) -> str:
    _make_member(db, INVITEE_MOBILE, "Jose", "Ramos", 1)
    return login_token(client, INVITEE_MOBILE, MEMBER_PASSWORD)


@pytest.fixture
def second_token(client: TestClient, db) -> str:
    _make_member(db, SECOND_MOBILE, "Ana", "Villanueva", 2)
    return login_token(client, SECOND_MOBILE, MEMBER_PASSWORD)


def _user(db, mobile: str) -> User:
    return db.scalar(select(User).where(User.mobile_no == mobile))


def _invite(client, token, farm_id, mobile=INVITEE_MOBILE, role="worker"):
    return client.post(
        f"/api/v1/farms/{farm_id}/invitations",
        json={"mobile_no": mobile, "role_on_farm": role},
        headers=auth_header(token),
    )


def _answer(client, token, invitation_id, action):
    return client.post(
        f"/api/v1/farm-invitations/{invitation_id}/{action}", headers=auth_header(token)
    )


def _members(client, token, farm_id):
    return client.get(f"/api/v1/farms/{farm_id}/members", headers=auth_header(token))


def _notifications(client, token):
    return client.get("/api/v1/notifications", headers=auth_header(token)).json()["items"]


def _join(client, owner_token, member_token, farm_id, mobile=INVITEE_MOBILE, role="worker"):
    invitation = _invite(client, owner_token, farm_id, mobile, role).json()
    response = _answer(client, member_token, invitation["invitation_id"], "accept")
    assert response.status_code == 200, response.json()
    return invitation["invitation_id"]


def _expense_body(**overrides) -> dict:
    season, year = season_of(philippine_today())
    body = {
        "category_id": 1,
        "amount_php": 1000.0,
        "expense_date": philippine_today().isoformat(),
        "season": season.value,
        "season_year": year,
        "client_uuid": str(uuid.uuid4()),
    }
    body.update(overrides)
    return body


@pytest.fixture
def category_id(client: TestClient, member_token: str) -> int:
    rows = client.get("/api/v1/expense-categories", headers=auth_header(member_token)).json()
    return rows[0]["category_id"]


# ---------- Invitations ----------


def test_invite_then_accept(
    client: TestClient, db, member_token: str, invitee_token: str, farm: FarmSetup
) -> None:
    response = _invite(client, member_token, farm.farm_id)

    assert response.status_code == 201, response.json()
    invitation = response.json()
    assert invitation["mobile_no"] == INVITEE_MOBILE
    assert invitation["role_on_farm"] == "worker"
    created = datetime.fromisoformat(invitation["created_at"])
    expires = datetime.fromisoformat(invitation["expires_at"])
    assert expires - created == timedelta(days=14)

    # The invited member sees the invitation, on Home and in Notifications.
    mine = client.get("/api/v1/users/me/invitations", headers=auth_header(invitee_token)).json()
    assert [(i["farm_name"], i["barangay_name"], i["municipality"]) for i in mine] == [
        ("MPMPC Farm", "Tangkalan", "Mamburao")
    ]
    assert mine[0]["invited_by_name"] == "Ma. Cristina Dela Cruz"
    assert mine[0]["role_on_farm"] == "worker"
    [notice] = _notifications(client, invitee_token)
    assert notice["type"] == "farm_invitation"
    assert notice["farm_name"] == "MPMPC Farm"
    assert notice["invitation"]["status"] == "pending"
    assert notice["invitation"]["invited_by_name"] == "Ma. Cristina Dela Cruz"
    assert notice["invitation"]["member_label"] is None

    # The owner sees the number they typed, never the member's name.
    members = _members(client, member_token, farm.farm_id).json()
    assert members["invitations"][0]["mobile_no"] == INVITEE_MOBILE
    assert "Jose" not in str(members)
    assert members["max_members"] == 20

    accepted = _answer(client, invitee_token, invitation["invitation_id"], "accept")
    assert accepted.status_code == 200
    assert accepted.json()["status"] == "accepted"

    invitee = _user(db, INVITEE_MOBILE)
    role = db.scalar(
        select(FarmAssignment.role_on_farm).where(
            FarmAssignment.farm_id == farm.farm_id, FarmAssignment.user_id == invitee.user_id
        )
    )
    assert role == FarmRole.WORKER
    farms = client.get("/api/v1/farms", headers=auth_header(invitee_token)).json()
    assert [(f["farm_name"], f["role_on_farm"], f["owner_names"]) for f in farms] == [
        ("MPMPC Farm", "worker", ["Ma. Cristina Dela Cruz"])
    ]

    # The owner now sees the member's name, role and joined date, but no mobile number.
    members = _members(client, member_token, farm.farm_id).json()
    assert members["invitations"] == []
    assert [(m["name"], m["role_on_farm"], m["is_me"]) for m in members["members"]] == [
        ("Ma. Cristina Dela Cruz", "owner", True),
        ("Jose Ramos", "worker", False),
    ]
    assert set(members["members"][1]) == {"user_id", "name", "role_on_farm", "joined_at", "is_me"}
    assert INVITEE_MOBILE not in str(members["members"])

    # The inviting owner is told, with the member's name.
    [told] = _notifications(client, member_token)
    assert told["type"] == "invitation_accepted"
    assert told["invitation"]["member_label"] == "Jose Ramos"
    assert told["invitation"]["status"] == "accepted"
    # The invitation is answered: accepting again is refused.
    again = _answer(client, invitee_token, invitation["invitation_id"], "accept")
    assert again.status_code == 409
    assert again.json()["detail"] == {"code": "invitation_not_pending", "status": "accepted"}


def test_decline_tells_the_owner_by_the_number_they_typed(
    client: TestClient, db, member_token: str, invitee_token: str, farm: FarmSetup
) -> None:
    invitation = _invite(client, member_token, farm.farm_id).json()

    response = _answer(client, invitee_token, invitation["invitation_id"], "decline")

    assert response.status_code == 200
    assert response.json()["status"] == "declined"
    assert not db.scalar(
        select(func.count()).where(FarmAssignment.user_id == _user(db, INVITEE_MOBILE).user_id)
    )
    [told] = _notifications(client, member_token)
    assert told["type"] == "invitation_declined"
    assert told["invitation"]["member_label"] == INVITEE_MOBILE
    assert "Jose" not in str(told)
    invitee_notice = _notifications(client, invitee_token)[0]
    assert invitee_notice["invitation"]["status"] == "declined"


def test_owner_cancels_a_pending_invitation(
    client: TestClient, member_token: str, invitee_token: str, farm: FarmSetup
) -> None:
    invitation = _invite(client, member_token, farm.farm_id).json()

    response = client.delete(
        f"/api/v1/farm-invitations/{invitation['invitation_id']}",
        headers=auth_header(member_token),
    )

    assert response.status_code == 200
    assert response.json()["status"] == "cancelled"
    assert (
        client.get("/api/v1/users/me/invitations", headers=auth_header(invitee_token)).json() == []
    )
    late = _answer(client, invitee_token, invitation["invitation_id"], "accept")
    assert late.status_code == 409
    assert late.json()["detail"] == {"code": "invitation_not_pending", "status": "cancelled"}
    assert _notifications(client, invitee_token)[0]["invitation"]["status"] == "cancelled"
    twice = client.delete(
        f"/api/v1/farm-invitations/{invitation['invitation_id']}",
        headers=auth_header(member_token),
    )
    assert twice.status_code == 409


def test_an_invitation_expires_after_14_days(
    client: TestClient, db, member_token: str, invitee_token: str, farm: FarmSetup
) -> None:
    invitation_id = _invite(client, member_token, farm.farm_id).json()["invitation_id"]
    invitation = db.get(FarmInvitation, invitation_id)
    invitation.created_at = datetime.now(UTC) - timedelta(days=15)
    invitation.expires_at = datetime.now(UTC) - timedelta(days=1)
    db.commit()

    response = _answer(client, invitee_token, invitation_id, "accept")

    assert response.status_code == 409
    assert response.json()["detail"] == {"code": "invitation_expired"}
    db.expire_all()
    assert db.get(FarmInvitation, invitation_id).status == InvitationStatus.EXPIRED
    assert (
        client.get("/api/v1/users/me/invitations", headers=auth_header(invitee_token)).json() == []
    )
    assert _members(client, member_token, farm.farm_id).json()["invitations"] == []
    # The owner can invite the same number again.
    assert _invite(client, member_token, farm.farm_id).status_code == 201


def test_every_number_that_cannot_be_invited_gets_the_same_answer(
    client: TestClient, db, member_token: str, admin_token: str, farm: FarmSetup
) -> None:
    pending = _make_member(db, "+639175550011", "Pending", "Person", 11)
    pending.account_status = AccountStatus.PENDING
    deactivated = _make_member(db, "+639175550012", "Gone", "Person", 12)
    deactivated.account_status = AccountStatus.DEACTIVATED
    db.commit()
    numbers = [
        "+639179999999",  # no account
        "+639175550011",  # waiting for approval
        "+639175550012",  # deactivated
        "+639990000001",  # an administrator
    ]

    answers = [_invite(client, member_token, farm.farm_id, mobile=n) for n in numbers]

    assert [(a.status_code, a.json()) for a in answers] == [
        (422, {"detail": {"code": "cannot_invite"}})
    ] * len(numbers)
    assert not db.scalar(select(func.count()).select_from(FarmInvitation))


def test_own_number_already_member_already_invited_and_bad_input(
    client: TestClient, member_token: str, invitee_token: str, second_token: str, farm: FarmSetup
) -> None:
    own = _invite(client, member_token, farm.farm_id, mobile=OWNER_MOBILE)
    assert (own.status_code, own.json()) == (422, {"detail": {"code": "own_number"}})

    assert _invite(client, member_token, farm.farm_id, mobile=SECOND_MOBILE).status_code == 201
    twice = _invite(client, member_token, farm.farm_id, mobile=SECOND_MOBILE)
    assert (twice.status_code, twice.json()) == (409, {"detail": {"code": "already_invited"}})

    _join(client, member_token, invitee_token, farm.farm_id)
    member = _invite(client, member_token, farm.farm_id)
    assert (member.status_code, member.json()) == (409, {"detail": {"code": "already_member"}})

    assert _invite(client, member_token, farm.farm_id, mobile="09175550002").status_code == 422
    assert _invite(client, member_token, farm.farm_id, role="tenant").status_code == 422


def test_twenty_tries_a_day_including_numbers_that_cannot_be_invited(
    client: TestClient, db, member_token: str, invitee_token: str, farm: FarmSetup
) -> None:
    for n in range(20):
        response = _invite(client, member_token, farm.farm_id, mobile=f"+6391788{n:05d}")
        assert response.json() == {"detail": {"code": "cannot_invite"}}

    blocked = _invite(client, member_token, farm.farm_id)

    assert (blocked.status_code, blocked.json()) == (
        429,
        {"detail": {"code": "too_many_invitations"}},
    )
    assert not db.scalar(select(func.count()).select_from(FarmInvitation))
    # Tries from earlier Philippine days don't count.
    db.query(FarmInvitationAttempt).update(
        {FarmInvitationAttempt.created_at: datetime.now(UTC) - timedelta(days=1, hours=1)}
    )
    db.commit()
    assert _invite(client, member_token, farm.farm_id).status_code == 201


def test_a_farm_has_at_most_twenty_members_and_pending_invitations(
    client: TestClient,
    db,
    member_token: str,
    invitee_token: str,
    second_token: str,
    farm: FarmSetup,
    monkeypatch,
) -> None:
    monkeypatch.setattr(member_service, "MAX_MEMBERS", 2)
    first = _invite(client, member_token, farm.farm_id).json()

    full = _invite(client, member_token, farm.farm_id, mobile=SECOND_MOBILE)

    assert (full.status_code, full.json()) == (
        409,
        {"detail": {"code": "farm_full", "max_members": 2}},
    )
    monkeypatch.setattr(member_service, "MAX_MEMBERS", 1)
    late = _answer(client, invitee_token, first["invitation_id"], "accept")
    assert late.status_code == 409
    assert late.json()["detail"]["code"] == "farm_full"


# ---------- Nothing is shared before Accept ----------


def test_nothing_is_shared_before_accept(
    client: TestClient, db, member_token: str, invitee_token: str, farm: FarmSetup
) -> None:
    _invite(client, member_token, farm.farm_id)
    headers = auth_header(invitee_token)
    farm_id = farm.farm_id
    cycle_id = farm.cycle_ids["Field A"]

    assert client.get("/api/v1/farms", headers=headers).json() == []
    for url in (
        f"/api/v1/farms/{farm_id}/fields",
        f"/api/v1/farms/{farm_id}/expenses",
        f"/api/v1/farms/{farm_id}/summary",
        f"/api/v1/farms/{farm_id}/harvests",
        f"/api/v1/farms/{farm_id}/activities",
        f"/api/v1/farms/{farm_id}/weather",
        f"/api/v1/farms/{farm_id}/report",
        f"/api/v1/farms/{farm_id}/past-harvests",
        f"/api/v1/farms/{farm_id}/members",
    ):
        response = client.get(url, headers=headers)
        assert response.status_code == 403, url
        assert response.json() == {"detail": {"code": "not_farm_member"}}, url
    activities = client.get(f"/api/v1/cycles/{cycle_id}/activities", headers=headers)
    assert activities.status_code == 404
    expense = client.post(
        f"/api/v1/farms/{farm_id}/expenses", json=_expense_body(), headers=headers
    )
    assert expense.status_code == 403
    # The chatbot's farm data (tests run without a chatbot model, so its farm check directly).
    invitee = _user(db, INVITEE_MOBILE)
    with pytest.raises(AppError) as refused:
        chat_service._farm_for(db, invitee, farm_id)
    assert refused.value.code == "not_farm_member"
    assert chat_service._farm_for(db, invitee, None) is None


# ---------- Workers and owner actions ----------


def test_a_worker_never_reaches_owner_actions(
    client: TestClient, member_token: str, invitee_token: str, second_token: str, farm: FarmSetup
) -> None:
    _join(client, member_token, invitee_token, farm.farm_id)
    pending = _invite(client, member_token, farm.farm_id, mobile=SECOND_MOBILE).json()
    headers = auth_header(invitee_token)
    farm_id = farm.farm_id
    not_owner = {"detail": {"code": "not_farm_owner"}}

    calls = [
        client.post(
            f"/api/v1/farms/{farm_id}/fields",
            json={
                "field_name": "Field C",
                "area_ha": 1,
                "variety_id": 1,
                "season": "wet",
                "planting_date": philippine_today().isoformat(),
            },
            headers=headers,
        ),
        client.get(f"/api/v1/farms/{farm_id}/report", headers=headers),
        client.get(f"/api/v1/farms/{farm_id}/harvests", headers=headers),
        client.post(
            f"/api/v1/cycles/{farm.cycle_ids['Field A']}/harvests",
            json={
                "harvest_date": philippine_today().isoformat(),
                "quantity_kg": 100,
                "unit_price_php": 10,
                "final_harvest": False,
            },
            headers=headers,
        ),
        client.get(f"/api/v1/farms/{farm_id}/past-harvests", headers=headers),
        client.get(f"/api/v1/farms/{farm_id}/members", headers=headers),
        _invite(client, invitee_token, farm_id, mobile=SECOND_MOBILE),
        client.delete(f"/api/v1/farm-invitations/{pending['invitation_id']}", headers=headers),
        client.delete(f"/api/v1/farms/{farm_id}/members/1", headers=headers),
    ]

    for response in calls:
        assert response.status_code == 403, response.request.url
        assert response.json() == not_owner, response.request.url


def test_an_outsider_gets_not_found_or_not_member(
    client: TestClient, member_token: str, invitee_token: str, second_token: str, farm: FarmSetup
) -> None:
    invitation = _invite(client, member_token, farm.farm_id).json()
    headers = auth_header(second_token)

    assert _members(client, second_token, farm.farm_id).status_code == 403
    cancel = client.delete(
        f"/api/v1/farm-invitations/{invitation['invitation_id']}", headers=headers
    )
    assert (cancel.status_code, cancel.json()) == (
        404,
        {"detail": {"code": "invitation_not_found"}},
    )
    for action in ("accept", "decline"):
        response = _answer(client, second_token, invitation["invitation_id"], action)
        assert response.status_code == 404
    assert client.delete(f"/api/v1/farms/{farm.farm_id}/members/me", headers=headers).json() == {
        "detail": {"code": "not_farm_member"}
    }


def test_a_worker_sees_and_totals_only_their_own_expenses(
    client: TestClient, member_token: str, invitee_token: str, farm: FarmSetup, category_id: int
) -> None:
    _join(client, member_token, invitee_token, farm.farm_id)
    for token, amount in ((member_token, 5000.0), (invitee_token, 1200.0), (member_token, 300.0)):
        response = client.post(
            f"/api/v1/farms/{farm.farm_id}/expenses",
            json=_expense_body(category_id=category_id, amount_php=amount),
            headers=auth_header(token),
        )
        assert response.status_code == 201

    def get(token, what):
        url = f"/api/v1/farms/{farm.farm_id}/{what}"
        return client.get(url, headers=auth_header(token)).json()

    worker_rows = get(invitee_token, "expenses")
    assert [(r["amount_php"], r["recorded_by_name"]) for r in worker_rows] == [
        (1200.0, "Jose Ramos")
    ]
    worker_summary = get(invitee_token, "summary")
    assert worker_summary["total_expenses_php"] == 1200.0
    assert worker_summary["whole_farm_expenses_php"] == 1200.0
    assert sum(c["amount_php"] for c in worker_summary["by_category"]) == 1200.0
    assert worker_summary["gross_income_php"] is None
    assert worker_summary["net_profit_php"] is None
    assert worker_summary["own_only"] is True

    owner_rows = get(member_token, "expenses")
    assert sorted(r["amount_php"] for r in owner_rows) == [300.0, 1200.0, 5000.0]
    owner_summary = get(member_token, "summary")
    assert owner_summary["total_expenses_php"] == 6500.0
    assert owner_summary["own_only"] is False
    assert owner_summary["gross_income_php"] == 0.0


def test_the_chatbot_has_no_expense_or_income_data() -> None:
    """The chatbot's farm-data answers are weather and tasks only (Phase 12), so a worker
    can't reach the farm's spending through it. Guard against adding them unnoticed."""
    names = set(vars(chat_service))
    assert not names & {"Expense", "HarvestRecord", "expense_service", "report_service"}


# ---------- Co-owners, removing and leaving ----------


def test_co_owners_can_remove_each_other_but_a_farm_keeps_one_owner(
    client: TestClient, db, member_token: str, invitee_token: str, farm: FarmSetup
) -> None:
    _join(client, member_token, invitee_token, farm.farm_id, role="owner")
    owner_id = _user(db, OWNER_MOBILE).user_id
    assert _members(client, invitee_token, farm.farm_id).status_code == 200

    removed = client.delete(
        f"/api/v1/farms/{farm.farm_id}/members/{owner_id}", headers=auth_header(invitee_token)
    )

    assert removed.status_code == 204
    farms = client.get("/api/v1/farms", headers=auth_header(member_token)).json()
    assert farms == []
    [notice] = _notifications(client, member_token)
    assert notice["type"] == "farm_removed"
    assert notice["farm_name"] == "MPMPC Farm"
    last = client.delete(
        f"/api/v1/farms/{farm.farm_id}/members/me", headers=auth_header(invitee_token)
    )
    assert (last.status_code, last.json()) == (409, {"detail": {"code": "last_owner"}})
    me = _user(db, INVITEE_MOBILE).user_id
    self_remove = client.delete(
        f"/api/v1/farms/{farm.farm_id}/members/{me}", headers=auth_header(invitee_token)
    )
    assert self_remove.json() == {"detail": {"code": "last_owner"}}


def test_removing_a_worker_keeps_their_expenses_and_clears_their_farm_notices(
    client: TestClient, db, member_token: str, invitee_token: str, farm: FarmSetup, category_id
) -> None:
    _join(client, member_token, invitee_token, farm.farm_id)
    worker_id = _user(db, INVITEE_MOBILE).user_id
    client.post(
        f"/api/v1/farms/{farm.farm_id}/expenses",
        json=_expense_body(category_id=category_id),
        headers=auth_header(invitee_token),
    )
    db.add(
        Notification(
            user_id=worker_id,
            farm_id=farm.farm_id,
            type="yield_update",
            title="Field A",
            body="A note about the farm",
        )
    )
    db.commit()

    response = client.delete(
        f"/api/v1/farms/{farm.farm_id}/members/{worker_id}", headers=auth_header(member_token)
    )

    assert response.status_code == 204
    assert db.scalar(select(func.count()).select_from(Expense)) == 1
    rows = client.get(
        f"/api/v1/farms/{farm.farm_id}/expenses", headers=auth_header(member_token)
    ).json()
    assert [r["recorded_by_name"] for r in rows] == ["Jose Ramos"]
    gone = client.get(f"/api/v1/farms/{farm.farm_id}/expenses", headers=auth_header(invitee_token))
    assert gone.status_code == 403
    assert [n["type"] for n in _notifications(client, invitee_token)] == ["farm_removed"]
    missing = client.delete(
        f"/api/v1/farms/{farm.farm_id}/members/{worker_id}", headers=auth_header(member_token)
    )
    assert (missing.status_code, missing.json()) == (
        404,
        {"detail": {"code": "member_not_found"}},
    )
    # The owner can add them again.
    _join(client, member_token, invitee_token, farm.farm_id)


def test_a_member_leaves_and_the_only_owner_cannot(
    client: TestClient, member_token: str, invitee_token: str, farm: FarmSetup
) -> None:
    _join(client, member_token, invitee_token, farm.farm_id)

    left = client.delete(
        f"/api/v1/farms/{farm.farm_id}/members/me", headers=auth_header(invitee_token)
    )

    assert left.status_code == 204
    assert client.get("/api/v1/farms", headers=auth_header(invitee_token)).json() == []
    assert _notifications(client, member_token)[0]["type"] == "invitation_accepted"
    owner = client.delete(
        f"/api/v1/farms/{farm.farm_id}/members/me", headers=auth_header(member_token)
    )
    assert (owner.status_code, owner.json()) == (409, {"detail": {"code": "last_owner"}})


# ---------- Account deletion and the Admin Portal ----------


def test_deleting_the_only_owner_leaves_the_farm_with_no_owner(
    client: TestClient,
    db,
    admin_token: str,
    member_token: str,
    invitee_token: str,
    second_token: str,
    farm: FarmSetup,
) -> None:
    _join(client, member_token, invitee_token, farm.farm_id)
    sent = _invite(client, member_token, farm.farm_id, mobile=SECOND_MOBILE).json()
    owner_id = _user(db, OWNER_MOBILE).user_id
    client.post("/api/v1/users/me/deletion-request", headers=auth_header(member_token))

    response = client.post(
        f"/api/v1/admin/users/{owner_id}/process-deletion", headers=auth_header(admin_token)
    )

    assert response.status_code == 200
    assert not db.scalar(select(func.count()).where(FarmAssignment.user_id == owner_id))
    db.expire_all()
    assert db.get(FarmInvitation, sent["invitation_id"]).status == InvitationStatus.CANCELLED
    farms = client.get("/api/v1/admin/farms", headers=auth_header(admin_token)).json()
    assert [(f["farm_name"], f["owners"], f["pending_invitations"]) for f in farms] == [
        ("MPMPC Farm", [], 0)
    ]
    assert farms[0]["workers"] == [{"name": "Jose Ramos", "role_on_farm": "worker"}]
    # The worker keeps the farm, which now has no owner.
    worker_farms = client.get("/api/v1/farms", headers=auth_header(invitee_token)).json()
    assert worker_farms[0]["owner_names"] == []


def test_deleting_an_invited_member_drops_their_number_from_invitations(
    client: TestClient, db, admin_token: str, member_token: str, invitee_token: str, farm
) -> None:
    invitation_id = _invite(client, member_token, farm.farm_id).json()["invitation_id"]
    invitee_id = _user(db, INVITEE_MOBILE).user_id
    client.post("/api/v1/users/me/deletion-request", headers=auth_header(invitee_token))

    client.post(
        f"/api/v1/admin/users/{invitee_id}/process-deletion", headers=auth_header(admin_token)
    )

    db.expire_all()
    invitation = db.get(FarmInvitation, invitation_id)
    assert invitation.status == InvitationStatus.CANCELLED
    assert invitation.invited_mobile_no == f"D{invitee_id}"
    assert _members(client, member_token, farm.farm_id).json()["invitations"] == []


def test_admin_farms_lists_members_and_roles_without_numbers(
    client: TestClient,
    admin_token: str,
    member_token: str,
    invitee_token: str,
    second_token: str,
    farm: FarmSetup,
) -> None:
    _join(client, member_token, invitee_token, farm.farm_id)
    _invite(client, member_token, farm.farm_id, mobile=SECOND_MOBILE)

    response = client.get("/api/v1/admin/farms", headers=auth_header(admin_token))

    assert response.status_code == 200
    assert response.json() == [
        {
            "farm_id": farm.farm_id,
            "farm_name": "MPMPC Farm",
            "barangay_name": "Tangkalan",
            "municipality": "Mamburao",
            "owners": ["Ma. Cristina Dela Cruz"],
            "workers": [{"name": "Jose Ramos", "role_on_farm": "worker"}],
            "pending_invitations": 1,
        }
    ]
    assert "+639" not in response.text
    by_member = client.get(
        "/api/v1/admin/farms", params={"q": "ramos"}, headers=auth_header(admin_token)
    )
    assert [f["farm_id"] for f in by_member.json()] == [farm.farm_id]
    none = client.get("/api/v1/admin/farms", params={"q": "zzz"}, headers=auth_header(admin_token))
    assert none.json() == []
    member = client.get("/api/v1/admin/farms", headers=auth_header(member_token))
    assert member.json() == {"detail": {"code": "not_admin"}}


def test_the_database_keeps_invitations_valid(db, farm: FarmSetup) -> None:
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError

    owner = db.scalar(select(User).where(User.mobile_no == OWNER_MOBILE))
    invitee = _make_member(db, INVITEE_MOBILE, "Jose", "Ramos", 1)
    now = datetime.now(UTC)
    base = {
        "farm_id": farm.farm_id,
        "invited_user_id": invitee.user_id,
        "invited_mobile_no": INVITEE_MOBILE,
        "invited_by": owner.user_id,
        "created_at": now,
        "expires_at": now + timedelta(days=14),
    }
    bad = [
        {"role_on_farm": "tenant"},
        {"role_on_farm": "worker", "expires_at": now},
        {"role_on_farm": "worker", "status": "accepted"},  # answered without responded_at
        {"role_on_farm": "worker", "responded_at": now},  # pending with responded_at
    ]
    for overrides in bad:
        with pytest.raises(IntegrityError):
            db.add(FarmInvitation(**{**base, **overrides}))
            db.commit()
        db.rollback()

    db.add(FarmInvitation(**base, role_on_farm="worker"))
    db.commit()
    with pytest.raises(IntegrityError):  # a second pending invitation for the same member
        db.add(FarmInvitation(**base, role_on_farm="owner"))
        db.commit()
    db.rollback()
    with pytest.raises(IntegrityError):  # an invitation notification needs its invitation
        db.execute(
            text(
                "INSERT INTO notification (user_id, type, title, body) "
                "VALUES (:u, 'farm_invitation', 't', 'b')"
            ),
            {"u": invitee.user_id},
        )
        db.commit()
    db.rollback()
