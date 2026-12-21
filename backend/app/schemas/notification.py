from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.models.enums import AlertSeverity, FarmRole, InvitationStatus, NotificationType


class NotificationInvitation(BaseModel):
    """The invitation a farm-member notification is about (Phase 17B), so the app can show it
    in the member's language. status is the invitation's status now (pending, accepted,
    declined, cancelled or expired). member_label is only for the owner who sent it: the
    member's name once they accepted, or the number the owner typed when they declined."""

    invitation_id: int
    status: InvitationStatus
    role_on_farm: FarmRole
    farm_name: str
    barangay_name: str
    municipality: str
    invited_by_name: str
    expires_at: datetime
    member_label: str | None = None


class NotificationItem(BaseModel):
    """farm_name names the notification's farm; invitation is set for farm_invitation,
    invitation_accepted and invitation_declined."""

    model_config = ConfigDict(from_attributes=True)

    notification_id: int
    type: NotificationType
    title: str
    body: str
    severity: AlertSeverity | None
    farm_id: int | None
    created_at: datetime
    read_at: datetime | None
    farm_name: str | None = None
    invitation: NotificationInvitation | None = None


class NotificationList(BaseModel):
    """unread_count counts all of the caller's unread notifications, whatever the filters."""

    unread_count: int
    items: list[NotificationItem]


class NotificationRead(BaseModel):
    notification_id: int
    read_at: datetime


class ReadAllResult(BaseModel):
    updated: int
