"""Farm members (Phase 17B): farm owners invite other active members to their farm as a worker
or co-owner. farm_invitation keeps each invitation and its answer; accepting adds the member's
farm_assignment row. farm_invitation_attempt counts "Send invitation" tries for the daily
limit. notification gets four farm-member types and the invitation the first three are about.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

farm_role = postgresql.ENUM(
    "owner", "operator", "tenant", "worker", name="farm_role", create_type=False
)
invitation_status = postgresql.ENUM(
    "pending",
    "accepted",
    "declined",
    "cancelled",
    "expired",
    name="invitation_status",
    create_type=False,
)

OLD_NOTIFICATION_TYPES = (
    "weather_alert",
    "task_reminder",
    "growth_stage",
    "yield_update",
    "disease_detected",
)
NEW_NOTIFICATION_TYPES = (
    "farm_invitation",
    "invitation_accepted",
    "invitation_declined",
    "farm_removed",
)
# The notification checks that compare type with a value; the type change in downgrade
# drops and re-creates them.
TYPE_CHECKS = {
    "ck_notification_alert_id_with_type": "(type = 'weather_alert') = (alert_id IS NOT NULL)",
    "ck_notification_activity_id_with_type": (
        "(type = 'task_reminder') = (activity_id IS NOT NULL)"
    ),
}
INVITATION_CHECK = (
    "(type::text IN ('farm_invitation', 'invitation_accepted', 'invitation_declined'))"
    " = (invitation_id IS NOT NULL)"
)


def upgrade() -> None:
    for value in NEW_NOTIFICATION_TYPES:
        op.execute(f"ALTER TYPE notification_type ADD VALUE IF NOT EXISTS '{value}'")
    invitation_status.create(op.get_bind(), checkfirst=False)

    op.create_table(
        "farm_invitation",
        sa.Column("invitation_id", sa.Integer(), sa.Identity(always=True), nullable=False),
        sa.Column("farm_id", sa.Integer(), nullable=False),
        sa.Column("invited_user_id", sa.Integer(), nullable=False),
        sa.Column("invited_mobile_no", sa.String(13), nullable=False),
        sa.Column("invited_by", sa.Integer(), nullable=False),
        sa.Column("role_on_farm", farm_role, nullable=False),
        sa.Column("status", invitation_status, server_default="pending", nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("responded_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "role_on_farm IN ('owner', 'worker')", name=op.f("ck_farm_invitation_owner_or_worker")
        ),
        sa.CheckConstraint(
            "expires_at > created_at", name=op.f("ck_farm_invitation_expires_after_created")
        ),
        sa.CheckConstraint(
            "(status = 'pending') = (responded_at IS NULL)",
            name=op.f("ck_farm_invitation_responded_unless_pending"),
        ),
        sa.ForeignKeyConstraint(
            ["farm_id"], ["farm.farm_id"], name=op.f("fk_farm_invitation_farm_id_farm")
        ),
        sa.ForeignKeyConstraint(
            ["invited_user_id"],
            ["users.user_id"],
            name=op.f("fk_farm_invitation_invited_user_id_users"),
        ),
        sa.ForeignKeyConstraint(
            ["invited_by"], ["users.user_id"], name=op.f("fk_farm_invitation_invited_by_users")
        ),
        sa.PrimaryKeyConstraint("invitation_id", name=op.f("pk_farm_invitation")),
    )
    op.create_index(op.f("ix_farm_invitation_farm_id"), "farm_invitation", ["farm_id"])
    op.create_index(
        op.f("ix_farm_invitation_invited_user_id"), "farm_invitation", ["invited_user_id"]
    )
    op.create_index(
        "uq_farm_invitation_pending",
        "farm_invitation",
        ["farm_id", "invited_user_id"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )

    op.create_table(
        "farm_invitation_attempt",
        sa.Column("attempt_id", sa.Integer(), sa.Identity(always=True), nullable=False),
        sa.Column("farm_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["farm_id"], ["farm.farm_id"], name=op.f("fk_farm_invitation_attempt_farm_id_farm")
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.user_id"], name=op.f("fk_farm_invitation_attempt_user_id_users")
        ),
        sa.PrimaryKeyConstraint("attempt_id", name=op.f("pk_farm_invitation_attempt")),
    )
    op.create_index(
        op.f("ix_farm_invitation_attempt_farm_id"), "farm_invitation_attempt", ["farm_id"]
    )

    op.add_column("notification", sa.Column("invitation_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        op.f("fk_notification_invitation_id_farm_invitation"),
        "notification",
        "farm_invitation",
        ["invitation_id"],
        ["invitation_id"],
    )
    op.create_check_constraint(
        op.f("ck_notification_invitation_id_with_type"), "notification", INVITATION_CHECK
    )


def downgrade() -> None:
    # PostgreSQL can't remove values from a type, so notification_type is made again without
    # the farm-member values. Their notifications would no longer fit: stop rather than
    # delete them.
    bind = op.get_bind()
    used = bind.execute(
        sa.text("SELECT count(*) FROM notification WHERE type::text = ANY(:types)"),
        {"types": list(NEW_NOTIFICATION_TYPES)},
    ).scalar()
    if used:
        raise RuntimeError(
            f"{used} farm-member notifications exist; delete them before downgrading 0013."
        )

    op.drop_constraint(
        op.f("ck_notification_invitation_id_with_type"), "notification", type_="check"
    )
    op.drop_constraint(
        op.f("fk_notification_invitation_id_farm_invitation"), "notification", type_="foreignkey"
    )
    op.drop_column("notification", "invitation_id")

    op.drop_index(op.f("ix_farm_invitation_attempt_farm_id"), table_name="farm_invitation_attempt")
    op.drop_table("farm_invitation_attempt")
    op.drop_index("uq_farm_invitation_pending", table_name="farm_invitation")
    op.drop_index(op.f("ix_farm_invitation_invited_user_id"), table_name="farm_invitation")
    op.drop_index(op.f("ix_farm_invitation_farm_id"), table_name="farm_invitation")
    op.drop_table("farm_invitation")
    invitation_status.drop(op.get_bind(), checkfirst=False)

    for name in TYPE_CHECKS:
        op.drop_constraint(op.f(name), "notification", type_="check")
    op.execute("ALTER TYPE notification_type RENAME TO notification_type_0013")
    values = ", ".join(f"'{value}'" for value in OLD_NOTIFICATION_TYPES)
    op.execute(f"CREATE TYPE notification_type AS ENUM ({values})")
    op.execute(
        "ALTER TABLE notification ALTER COLUMN type TYPE notification_type "
        "USING type::text::notification_type"
    )
    op.execute("DROP TYPE notification_type_0013")
    for name, condition in TYPE_CHECKS.items():
        op.create_check_constraint(op.f(name), "notification", condition)
