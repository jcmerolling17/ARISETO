"""Farm members (Phase 17B): owners invite active members as a worker or co-owner, invited
members accept or decline, owners cancel invitations and remove members, and members leave.
A farm always keeps at least one owner (except after an owner's account deletion is
processed). Permissions on the farm follow FARM_ASSIGNMENT.role_on_farm, as before.

Privacy: owners see members' names, roles and joined dates, never their mobile numbers; a
pending invitation shows only the number the owner typed. Every number that can't be invited
gets the same answer, and "Send invitation" tries count towards a daily limit per farm."""

from datetime import UTC, datetime, time, timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.core.seasons import PHILIPPINE_TIME
from app.models import (
    Barangay,
    Farm,
    FarmAssignment,
    FarmInvitation,
    FarmInvitationAttempt,
    Notification,
    User,
)
from app.models.enums import (
    AccountStatus,
    FarmRole,
    InvitationStatus,
    NotificationType,
    UserRole,
)
from app.schemas.member import (
    FarmMembers,
    InvitationAnswer,
    InvitationCreate,
    MemberItem,
    MyInvitation,
    PendingInvitation,
)
from app.services.farm_service import farm_role_of

INVITATION_DAYS = 14
MAX_MEMBERS = 20  # members and pending invitations together
MAX_ATTEMPTS_PER_DAY = 20  # "Send invitation" tries per farm per Philippine day
ATTEMPTS_KEPT = timedelta(days=2)

# The stored title and body are English; the app shows these notifications in the member's
# language from the farm and invitation details.
TITLE_INVITATION = "Farm invitation"
TITLE_MEMBERS = "Farm members"


def full_name(user: User) -> str:
    return f"{user.first_name} {user.last_name}".strip()


def _now() -> datetime:
    return datetime.now(UTC)


def expire_overdue(db: Session, now: datetime | None = None) -> None:
    """Store pending invitations past expires_at as expired (answered when they expired)."""
    db.execute(
        update(FarmInvitation)
        .where(
            FarmInvitation.status == InvitationStatus.PENDING,
            FarmInvitation.expires_at <= (now or _now()),
        )
        .values(status=InvitationStatus.EXPIRED, responded_at=FarmInvitation.expires_at)
    )


def _require_owner(db: Session, user: User, farm_id: int) -> None:
    """403 not_farm_member (also for a farm that doesn't exist), 403 not_farm_owner."""
    role = farm_role_of(db, user, farm_id)
    if role is None:
        raise AppError(403, "not_farm_member")
    if role != FarmRole.OWNER:
        raise AppError(403, "not_farm_owner")


def _lock_farm(db: Session, farm_id: int) -> Farm:
    """The farm row, locked until commit, so member changes on one farm happen one at a time."""
    return db.get(Farm, farm_id, with_for_update=True)


def _owner_count(db: Session, farm_id: int) -> int:
    return db.scalar(
        select(func.count()).where(
            FarmAssignment.farm_id == farm_id, FarmAssignment.role_on_farm == FarmRole.OWNER
        )
    )


def _member_count(db: Session, farm_id: int) -> int:
    return db.scalar(select(func.count()).where(FarmAssignment.farm_id == farm_id))


def _pending_count(db: Session, farm_id: int) -> int:
    return db.scalar(
        select(func.count()).where(
            FarmInvitation.farm_id == farm_id, FarmInvitation.status == InvitationStatus.PENDING
        )
    )


def _start_of_philippine_day(now: datetime) -> datetime:
    today = now.astimezone(PHILIPPINE_TIME).date()
    return datetime.combine(today, time(0), tzinfo=PHILIPPINE_TIME)


def list_members(db: Session, user: User, farm_id: int) -> FarmMembers:
    """The farm's members and pending invitations, for its owners.

    Errors: 403 not_farm_member, not_farm_owner."""
    _require_owner(db, user, farm_id)
    expire_overdue(db)
    db.commit()
    rows = db.execute(
        select(FarmAssignment, User)
        .join(User, User.user_id == FarmAssignment.user_id)
        .where(FarmAssignment.farm_id == farm_id)
        .order_by(
            (FarmAssignment.role_on_farm != FarmRole.OWNER),
            FarmAssignment.assigned_at,
            FarmAssignment.assignment_id,
        )
    )
    members = [
        MemberItem(
            user_id=member.user_id,
            name=full_name(member),
            role_on_farm=assignment.role_on_farm,
            joined_at=assignment.assigned_at,
            is_me=member.user_id == user.user_id,
        )
        for assignment, member in rows
    ]
    invitations = [
        PendingInvitation(
            invitation_id=invitation.invitation_id,
            mobile_no=invitation.invited_mobile_no,
            role_on_farm=invitation.role_on_farm,
            created_at=invitation.created_at,
            expires_at=invitation.expires_at,
        )
        for invitation in db.scalars(
            select(FarmInvitation)
            .where(
                FarmInvitation.farm_id == farm_id,
                FarmInvitation.status == InvitationStatus.PENDING,
            )
            .order_by(FarmInvitation.created_at, FarmInvitation.invitation_id)
        )
    ]
    return FarmMembers(members=members, invitations=invitations, max_members=MAX_MEMBERS)


def invite(db: Session, user: User, farm_id: int, data: InvitationCreate) -> PendingInvitation:
    """Invite the member with this mobile number to the farm.

    Errors, in this order: 403 not_farm_member, not_farm_owner; 422 own_number;
    429 too_many_invitations (20 tries per farm per Philippine day, counted before the
    number is looked up); 422 cannot_invite (no account, not approved, deactivated, deleted
    or an administrator: one answer for all); 409 already_member, already_invited, farm_full.
    """
    _require_owner(db, user, farm_id)
    if data.mobile_no == user.mobile_no:
        raise AppError(422, "own_number")

    now = _now()
    _lock_farm(db, farm_id)
    tries_today = db.scalar(
        select(func.count()).where(
            FarmInvitationAttempt.farm_id == farm_id,
            FarmInvitationAttempt.created_at >= _start_of_philippine_day(now),
        )
    )
    if tries_today >= MAX_ATTEMPTS_PER_DAY:
        db.rollback()
        raise AppError(429, "too_many_invitations")
    db.execute(
        delete(FarmInvitationAttempt).where(FarmInvitationAttempt.created_at < now - ATTEMPTS_KEPT)
    )
    db.add(FarmInvitationAttempt(farm_id=farm_id, user_id=user.user_id, created_at=now))
    db.commit()  # the try counts even when the number can't be invited

    _lock_farm(db, farm_id)
    expire_overdue(db, now)
    invited = db.scalar(select(User).where(User.mobile_no == data.mobile_no))
    if (
        invited is None
        or invited.role != UserRole.MEMBER
        or invited.account_status != AccountStatus.ACTIVE
    ):
        db.rollback()
        raise AppError(422, "cannot_invite")
    if farm_role_of(db, invited, farm_id) is not None:
        db.rollback()
        raise AppError(409, "already_member")
    already = db.scalar(
        select(FarmInvitation.invitation_id).where(
            FarmInvitation.farm_id == farm_id,
            FarmInvitation.invited_user_id == invited.user_id,
            FarmInvitation.status == InvitationStatus.PENDING,
        )
    )
    if already is not None:
        db.rollback()
        raise AppError(409, "already_invited")
    if _member_count(db, farm_id) + _pending_count(db, farm_id) >= MAX_MEMBERS:
        db.rollback()
        raise AppError(409, "farm_full", extra={"max_members": MAX_MEMBERS})

    farm = db.get(Farm, farm_id)
    invitation = FarmInvitation(
        farm_id=farm_id,
        invited_user_id=invited.user_id,
        invited_mobile_no=data.mobile_no,
        invited_by=user.user_id,
        role_on_farm=FarmRole(data.role_on_farm),
        created_at=now,
        expires_at=now + timedelta(days=INVITATION_DAYS),
    )
    db.add(invitation)
    db.flush()
    role = "co-owner" if invitation.role_on_farm == FarmRole.OWNER else "worker"
    db.add(
        Notification(
            user_id=invited.user_id,
            farm_id=farm_id,
            invitation_id=invitation.invitation_id,
            type=NotificationType.FARM_INVITATION,
            title=TITLE_INVITATION,
            body=f"{full_name(user)} invited you to join {farm.farm_name} as {role}.",
        )
    )
    db.commit()
    return PendingInvitation(
        invitation_id=invitation.invitation_id,
        mobile_no=invitation.invited_mobile_no,
        role_on_farm=invitation.role_on_farm,
        created_at=invitation.created_at,
        expires_at=invitation.expires_at,
    )


def cancel_invitation(db: Session, user: User, invitation_id: int) -> InvitationAnswer:
    """Cancel a pending invitation of a farm the caller owns.

    Errors: 404 invitation_not_found (also when the caller is not on the farm);
    403 not_farm_owner; 409 invitation_not_pending (with its status)."""
    invitation = db.get(FarmInvitation, invitation_id)
    role = farm_role_of(db, user, invitation.farm_id) if invitation is not None else None
    if role is None:
        raise AppError(404, "invitation_not_found")
    if role != FarmRole.OWNER:
        raise AppError(403, "not_farm_owner")
    _lock_farm(db, invitation.farm_id)
    expire_overdue(db)
    db.refresh(invitation)
    if invitation.status != InvitationStatus.PENDING:
        db.commit()
        raise AppError(409, "invitation_not_pending", extra={"status": invitation.status})
    invitation.status = InvitationStatus.CANCELLED
    invitation.responded_at = _now()
    db.commit()
    return InvitationAnswer(
        invitation_id=invitation.invitation_id, farm_id=invitation.farm_id, status=invitation.status
    )


def my_invitations(db: Session, user: User) -> list[MyInvitation]:
    """The caller's pending invitations, newest first."""
    expire_overdue(db)
    db.commit()
    inviter = User.__table__.alias("inviter")
    rows = db.execute(
        select(FarmInvitation, Farm, Barangay, inviter.c.first_name, inviter.c.last_name)
        .join(Farm, Farm.farm_id == FarmInvitation.farm_id)
        .join(Barangay, Barangay.barangay_id == Farm.barangay_id)
        .join(inviter, inviter.c.user_id == FarmInvitation.invited_by)
        .where(
            FarmInvitation.invited_user_id == user.user_id,
            FarmInvitation.status == InvitationStatus.PENDING,
        )
        .order_by(FarmInvitation.created_at.desc(), FarmInvitation.invitation_id.desc())
    )
    return [
        MyInvitation(
            invitation_id=invitation.invitation_id,
            farm_name=farm.farm_name,
            barangay_name=barangay.barangay_name,
            municipality=barangay.municipality,
            invited_by_name=f"{first} {last}".strip(),
            role_on_farm=invitation.role_on_farm,
            created_at=invitation.created_at,
            expires_at=invitation.expires_at,
        )
        for invitation, farm, barangay, first, last in rows
    ]


def _own_pending(db: Session, user: User, invitation_id: int) -> FarmInvitation:
    """The caller's invitation, locked with its farm, still pending.

    Errors: 404 invitation_not_found (also someone else's); 409 invitation_expired,
    invitation_not_pending (with its status)."""
    invitation = db.get(FarmInvitation, invitation_id)
    if invitation is None or invitation.invited_user_id != user.user_id:
        raise AppError(404, "invitation_not_found")
    _lock_farm(db, invitation.farm_id)
    expire_overdue(db)
    db.refresh(invitation)
    if invitation.status == InvitationStatus.EXPIRED:
        db.commit()
        raise AppError(409, "invitation_expired")
    if invitation.status != InvitationStatus.PENDING:
        db.commit()
        raise AppError(409, "invitation_not_pending", extra={"status": invitation.status})
    return invitation


def _tell_inviter(db: Session, invitation: FarmInvitation, kind: NotificationType, body: str):
    """Notify the owner who sent the invitation, if they are still an owner of the farm."""
    inviter = db.get(User, invitation.invited_by)
    still_owner = farm_role_of(db, inviter, invitation.farm_id) == FarmRole.OWNER
    if still_owner and inviter.account_status == AccountStatus.ACTIVE:
        db.add(
            Notification(
                user_id=inviter.user_id,
                farm_id=invitation.farm_id,
                invitation_id=invitation.invitation_id,
                type=kind,
                title=TITLE_INVITATION,
                body=body,
            )
        )


def accept(db: Session, user: User, invitation_id: int) -> InvitationAnswer:
    """Join the farm with the invitation's role; the inviting owner is notified.

    Errors: 404 invitation_not_found; 409 invitation_expired, invitation_not_pending,
    farm_full."""
    invitation = _own_pending(db, user, invitation_id)
    farm = db.get(Farm, invitation.farm_id)
    if farm_role_of(db, user, farm.farm_id) is None:
        if _member_count(db, farm.farm_id) >= MAX_MEMBERS:
            db.rollback()
            raise AppError(409, "farm_full", extra={"max_members": MAX_MEMBERS})
        db.add(
            FarmAssignment(
                farm_id=farm.farm_id, user_id=user.user_id, role_on_farm=invitation.role_on_farm
            )
        )
    invitation.status = InvitationStatus.ACCEPTED
    invitation.responded_at = _now()
    _tell_inviter(
        db,
        invitation,
        NotificationType.INVITATION_ACCEPTED,
        f"{full_name(user)} accepted your invitation to {farm.farm_name}.",
    )
    db.commit()
    return InvitationAnswer(
        invitation_id=invitation.invitation_id, farm_id=farm.farm_id, status=invitation.status
    )


def decline(db: Session, user: User, invitation_id: int) -> InvitationAnswer:
    """Say no to the invitation; the inviting owner is notified (by the number they typed).

    Errors: 404 invitation_not_found; 409 invitation_expired, invitation_not_pending."""
    invitation = _own_pending(db, user, invitation_id)
    farm = db.get(Farm, invitation.farm_id)
    invitation.status = InvitationStatus.DECLINED
    invitation.responded_at = _now()
    _tell_inviter(
        db,
        invitation,
        NotificationType.INVITATION_DECLINED,
        f"{invitation.invited_mobile_no} declined your invitation to {farm.farm_name}.",
    )
    db.commit()
    return InvitationAnswer(
        invitation_id=invitation.invitation_id, farm_id=farm.farm_id, status=invitation.status
    )


def _drop_member(db: Session, farm_id: int, user_id: int) -> None:
    """Remove the assignment and the member's notifications about the farm: opening them
    would fail, and they describe the farm's activity."""
    db.execute(
        delete(FarmAssignment).where(
            FarmAssignment.farm_id == farm_id, FarmAssignment.user_id == user_id
        )
    )
    db.execute(
        delete(Notification).where(Notification.user_id == user_id, Notification.farm_id == farm_id)
    )


def leave(db: Session, user: User, farm_id: int) -> None:
    """Leave the farm. Expenses the member recorded stay on the farm.

    Errors: 403 not_farm_member (also for a farm that doesn't exist); 409 last_owner."""
    _lock_farm(db, farm_id)
    role = farm_role_of(db, user, farm_id)
    if role is None:
        db.rollback()
        raise AppError(403, "not_farm_member")
    if role == FarmRole.OWNER and _owner_count(db, farm_id) <= 1:
        db.rollback()
        raise AppError(409, "last_owner")
    _drop_member(db, farm_id, user.user_id)
    db.commit()


def remove_member(db: Session, user: User, farm_id: int, member_id: int) -> None:
    """An owner removes a member (another owner too); the removed member is notified.
    Removing yourself is leaving.

    Errors: 403 not_farm_member, not_farm_owner; 404 member_not_found; 409 last_owner."""
    if member_id == user.user_id:
        _require_owner(db, user, farm_id)
        leave(db, user, farm_id)
        return
    _require_owner(db, user, farm_id)
    farm = _lock_farm(db, farm_id)
    member = db.get(User, member_id)
    if member is None or farm_role_of(db, member, farm_id) is None:
        db.rollback()
        raise AppError(404, "member_not_found")
    _drop_member(db, farm_id, member_id)
    db.add(
        Notification(
            user_id=member_id,
            farm_id=farm_id,
            type=NotificationType.FARM_REMOVED,
            title=TITLE_MEMBERS,
            body=f"You're no longer a member of {farm.farm_name}.",
        )
    )
    db.commit()


def remove_account(db: Session, user: User) -> None:
    """For a processed deletion request (caller commits): the member leaves every farm, even
    as its only owner, and their pending invitations, received or sent, are cancelled.
    Invitations to them no longer keep their old number."""
    now = _now()
    db.execute(delete(FarmAssignment).where(FarmAssignment.user_id == user.user_id))
    db.execute(
        update(FarmInvitation)
        .where(
            FarmInvitation.status == InvitationStatus.PENDING,
            (FarmInvitation.invited_user_id == user.user_id)
            | (FarmInvitation.invited_by == user.user_id),
        )
        .values(status=InvitationStatus.CANCELLED, responded_at=now)
    )
    db.execute(
        update(FarmInvitation)
        .where(FarmInvitation.invited_user_id == user.user_id)
        .values(invited_mobile_no=user.mobile_no)
    )


def owner_names(db: Session, farm_ids: list[int]) -> dict[int, list[str]]:
    """farm_id -> its owners' names, in joining order."""
    names: dict[int, list[str]] = {farm_id: [] for farm_id in farm_ids}
    if not farm_ids:
        return names
    rows = db.execute(
        select(FarmAssignment.farm_id, User)
        .join(User, User.user_id == FarmAssignment.user_id)
        .where(FarmAssignment.farm_id.in_(farm_ids), FarmAssignment.role_on_farm == FarmRole.OWNER)
        .order_by(FarmAssignment.assigned_at, FarmAssignment.assignment_id)
    )
    for farm_id, owner in rows:
        names[farm_id].append(full_name(owner))
    return names
