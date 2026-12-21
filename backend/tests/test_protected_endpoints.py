"""Every protected endpoint goes through the shared account check (Section 6): 401
not_authenticated without a valid token, and the account status is checked before any role
or farm check, so an inactive account's token gets 403 account_deactivated or account_pending."""

import re
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.models import User
from app.models.enums import AccountStatus
from tests.conftest import MEMBER_PASSWORD, auth_header, create_active_member, login_token

PUBLIC = {
    ("GET", "/api/v1/health"),
    ("POST", "/api/v1/auth/register"),
    ("POST", "/api/v1/auth/login"),
    ("GET", "/api/v1/barangays"),
}

PROTECTED = {
    ("GET", "/api/v1/crops"),
    ("GET", "/api/v1/farms"),
    ("POST", "/api/v1/farms"),
    ("POST", "/api/v1/farms/{farm_id}/fields"),
    ("GET", "/api/v1/farms/{farm_id}/weather"),
    ("GET", "/api/v1/farms/{farm_id}/fields"),
    ("GET", "/api/v1/admin/users"),
    ("GET", "/api/v1/admin/users/counts"),
    ("POST", "/api/v1/admin/users/{user_id}/process-deletion"),
    ("GET", "/api/v1/admin/reports/cooperative"),
    ("GET", "/api/v1/farms/{farm_id}/report"),
    ("GET", "/api/v1/expense-categories"),
    ("GET", "/api/v1/farms/{farm_id}/expenses"),
    ("POST", "/api/v1/farms/{farm_id}/expenses"),
    ("DELETE", "/api/v1/expenses/{expense_id}"),
    ("GET", "/api/v1/farms/{farm_id}/summary"),
    ("POST", "/api/v1/cycles/{cycle_id}/harvests"),
    ("GET", "/api/v1/farms/{farm_id}/harvests"),
    ("GET", "/api/v1/farms/{farm_id}/past-harvests"),
    ("POST", "/api/v1/farms/{farm_id}/past-harvests"),
    ("PATCH", "/api/v1/past-harvests/{past_harvest_id}"),
    ("DELETE", "/api/v1/past-harvests/{past_harvest_id}"),
    ("GET", "/api/v1/admin/past-harvests/counts"),
    ("GET", "/api/v1/farms/{farm_id}/members"),
    ("POST", "/api/v1/farms/{farm_id}/invitations"),
    ("DELETE", "/api/v1/farms/{farm_id}/members/me"),
    ("DELETE", "/api/v1/farms/{farm_id}/members/{user_id}"),
    ("DELETE", "/api/v1/farm-invitations/{invitation_id}"),
    ("GET", "/api/v1/users/me/invitations"),
    ("POST", "/api/v1/farm-invitations/{invitation_id}/accept"),
    ("POST", "/api/v1/farm-invitations/{invitation_id}/decline"),
    ("GET", "/api/v1/admin/farms"),
    ("PATCH", "/api/v1/admin/users/{user_id}/status"),
    ("GET", "/api/v1/users/me"),
    ("PATCH", "/api/v1/users/me"),
    ("POST", "/api/v1/users/me/password"),
    ("POST", "/api/v1/users/me/deletion-request"),
    ("GET", "/api/v1/notifications"),
    ("PATCH", "/api/v1/notifications/{notification_id}/read"),
    ("POST", "/api/v1/notifications/read-all"),
    ("GET", "/api/v1/admin/alert-rules"),
    ("PATCH", "/api/v1/admin/alert-rules/{rule_id}"),
    ("GET", "/api/v1/cycles/{cycle_id}/activities"),
    ("GET", "/api/v1/farms/{farm_id}/activities"),
    ("POST", "/api/v1/cycles/{cycle_id}/activities"),
    ("PATCH", "/api/v1/activities/{activity_id}"),
    ("DELETE", "/api/v1/activities/{activity_id}"),
    ("POST", "/api/v1/diagnoses"),
    ("GET", "/api/v1/diagnoses"),
    ("GET", "/api/v1/diagnoses/{diagnosis_id}"),
    ("GET", "/api/v1/diagnoses/{diagnosis_id}/image"),
    ("GET", "/api/v1/diseases"),
    ("POST", "/api/v1/chat/messages"),
    ("GET", "/api/v1/chat/sessions"),
    ("GET", "/api/v1/chat/sessions/{session_id}/messages"),
}


def _api_routes() -> set[tuple[str, str]]:
    """Every API endpoint, read from the OpenAPI schema (FastAPI keeps included routers
    nested, so app.routes does not list them)."""
    return {
        (method.upper(), path)
        for path, operations in app.openapi()["paths"].items()
        if path.startswith("/api/v1/")
        for method in operations
    }


def _url(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "1", path)


def test_every_api_route_is_listed_as_public_or_protected() -> None:
    assert _api_routes() == PUBLIC | PROTECTED


def test_openapi_declares_the_bearer_scheme_on_every_protected_endpoint() -> None:
    """/docs "Authorize" sends Authorization: Bearer <token> only where the schema asks for it."""
    schema = app.openapi()

    assert schema["components"]["securitySchemes"] == {
        "HTTPBearer": {"type": "http", "scheme": "bearer"}
    }
    for method, path in PROTECTED:
        assert schema["paths"][path][method.lower()]["security"] == [{"HTTPBearer": []}], path
    for method, path in PUBLIC:
        assert "security" not in schema["paths"][path][method.lower()], path


def _set_status(db, user_id: int, status: AccountStatus) -> None:
    db.get(User, user_id).account_status = status
    db.commit()


@pytest.fixture
def member_id_and_token(client: TestClient, db) -> tuple[int, str]:
    """An active member and its token; tests change the status after login."""
    user_id = create_active_member(db).user_id
    return user_id, login_token(client, "+639171234567", MEMBER_PASSWORD)


@pytest.fixture
def admin_id(db, admin_token: str) -> int:
    return db.query(User).filter(User.mobile_no == "+639990000001").one().user_id


@pytest.mark.parametrize(("method", "path"), sorted(PROTECTED))
def test_missing_token_is_401(client: TestClient, method: str, path: str) -> None:
    response = client.request(method, _url(path), json={})

    assert response.status_code == 401
    assert response.json() == {"detail": {"code": "not_authenticated"}}


@pytest.mark.parametrize(("method", "path"), sorted(PROTECTED))
@pytest.mark.parametrize(
    ("status", "code"),
    [
        (AccountStatus.DEACTIVATED, "account_deactivated"),
        (AccountStatus.PENDING, "account_pending"),
    ],
)
def test_inactive_member_token_is_refused(
    client: TestClient,
    db,
    member_id_and_token: tuple[int, str],
    method: str,
    path: str,
    status: AccountStatus,
    code: str,
) -> None:
    user_id, token = member_id_and_token
    _set_status(db, user_id, status)

    response = client.request(method, _url(path), json={}, headers=auth_header(token))

    assert response.status_code == 403
    assert response.json() == {"detail": {"code": code}}


@pytest.mark.parametrize(("method", "path"), sorted(PROTECTED))
def test_token_issued_before_a_password_change_is_401(
    client: TestClient, db, member_id_and_token: tuple[int, str], method: str, path: str
) -> None:
    user_id, token = member_id_and_token
    user = db.get(User, user_id)
    user.password_changed_at = datetime.now(UTC) + timedelta(seconds=1)
    db.commit()

    response = client.request(method, _url(path), json={}, headers=auth_header(token))

    assert response.status_code == 401
    assert response.json() == {"detail": {"code": "not_authenticated"}}


@pytest.mark.parametrize(("method", "path"), sorted(PROTECTED))
def test_deactivated_coop_admin_token_is_refused(
    client: TestClient, db, admin_token: str, admin_id: int, method: str, path: str
) -> None:
    _set_status(db, admin_id, AccountStatus.DEACTIVATED)

    response = client.request(method, _url(path), json={}, headers=auth_header(admin_token))

    assert response.status_code == 403
    assert response.json() == {"detail": {"code": "account_deactivated"}}
