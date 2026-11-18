from collections.abc import Callable

from fastapi.testclient import TestClient

from app.core.roles import DEFAULT_ROLE
from app.modules.users.models import User

API = "/api/v1/auth"
PASSWORD = "Correct-Horse-9"


def test_sign_in_returns_a_token_and_the_user(
    client: TestClient, make_user: Callable[..., User]
) -> None:
    user = make_user(role="admin", email="Admin@Example.com")
    response = client.post(f"{API}/login", json={"email": "admin@example.com", "password": PASSWORD})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["user"]["id"] == str(user.id)
    me = client.get(f"{API}/me", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert me.json()["email"] == "admin@example.com"
    assert me.json()["last_login_at"] is not None


def test_wrong_password_and_deactivated_accounts_are_refused(
    client: TestClient, make_user: Callable[..., User]
) -> None:
    make_user(email="a@example.com")
    make_user(email="b@example.com", is_active=False)
    wrong = client.post(f"{API}/login", json={"email": "a@example.com", "password": "nope-nope"})
    assert wrong.status_code == 401
    inactive = client.post(f"{API}/login", json={"email": "b@example.com", "password": PASSWORD})
    assert inactive.status_code == 403


def test_sign_up_gives_the_default_role(client: TestClient) -> None:
    body = {"email": "new@example.com", "full_name": "New Person", "password": "Long-enough-1"}
    created = client.post(f"{API}/register", json=body)
    assert created.status_code == 201, created.text
    assert created.json()["user"]["role"] == DEFAULT_ROLE
    again = client.post(f"{API}/register", json=body)
    assert again.status_code == 409
    short = client.post(f"{API}/register", json={**body, "email": "x@example.com", "password": "a"})
    assert short.status_code == 422


def test_requests_without_a_valid_token_are_refused(client: TestClient) -> None:
    assert client.get(f"{API}/me").status_code == 401
    bad = client.get(f"{API}/me", headers={"Authorization": "Bearer not-a-token"})
    assert bad.status_code == 401


def test_a_person_updates_their_profile_and_password(
    client: TestClient,
    make_user: Callable[..., User],
    auth_headers: Callable[[User], dict[str, str]],
) -> None:
    user = make_user(role=DEFAULT_ROLE)
    headers = auth_headers(user)
    renamed = client.patch(f"{API}/me", json={"full_name": "Renamed"}, headers=headers)
    assert renamed.json()["full_name"] == "Renamed"
    wrong = client.post(
        f"{API}/change-password",
        json={"current_password": "wrong", "new_password": "Another-pass-2"},
        headers=headers,
    )
    assert wrong.status_code == 400
    changed = client.post(
        f"{API}/change-password",
        json={"current_password": PASSWORD, "new_password": "Another-pass-2"},
        headers=headers,
    )
    assert changed.status_code == 204
    login = client.post(f"{API}/login", json={"email": user.email, "password": "Another-pass-2"})
    assert login.status_code == 200
