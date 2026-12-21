"""Past harvests (Phase 16): a farm owner records harvests from seasons before the farm used
ARISETO, as training data for the yield model. They live in their own table, so they never
create crop cycles, tasks, reminders or notifications and never change current-season totals
or reports. Problems that make a record impossible block saving; unusual values only warn,
and the member can save anyway (confirm true).
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.core.seasons import cycle_season_year, philippine_today, season_of
from app.models import (
    Barangay,
    Crop,
    CropCycle,
    CropVariety,
    Farm,
    FarmField,
    PastHarvest,
    User,
)
from app.models.enums import FarmRole, QuantityUnit
from app.schemas.past_harvest import (
    NameCount,
    PastHarvestCounts,
    PastHarvestIn,
    PastHarvestItem,
    month_start,
)
from app.services.farm_service import farm_role_of

FIRST_HARVEST_MONTH = date(2020, 1, 1)
MAX_MONTHS_APART = 12
KG_PER_SACK_RANGE = (Decimal(5), Decimal(100))
DURATION_TOLERANCE_DAYS = 60

# Yield sanity limits in tons per hectare, keyed by lowercase crop name. A past harvest outside
# its range only warns ("Save anyway" is allowed). These are wide limits around these
# averages, not targets:
# - rice: PSA Palay Production Survey, Occidental Mindoro 2024 average 4.08 t/ha
# - corn: PSA Corn Production Survey, MIMAROPA 2024 average 3.93 t/ha
# - onion: DA (2018), Philippine onion average 10 to 12 t/ha
YIELD_SANITY_T_HA: dict[str, tuple[Decimal, Decimal]] = {
    "rice": (Decimal("1.0"), Decimal("10.0")),
    "corn": (Decimal("1.0"), Decimal("10.0")),
    "onion": (Decimal("3.0"), Decimal("30.0")),
}


def _month_text(day: date) -> str:
    return f"{day.year:04d}-{day.month:02d}"


def _months_between(start: date, end: date) -> int:
    return (end.year - start.year) * 12 + (end.month - start.month)


def _round2(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), ROUND_HALF_UP)


def _t_ha(quantity_kg: Decimal, area_ha: Decimal) -> Decimal:
    return _round2(quantity_kg / Decimal(1000) / area_ha)


def _require_owner(db: Session, user: User, farm_id: int) -> None:
    """403 not_farm_member for a non-member (or a farm that doesn't exist), 403 not_farm_owner
    for a member who isn't an owner."""
    role = farm_role_of(db, user, farm_id)
    if role is None:
        raise AppError(403, "not_farm_member")
    if role != FarmRole.OWNER:
        raise AppError(403, "not_farm_owner")


@dataclass
class _Checked:
    field: FarmField
    crop: Crop
    variety: CropVariety | None
    planted: date
    harvested: date
    quantity_kg: Decimal


def _check(db: Session, farm_id: int, data: PastHarvestIn) -> _Checked:
    """The blocking rules, in this order. Errors (422): field_not_in_farm, crop_not_found,
    variety_not_found, area_exceeds_field, month_out_of_range, harvest_in_future,
    harvest_not_after_planting, months_too_far_apart, kg_per_sack_required,
    kg_per_sack_not_allowed, kg_per_sack_out_of_range."""
    field = db.get(FarmField, data.field_id)
    if field is None or field.farm_id != farm_id:
        raise AppError(422, "field_not_in_farm")
    crop = db.get(Crop, data.crop_id)
    if crop is None:
        raise AppError(422, "crop_not_found")
    variety = None
    if data.variety_id is not None:
        variety = db.get(CropVariety, data.variety_id)
        if variety is None or variety.crop_id != crop.crop_id:
            raise AppError(422, "variety_not_found")
    if data.area_planted_ha > field.area_ha:
        raise AppError(422, "area_exceeds_field")

    planted = month_start(data.planted_month)
    harvested = month_start(data.harvested_month)
    if harvested < FIRST_HARVEST_MONTH:
        raise AppError(422, "month_out_of_range")
    if harvested > philippine_today().replace(day=1):
        raise AppError(422, "harvest_in_future")
    if harvested <= planted:
        raise AppError(422, "harvest_not_after_planting")
    if _months_between(planted, harvested) > MAX_MONTHS_APART:
        raise AppError(422, "months_too_far_apart")

    if data.amount_unit == QuantityUnit.SACK:
        if data.kg_per_sack is None:
            raise AppError(422, "kg_per_sack_required")
        low, high = KG_PER_SACK_RANGE
        if not low <= data.kg_per_sack <= high:
            raise AppError(422, "kg_per_sack_out_of_range")
        quantity_kg = data.amount * data.kg_per_sack
    else:
        if data.kg_per_sack is not None:
            raise AppError(422, "kg_per_sack_not_allowed")
        quantity_kg = data.amount
    return _Checked(field, crop, variety, planted, harvested, quantity_kg)


def _warnings(
    db: Session, data: PastHarvestIn, checked: _Checked, past_harvest_id: int | None
) -> list[dict]:
    """Unusual but possible values: yield_unusual, duration_unusual, duplicate,
    overlaps_cycle. Each warning carries what the screen needs to explain it."""
    warnings: list[dict] = []
    crop_name = checked.crop.crop_name
    limits = YIELD_SANITY_T_HA.get(crop_name.lower())
    t_ha = _t_ha(checked.quantity_kg, data.area_planted_ha)
    if limits and not limits[0] <= t_ha <= limits[1]:
        warnings.append(
            {
                "code": "yield_unusual",
                "t_ha": float(t_ha),
                "crop": crop_name,
                "low": float(limits[0]),
                "high": float(limits[1]),
            }
        )

    if checked.variety is not None:
        days = (checked.harvested - checked.planted).days
        if abs(days - checked.variety.maturity_days) > DURATION_TOLERANCE_DAYS:
            warnings.append(
                {
                    "code": "duration_unusual",
                    "months": _months_between(checked.planted, checked.harvested),
                    "days": checked.variety.maturity_days,
                    "variety": checked.variety.variety_name,
                }
            )

    same_month = select(PastHarvest.past_harvest_id).where(
        PastHarvest.field_id == checked.field.field_id,
        PastHarvest.planted_month == checked.planted,
    )
    if past_harvest_id is not None:
        same_month = same_month.where(PastHarvest.past_harvest_id != past_harvest_id)
    if db.scalar(same_month.limit(1)) is not None:
        warnings.append(
            {
                "code": "duplicate",
                "field": checked.field.field_name,
                "month": _month_text(checked.planted),
            }
        )

    season, season_year = season_of(checked.planted)
    cycles = db.execute(
        select(CropCycle.season, CropCycle.planting_date).where(
            CropCycle.field_id == checked.field.field_id
        )
    ).all()
    # A member may choose another season than the sowing date's (e.g. dry for late November),
    # so either one counts.
    if any(
        (season, season_year) in ((s, cycle_season_year(s, planting)), season_of(planting))
        for s, planting in cycles
    ):
        warnings.append({"code": "overlaps_cycle", "field": checked.field.field_name})
    return warnings


def _apply(record: PastHarvest, data: PastHarvestIn, checked: _Checked) -> None:
    season, season_year = season_of(checked.planted)
    record.field_id = checked.field.field_id
    record.crop_id = checked.crop.crop_id
    record.variety_id = checked.variety.variety_id if checked.variety else None
    record.area_planted_ha = data.area_planted_ha
    record.planted_month = checked.planted
    record.harvested_month = checked.harvested
    record.season = season
    record.season_year = season_year
    record.amount = data.amount
    record.amount_unit = QuantityUnit(data.amount_unit)
    record.kg_per_sack = data.kg_per_sack
    record.data_source = data.data_source
    record.fertilizer_bags = data.fertilizer_bags
    record.total_cost_php = data.total_cost_php
    record.notes = data.notes


def _save(db: Session, record: PastHarvest, data: PastHarvestIn, checked: _Checked) -> None:
    warnings = _warnings(db, data, checked, record.past_harvest_id)
    if warnings and not data.confirm:
        db.rollback()
        raise AppError(409, "confirm_warnings", extra={"warnings": warnings})
    _apply(record, data, checked)


def _item(db: Session, user: User, record: PastHarvest) -> PastHarvestItem:
    field = db.get(FarmField, record.field_id)
    crop = db.get(Crop, record.crop_id)
    variety = db.get(CropVariety, record.variety_id) if record.variety_id else None
    return PastHarvestItem(
        past_harvest_id=record.past_harvest_id,
        field_id=record.field_id,
        field_name=field.field_name,
        crop_id=record.crop_id,
        crop_name=crop.crop_name,
        variety_id=record.variety_id,
        variety_name=variety.variety_name if variety else None,
        area_planted_ha=float(record.area_planted_ha),
        planted_month=_month_text(record.planted_month),
        harvested_month=_month_text(record.harvested_month),
        season=record.season,
        season_year=record.season_year,
        amount=float(record.amount),
        amount_unit=record.amount_unit.value,
        kg_per_sack=float(record.kg_per_sack) if record.kg_per_sack is not None else None,
        quantity_kg=float(record.quantity_kg),
        yield_t_ha=float(_t_ha(record.quantity_kg, record.area_planted_ha)),
        data_source=record.data_source,
        fertilizer_bags=record.fertilizer_bags,
        total_cost_php=float(record.total_cost_php) if record.total_cost_php is not None else None,
        notes=record.notes,
        recorded_by_me=record.recorded_by == user.user_id,
    )


def list_past_harvests(db: Session, user: User, farm_id: int) -> list[PastHarvestItem]:
    """The farm's past harvests, latest harvest month first. Owners only."""
    _require_owner(db, user, farm_id)
    records = db.scalars(
        select(PastHarvest)
        .join(FarmField, FarmField.field_id == PastHarvest.field_id)
        .where(FarmField.farm_id == farm_id)
        .order_by(PastHarvest.harvested_month.desc(), PastHarvest.past_harvest_id.desc())
    ).all()
    return [_item(db, user, record) for record in records]


def create_past_harvest(
    db: Session, user: User, farm_id: int, data: PastHarvestIn
) -> PastHarvestItem:
    """Save a new past harvest. Errors: 403 not_farm_member, not_farm_owner; the 422s of
    _check; 409 confirm_warnings with the warnings when there are any and confirm is false."""
    _require_owner(db, user, farm_id)
    checked = _check(db, farm_id, data)
    record = PastHarvest(recorded_by=user.user_id)
    _save(db, record, data, checked)
    db.add(record)
    db.commit()
    db.refresh(record)
    return _item(db, user, record)


def _owned_record(db: Session, user: User, past_harvest_id: int) -> tuple[PastHarvest, int]:
    """The record and its farm, for any current owner of that farm. 404
    past_harvest_not_found also when the caller is not on the farm; 403 not_farm_owner for a
    member who isn't an owner."""
    record = db.get(PastHarvest, past_harvest_id, with_for_update=True)
    farm_id = None
    if record is not None:
        farm_id = db.scalar(select(FarmField.farm_id).where(FarmField.field_id == record.field_id))
    role = farm_role_of(db, user, farm_id) if farm_id is not None else None
    if role is None:
        db.rollback()
        raise AppError(404, "past_harvest_not_found")
    if role != FarmRole.OWNER:
        db.rollback()
        raise AppError(403, "not_farm_owner")
    return record, farm_id


def update_past_harvest(
    db: Session, user: User, past_harvest_id: int, data: PastHarvestIn
) -> PastHarvestItem:
    """Replace a past harvest with the sent record (the field must stay on the same farm).
    recorded_by keeps the member who first recorded it."""
    record, farm_id = _owned_record(db, user, past_harvest_id)
    checked = _check(db, farm_id, data)
    _save(db, record, data, checked)
    record.updated_at = datetime.now(UTC)
    db.commit()
    db.refresh(record)
    return _item(db, user, record)


def delete_past_harvest(db: Session, user: User, past_harvest_id: int) -> None:
    record, _farm_id = _owned_record(db, user, past_harvest_id)
    db.delete(record)
    db.commit()


def delete_recorded_by(db: Session, user_id: int) -> None:
    """Remove the past harvests a member recorded (a processed deletion request). The caller
    commits."""
    db.execute(delete(PastHarvest).where(PastHarvest.recorded_by == user_id))


def counts(db: Session) -> PastHarvestCounts:
    """All-time counts, for the Admin Portal to track collection."""

    def grouped(column, *joins) -> list[NameCount]:
        query = select(column, func.count()).select_from(PastHarvest)
        for target, on in joins:
            query = query.join(target, on)
        rows = db.execute(query.group_by(column).order_by(func.count().desc(), column)).all()
        return [
            NameCount(name=str(getattr(name, "value", name)), count=count) for name, count in rows
        ]

    total = db.scalar(select(func.count()).select_from(PastHarvest)) or 0
    by_crop = grouped(Crop.crop_name, (Crop, Crop.crop_id == PastHarvest.crop_id))
    by_municipality = grouped(
        Barangay.municipality,
        (FarmField, FarmField.field_id == PastHarvest.field_id),
        (Farm, Farm.farm_id == FarmField.farm_id),
        (Barangay, Barangay.barangay_id == Farm.barangay_id),
    )
    by_source = grouped(PastHarvest.data_source)
    return PastHarvestCounts(
        total=total, by_crop=by_crop, by_municipality=by_municipality, by_data_source=by_source
    )


EXPORT_COLUMNS = [
    "record_ref",
    "farm_ref",
    "crop",
    "variety",
    "maturity_class",
    "maturity_days",
    "area_planted_ha",
    "planted_month",
    "harvested_month",
    "months_to_harvest",
    "season",
    "season_year",
    "quantity_kg",
    "yield_t_ha",
    "entered_unit",
    "kg_per_sack",
    "data_source",
    "fertilizer_bags",
    "fertilizer_bags_per_ha",
    "total_cost_php",
    "barangay",
    "psgc_code",
    "municipality",
    "barangay_center_lat",
    "barangay_center_lon",
]


def export_rows(db: Session) -> list[dict]:
    """The anonymized training dataset (Phase 22). No names, mobile or member numbers,
    emails, farm or field names, notes, or database IDs: record_ref and farm_ref are numbers
    assigned in this export only."""
    rows = db.execute(
        select(PastHarvest, Crop, CropVariety, Barangay, Farm.farm_id)
        .join(Crop, Crop.crop_id == PastHarvest.crop_id)
        .outerjoin(CropVariety, CropVariety.variety_id == PastHarvest.variety_id)
        .join(FarmField, FarmField.field_id == PastHarvest.field_id)
        .join(Farm, Farm.farm_id == FarmField.farm_id)
        .join(Barangay, Barangay.barangay_id == Farm.barangay_id)
        .order_by(PastHarvest.harvested_month, PastHarvest.past_harvest_id)
    ).all()
    farm_refs: dict[int, int] = {}
    out = []
    for number, (record, crop, variety, barangay, farm_id) in enumerate(rows, start=1):
        farm_ref = farm_refs.setdefault(farm_id, len(farm_refs) + 1)
        area = record.area_planted_ha
        out.append(
            {
                "record_ref": number,
                "farm_ref": farm_ref,
                "crop": crop.crop_name,
                "variety": variety.variety_name if variety else "",
                "maturity_class": variety.maturity_class.value if variety else "",
                "maturity_days": variety.maturity_days if variety else "",
                "area_planted_ha": f"{area:.4f}",
                "planted_month": _month_text(record.planted_month),
                "harvested_month": _month_text(record.harvested_month),
                "months_to_harvest": _months_between(record.planted_month, record.harvested_month),
                "season": record.season.value,
                "season_year": record.season_year,
                "quantity_kg": f"{record.quantity_kg:.2f}",
                "yield_t_ha": f"{_t_ha(record.quantity_kg, area):.2f}",
                "entered_unit": record.amount_unit.value,
                "kg_per_sack": f"{record.kg_per_sack:.2f}"
                if record.kg_per_sack is not None
                else "",
                "data_source": record.data_source.value,
                "fertilizer_bags": "" if record.fertilizer_bags is None else record.fertilizer_bags,
                "fertilizer_bags_per_ha": (
                    ""
                    if record.fertilizer_bags is None
                    else f"{_round2(Decimal(record.fertilizer_bags) / area)}"
                ),
                "total_cost_php": (
                    f"{record.total_cost_php:.2f}" if record.total_cost_php is not None else ""
                ),
                "barangay": barangay.barangay_name,
                "psgc_code": barangay.psgc_code,
                "municipality": barangay.municipality,
                "barangay_center_lat": f"{barangay.center_latitude}",
                "barangay_center_lon": f"{barangay.center_longitude}",
            }
        )
    return out
