from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.enums import FarmRole, InvitationStatus, farm_role, invitation_status


class FarmInvitation(Base):
    """FARM_INVITATION (Phase 17B): a farm owner's invitation for another active member to
    join the farm as a worker or co-owner. Nothing about the farm is shared until the invited
    member accepts; accepting adds their FARM_ASSIGNMENT row. invited_mobile_no is the number
    the owner typed, so the owner never learns a changed number; a processed deletion request
    replaces it with the account's D<user_id>."""

    __tablename__ = "farm_invitation"
    __table_args__ = (
        CheckConstraint("role_on_farm IN ('owner', 'worker')", name="owner_or_worker"),
        CheckConstraint("expires_at > created_at", name="expires_after_created"),
        CheckConstraint(
            "(status = 'pending') = (responded_at IS NULL)", name="responded_unless_pending"
        ),
        # One pending invitation per farm and member.
        Index(
            "uq_farm_invitation_pending",
            "farm_id",
            "invited_user_id",
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
    )

    invitation_id: Mapped[int] = mapped_column(Integer, Identity(always=True), primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farm.farm_id"), index=True)
    invited_user_id: Mapped[int] = mapped_column(ForeignKey("users.user_id"), index=True)
    invited_mobile_no: Mapped[str] = mapped_column(String(13))
    invited_by: Mapped[int] = mapped_column(ForeignKey("users.user_id"))
    role_on_farm: Mapped[FarmRole] = mapped_column(farm_role)
    status: Mapped[InvitationStatus] = mapped_column(
        invitation_status, server_default=InvitationStatus.PENDING.value
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    responded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class FarmInvitationAttempt(Base):
    """One "Send invitation" by an owner that got as far as looking up the number, whether
    or not an invitation was made (Phase 17B). The daily limit counts these, so a farm can't
    be used to test many numbers for ARISETO accounts. Rows older than two days are removed
    when a new one is added."""

    __tablename__ = "farm_invitation_attempt"

    attempt_id: Mapped[int] = mapped_column(Integer, Identity(always=True), primary_key=True)
    farm_id: Mapped[int] = mapped_column(ForeignKey("farm.farm_id"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.user_id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
