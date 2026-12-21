"""Past harvests (Phase 16): harvests a farm owner records from seasons before using ARISETO,
kept apart from crop_cycle and harvest_record so they never create cycles, tasks, reminders or
notifications and never change current-season totals or reports. They are training data for
the yield model. quantity_kg is a stored generated column: amount, times kg_per_sack when the
amount is in sacks.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

crop_season = postgresql.ENUM("wet", "dry", name="crop_season", create_type=False)
quantity_unit = postgresql.ENUM(
    "kg", "sack", "liter", "bag", "hour", name="quantity_unit", create_type=False
)
past_harvest_source = postgresql.ENUM(
    "written_record", "memory", name="past_harvest_source", create_type=False
)


def upgrade() -> None:
    past_harvest_source.create(op.get_bind(), checkfirst=False)
    op.create_table(
        "past_harvest",
        sa.Column("past_harvest_id", sa.Integer(), sa.Identity(always=True), nullable=False),
        sa.Column("field_id", sa.Integer(), nullable=False),
        sa.Column("recorded_by", sa.Integer(), nullable=False),
        sa.Column("crop_id", sa.SmallInteger(), nullable=False),
        sa.Column("variety_id", sa.Integer(), nullable=True),
        sa.Column("area_planted_ha", sa.Numeric(10, 4), nullable=False),
        sa.Column("planted_month", sa.Date(), nullable=False),
        sa.Column("harvested_month", sa.Date(), nullable=False),
        sa.Column("season", crop_season, nullable=False),
        sa.Column("season_year", sa.SmallInteger(), nullable=False),
        sa.Column("amount", sa.Numeric(10, 2), nullable=False),
        sa.Column("amount_unit", quantity_unit, nullable=False),
        sa.Column("kg_per_sack", sa.Numeric(6, 2), nullable=True),
        sa.Column(
            "quantity_kg",
            sa.Numeric(12, 2),
            sa.Computed("amount * COALESCE(kg_per_sack, 1)", persisted=True),
            nullable=False,
        ),
        sa.Column("data_source", past_harvest_source, nullable=False),
        sa.Column("fertilizer_bags", sa.SmallInteger(), nullable=True),
        sa.Column("total_cost_php", sa.Numeric(12, 2), nullable=True),
        sa.Column("notes", sa.String(500), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("area_planted_ha > 0", name=op.f("ck_past_harvest_area_positive")),
        sa.CheckConstraint(
            "EXTRACT(DAY FROM planted_month) = 1 AND EXTRACT(DAY FROM harvested_month) = 1",
            name=op.f("ck_past_harvest_months_first_day"),
        ),
        sa.CheckConstraint(
            "harvested_month > planted_month "
            "AND harvested_month <= planted_month + INTERVAL '12 months'",
            name=op.f("ck_past_harvest_harvest_after_planting"),
        ),
        sa.CheckConstraint(
            "harvested_month >= DATE '2020-01-01'", name=op.f("ck_past_harvest_from_2020")
        ),
        sa.CheckConstraint("amount > 0", name=op.f("ck_past_harvest_amount_positive")),
        sa.CheckConstraint(
            "amount_unit IN ('kg', 'sack')", name=op.f("ck_past_harvest_unit_kg_or_sack")
        ),
        sa.CheckConstraint(
            "(amount_unit = 'sack') = (kg_per_sack IS NOT NULL)",
            name=op.f("ck_past_harvest_kg_per_sack_with_sacks"),
        ),
        sa.CheckConstraint(
            "kg_per_sack IS NULL OR kg_per_sack BETWEEN 5 AND 100",
            name=op.f("ck_past_harvest_kg_per_sack_range"),
        ),
        sa.CheckConstraint(
            "fertilizer_bags IS NULL OR fertilizer_bags BETWEEN 0 AND 999",
            name=op.f("ck_past_harvest_fertilizer_bags_range"),
        ),
        sa.CheckConstraint(
            "total_cost_php IS NULL OR total_cost_php > 0",
            name=op.f("ck_past_harvest_total_cost_positive"),
        ),
        sa.ForeignKeyConstraint(
            ["field_id"], ["field.field_id"], name=op.f("fk_past_harvest_field_id_field")
        ),
        sa.ForeignKeyConstraint(
            ["recorded_by"], ["users.user_id"], name=op.f("fk_past_harvest_recorded_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["crop_id"], ["crop.crop_id"], name=op.f("fk_past_harvest_crop_id_crop")
        ),
        sa.ForeignKeyConstraint(
            ["variety_id"],
            ["crop_variety.variety_id"],
            name=op.f("fk_past_harvest_variety_id_crop_variety"),
        ),
        sa.PrimaryKeyConstraint("past_harvest_id", name=op.f("pk_past_harvest")),
    )
    op.create_index(op.f("ix_past_harvest_field_id"), "past_harvest", ["field_id"])
    op.create_index(op.f("ix_past_harvest_crop_id"), "past_harvest", ["crop_id"])
    op.create_index(op.f("ix_past_harvest_recorded_by"), "past_harvest", ["recorded_by"])


def downgrade() -> None:
    op.drop_index(op.f("ix_past_harvest_recorded_by"), table_name="past_harvest")
    op.drop_index(op.f("ix_past_harvest_crop_id"), table_name="past_harvest")
    op.drop_index(op.f("ix_past_harvest_field_id"), table_name="past_harvest")
    op.drop_table("past_harvest")
    past_harvest_source.drop(op.get_bind(), checkfirst=False)
