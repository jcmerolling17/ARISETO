from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    Computed,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Integer,
    Numeric,
    SmallInteger,
    String,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.enums import (
    CropSeason,
    PastHarvestSource,
    QuantityUnit,
    crop_season,
    past_harvest_source,
    quantity_unit,
)


class PastHarvest(Base):
    """PAST_HARVEST (Phase 16): a harvest from a season before the farm used ARISETO, recorded
    by a farm owner as training data for the yield model. It is kept apart from CROP_CYCLE and
    HARVEST_RECORD, so it never creates cycles, tasks, reminders or notifications and never
    changes current-season totals or reports. Months are stored as their first day; season and
    season_year come from the planting month. variety_id is NULL for "Other or not sure".
    quantity_kg is generated: amount, times kg_per_sack when the amount is in sacks."""

    __tablename__ = "past_harvest"
    __table_args__ = (
        CheckConstraint("area_planted_ha > 0", name="area_positive"),
        CheckConstraint(
            "EXTRACT(DAY FROM planted_month) = 1 AND EXTRACT(DAY FROM harvested_month) = 1",
            name="months_first_day",
        ),
        CheckConstraint(
            "harvested_month > planted_month "
            "AND harvested_month <= planted_month + INTERVAL '12 months'",
            name="harvest_after_planting",
        ),
        CheckConstraint("harvested_month >= DATE '2020-01-01'", name="from_2020"),
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint("amount_unit IN ('kg', 'sack')", name="unit_kg_or_sack"),
        CheckConstraint(
            "(amount_unit = 'sack') = (kg_per_sack IS NOT NULL)", name="kg_per_sack_with_sacks"
        ),
        CheckConstraint(
            "kg_per_sack IS NULL OR kg_per_sack BETWEEN 5 AND 100", name="kg_per_sack_range"
        ),
        CheckConstraint(
            "fertilizer_bags IS NULL OR fertilizer_bags BETWEEN 0 AND 999",
            name="fertilizer_bags_range",
        ),
        CheckConstraint("total_cost_php IS NULL OR total_cost_php > 0", name="total_cost_positive"),
    )

    past_harvest_id: Mapped[int] = mapped_column(Integer, Identity(always=True), primary_key=True)
    field_id: Mapped[int] = mapped_column(ForeignKey("field.field_id"), index=True)
    recorded_by: Mapped[int] = mapped_column(ForeignKey("users.user_id"), index=True)
    crop_id: Mapped[int] = mapped_column(SmallInteger, ForeignKey("crop.crop_id"), index=True)
    variety_id: Mapped[int | None] = mapped_column(ForeignKey("crop_variety.variety_id"))
    area_planted_ha: Mapped[Decimal] = mapped_column(Numeric(10, 4))
    planted_month: Mapped[date] = mapped_column(Date)
    harvested_month: Mapped[date] = mapped_column(Date)
    season: Mapped[CropSeason] = mapped_column(crop_season)
    season_year: Mapped[int] = mapped_column(SmallInteger)
    amount: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    amount_unit: Mapped[QuantityUnit] = mapped_column(quantity_unit)
    kg_per_sack: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    quantity_kg: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), Computed("amount * COALESCE(kg_per_sack, 1)", persisted=True)
    )
    data_source: Mapped[PastHarvestSource] = mapped_column(past_harvest_source)
    fertilizer_bags: Mapped[int | None] = mapped_column(SmallInteger)
    total_cost_php: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    notes: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
