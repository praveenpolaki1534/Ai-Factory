from collections.abc import Callable

from fastapi.testclient import TestClient

from app.core.roles import DEFAULT_ROLE
from app.modules.users.models import User

API = "/api/v1/users"


def test_administrators_manage_users(
    client: TestClient,
    make_user: Callable[..., User],
    auth_headers: Callable[[User], dict[str, str]],
) -> None:
    admin = make_user(role="admin")
    headers = auth_headers(admin)
    body = {
        "email": "Member@Example.com",
        "full_name": "A Member",
        "password": "Long-enough-1",
        "role": DEFAULT_ROLE,
    }
    created = client.post(API, json=body, headers=headers)
    assert created.status_code == 201, created.text
    member = created.json()
    assert member["email"] == "member@example.com"
    assert client.post(API, json=body, headers=headers).status_code == 409

    page = client.get(API, params={"search": "member"}, headers=headers).json()
    assert page["total"] == 1
    assert [u["id"] for u in page["items"]] == [member["id"]]

    deactivated = client.patch(f"{API}/{member['id']}", json={"is_active": False}, headers=headers)
    assert deactivated.json()["is_active"] is False
    assert client.delete(f"{API}/{member['id']}", headers=headers).status_code == 204
    assert client.get(f"{API}/{member['id']}", headers=headers).json()["is_active"] is False


def test_only_administrators_manage_users(
    client: TestClient,
    make_user: Callable[..., User],
    auth_headers: Callable[[User], dict[str, str]],
) -> None:
    member = make_user(role=DEFAULT_ROLE)
    assert client.get(API, headers=auth_headers(member)).status_code == 403


def test_administrators_keep_their_own_rights(
    client: TestClient,
    make_user: Callable[..., User],
    auth_headers: Callable[[User], dict[str, str]],
) -> None:
    admin = make_user(role="admin")
    headers = auth_headers(admin)
    demote = client.patch(f"{API}/{admin.id}", json={"role": DEFAULT_ROLE}, headers=headers)
    assert demote.status_code == 400
    assert client.delete(f"{API}/{admin.id}", headers=headers).status_code == 400
    unknown = client.patch(f"{API}/{admin.id}", json={"role": "wizard"}, headers=headers)
    assert unknown.status_code == 422
