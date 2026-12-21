"""The caller's in-app notifications (Section 6). A member only ever sees their own; someone
else's notification is 404 notification_not_found, so IDs are never revealed."""

from datetime import UTC, datetime

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.models import Barangay, Farm, FarmInvitation, Notification, User
from app.models.enums import NotificationType
from app.schemas.notification import (
    NotificationInvitation,
    NotificationItem,
    NotificationList,
    NotificationRead,
    ReadAllResult,
)


def list_notifications(
    db: Session,
    user: User,
    *,
    unread_only: bool = False,
    type: NotificationType | None = None,
    limit: int = 20,
    offset: int = 0,
) -> NotificationList:
    """Newest first (then the highest ID). unread_count ignores the filters."""
    query = select(Notification).where(Notification.user_id == user.user_id)
    if unread_only:
        query = query.where(Notification.read_at.is_(None))
    if type is not None:
        query = query.where(Notification.type == type)
    rows = db.scalars(
        query.order_by(Notification.created_at.desc(), Notification.notification_id.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    unread = db.scalar(
        select(func.count()).where(
            Notification.user_id == user.user_id, Notification.read_at.is_(None)
        )
    )
    return NotificationList(unread_count=unread, items=_with_farm_details(db, rows))


def _with_farm_details(db: Session, rows: list[Notification]) -> list[NotificationItem]:
    """Each notification with its farm's name and, for the invitation types, the invitation
    (Phase 17B)."""
    from app.services.member_service import expire_overdue  # it imports farm_service

    farm_ids = {row.farm_id for row in rows if row.farm_id is not None}
    invitation_ids = {row.invitation_id for row in rows if row.invitation_id is not None}
    farm_names = dict(
        db.execute(select(Farm.farm_id, Farm.farm_name).where(Farm.farm_id.in_(farm_ids))).all()
        if farm_ids
        else []
    )
    invitations: dict[int, tuple] = {}
    if invitation_ids:
        expire_overdue(db)
        db.commit()
        inviter = User.__table__.alias("inviter")
        invited = User.__table__.alias("invited")
        for invitation, farm, barangay, by_first, by_last, first, last in db.execute(
            select(
                FarmInvitation,
                Farm,
                Barangay,
                inviter.c.first_name,
                inviter.c.last_name,
                invited.c.first_name,
                invited.c.last_name,
            )
            .join(Farm, Farm.farm_id == FarmInvitation.farm_id)
            .join(Barangay, Barangay.barangay_id == Farm.barangay_id)
            .join(inviter, inviter.c.user_id == FarmInvitation.invited_by)
            .join(invited, invited.c.user_id == FarmInvitation.invited_user_id)
            .where(FarmInvitation.invitation_id.in_(invitation_ids))
        ):
            invitations[invitation.invitation_id] = (
                invitation,
                farm,
                barangay,
                f"{by_first} {by_last}".strip(),
                f"{first} {last}".strip(),
            )

    items = []
    for row in rows:
        item = NotificationItem.model_validate(row)
        item.farm_name = farm_names.get(row.farm_id)
        found = invitations.get(row.invitation_id)
        if found is not None:
            invitation, farm, barangay, inviter_name, invited_name = found
            label = None
            if row.type == NotificationType.INVITATION_ACCEPTED:
                label = invited_name
            elif row.type == NotificationType.INVITATION_DECLINED:
                # A processed deletion replaces the number; show the account's new name.
                typed = invitation.invited_mobile_no
                label = typed if typed.startswith("+") else invited_name
            item.invitation = NotificationInvitation(
                invitation_id=invitation.invitation_id,
                status=invitation.status,
                role_on_farm=invitation.role_on_farm,
                farm_name=farm.farm_name,
                barangay_name=barangay.barangay_name,
                municipality=barangay.municipality,
                invited_by_name=inviter_name,
                expires_at=invitation.expires_at,
                member_label=label,
            )
        items.append(item)
    return items


def mark_read(
    db: Session, user: User, notification_id: int, now: datetime | None = None
) -> NotificationRead:
    """Set read_at once; marking it again keeps the first time."""
    notification = db.scalar(
        select(Notification)
        .where(
            Notification.notification_id == notification_id,
            Notification.user_id == user.user_id,
        )
        .with_for_update()
    )
    if notification is None:
        raise AppError(404, "notification_not_found")
    if notification.read_at is None:
        notification.read_at = now or datetime.now(UTC)
        db.commit()
    return NotificationRead(
        notification_id=notification.notification_id, read_at=notification.read_at
    )


def mark_all_read(db: Session, user: User, now: datetime | None = None) -> ReadAllResult:
    """Mark every unread notification of the caller read; returns how many changed."""
    result = db.execute(
        update(Notification)
        .where(Notification.user_id == user.user_id, Notification.read_at.is_(None))
        .values(read_at=now or datetime.now(UTC))
    )
    db.commit()
    return ReadAllResult(updated=result.rowcount)
