from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from app.api.deps import require_active_user
from app.db.session import get_db
from app.models import User
from app.schemas.member import (
    FarmMembers,
    InvitationAnswer,
    InvitationCreate,
    MyInvitation,
    PendingInvitation,
)
from app.services import member_service

router = APIRouter(tags=["farm members"])


@router.get("/farms/{farm_id}/members", response_model=FarmMembers)
def list_members(
    farm_id: int,
    user: User = Depends(require_active_user),
    db: Session = Depends(get_db),
) -> FarmMembers:
    """The farm's members (name, role, joined date; no mobile numbers) and its pending
    invitations (the number the owner typed). Farm owners only.

    Errors: 403 not_farm_member (also for a farm that does not exist), not_farm_owner.
    """
    return member_service.list_members(db, user, farm_id)


@router.post(
    "/farms/{farm_id}/invitations",
    status_code=status.HTTP_201_CREATED,
    response_model=PendingInvitation,
)
def invite(
    farm_id: int,
    data: InvitationCreate,
    user: User = Depends(require_active_user),
    db: Session = Depends(get_db),
) -> PendingInvitation:
    """Invite an active member, by the mobile number of their account, as a worker or
    co-owner ('owner'). They get a notification and must accept; it expires after 14 days.
    Farm owners only.

    Errors: 403 not_farm_member, not_farm_owner; 422 own_number, cannot_invite (the same
    answer for every number that can't be invited); 429 too_many_invitations;
    409 already_member, already_invited, farm_full.
    """
    return member_service.invite(db, user, farm_id, data)


@router.delete("/farms/{farm_id}/members/me", status_code=status.HTTP_204_NO_CONTENT)
def leave(
    farm_id: int,
    user: User = Depends(require_active_user),
    db: Session = Depends(get_db),
) -> Response:
    """Leave the farm. Expenses the member recorded stay on the farm.

    Errors: 403 not_farm_member; 409 last_owner.
    """
    member_service.leave(db, user, farm_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/farms/{farm_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_member(
    farm_id: int,
    user_id: int,
    user: User = Depends(require_active_user),
    db: Session = Depends(get_db),
) -> Response:
    """Remove a member from the farm; they are notified. Farm owners only.

    Errors: 403 not_farm_member, not_farm_owner; 404 member_not_found; 409 last_owner.
    """
    member_service.remove_member(db, user, farm_id, user_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/farm-invitations/{invitation_id}", response_model=InvitationAnswer)
def cancel_invitation(
    invitation_id: int,
    user: User = Depends(require_active_user),
    db: Session = Depends(get_db),
) -> InvitationAnswer:
    """Cancel a pending invitation. Owners of its farm only.

    Errors: 404 invitation_not_found (also for non-members); 403 not_farm_owner;
    409 invitation_not_pending.
    """
    return member_service.cancel_invitation(db, user, invitation_id)


@router.get("/users/me/invitations", response_model=list[MyInvitation])
def my_invitations(
    user: User = Depends(require_active_user),
    db: Session = Depends(get_db),
) -> list[MyInvitation]:
    """The caller's pending invitations, newest first."""
    return member_service.my_invitations(db, user)


@router.post("/farm-invitations/{invitation_id}/accept", response_model=InvitationAnswer)
def accept(
    invitation_id: int,
    user: User = Depends(require_active_user),
    db: Session = Depends(get_db),
) -> InvitationAnswer:
    """Accept an invitation: the caller joins the farm with its role.

    Errors: 404 invitation_not_found (also someone else's); 409 invitation_expired,
    invitation_not_pending, farm_full.
    """
    return member_service.accept(db, user, invitation_id)


@router.post("/farm-invitations/{invitation_id}/decline", response_model=InvitationAnswer)
def decline(
    invitation_id: int,
    user: User = Depends(require_active_user),
    db: Session = Depends(get_db),
) -> InvitationAnswer:
    """Decline an invitation.

    Errors: 404 invitation_not_found (also someone else's); 409 invitation_expired,
    invitation_not_pending.
    """
    return member_service.decline(db, user, invitation_id)
