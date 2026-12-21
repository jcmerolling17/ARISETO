"""Farm members and invitations (Phase 17B)."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.models.enums import FarmRole, InvitationStatus
from app.schemas.auth import MobileNo


class InvitationCreate(BaseModel):
    """POST /farms/{farm_id}/invitations body: the mobile number of an active member's
    account (+639XXXXXXXXX) and the role they are offered."""

    model_config = ConfigDict(extra="forbid")

    mobile_no: MobileNo
    role_on_farm: Literal["worker", "owner"]


class MemberItem(BaseModel):
    """A member of the farm, as its owners see them: name, role and joined date only, never
    the mobile number."""

    user_id: int
    name: str
    role_on_farm: FarmRole
    joined_at: datetime
    is_me: bool


class PendingInvitation(BaseModel):
    """A pending invitation, as the farm's owners see it: the number they typed, never the
    invited member's name."""

    invitation_id: int
    mobile_no: str
    role_on_farm: FarmRole
    created_at: datetime
    expires_at: datetime


class FarmMembers(BaseModel):
    """GET /farms/{farm_id}/members: owners first, then the others, by joined date."""

    members: list[MemberItem]
    invitations: list[PendingInvitation]
    max_members: int


class MyInvitation(BaseModel):
    """A pending invitation, as the invited member sees it."""

    invitation_id: int
    farm_name: str
    barangay_name: str
    municipality: str
    invited_by_name: str
    role_on_farm: FarmRole
    created_at: datetime
    expires_at: datetime


class InvitationAnswer(BaseModel):
    """The invitation after it was accepted, declined or cancelled."""

    invitation_id: int
    farm_id: int
    status: InvitationStatus


class AdminFarmWorker(BaseModel):
    name: str
    role_on_farm: FarmRole


class AdminFarmItem(BaseModel):
    """GET /admin/farms item: no mobile numbers. owners is empty for a farm with no owner."""

    farm_id: int
    farm_name: str
    barangay_name: str
    municipality: str
    owners: list[str]
    workers: list[AdminFarmWorker]
    pending_invitations: int
