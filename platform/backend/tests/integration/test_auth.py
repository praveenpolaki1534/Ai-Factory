"""Auth flows against the real database (13 §2.1, 09 SC-01..SC-04, 05 §9 audit)."""

from __future__ import annotations

from typing import Any

from aifp.main_api import create_app
from tests.integration.conftest import ORIGIN, PASSWORD, Users, make_settings, owner_sql


async def _audit_actions(owner_url: str) -> list[tuple[Any, ...]]:
    return await owner_sql(owner_url, "SELECT action, outcome FROM audit_logs ORDER BY id")


async def test_register_login_logout_me(users: Users, db_urls: tuple[str, str]) -> None:
    alice = await users.register("alice@example.test", "Acme")
    assert alice.org["role"] == "owner"
    assert alice.org["slug"] == "acme"
    assert alice.user["default_organization_id"] == alice.org["id"]
    # Session cookie is HttpOnly; the CSRF cookie is readable by the SPA.
    cookies = {c.name: c for c in alice.client.cookies.jar}
    assert "aifp_session" in cookies
    assert cookies["aifp_csrf"].value == alice.csrf

    me = await alice.get("/api/v1/auth/me")
    assert me.status_code == 200
    assert me.json()["organizations"] == [alice.org]
    assert me.json()["user"]["created_at"].endswith("Z")

    assert (await alice.post("/api/v1/auth/logout")).status_code == 204
    assert (await alice.get("/api/v1/auth/me")).status_code == 401

    login = await alice.client.post(
        "/api/v1/auth/login", json={"email": "ALICE@example.test", "password": PASSWORD}
    )
    assert login.status_code == 200, login.text  # emails are case-insensitive (citext)
    assert login.json()["organizations"][0]["role"] == "owner"

    actions = await _audit_actions(db_urls[1])
    assert ("auth.register", "success") in actions
    assert ("org.create", "success") in actions
    assert ("auth.logout", "success") in actions
    assert ("auth.login", "success") in actions


async def test_bad_credentials_are_generic_and_audited(
    users: Users, db_urls: tuple[str, str]
) -> None:
    await users.register("bob@example.test")
    client = users.client()
    wrong = await client.post(
        "/api/v1/auth/login", json={"email": "bob@example.test", "password": "wrong-password-123"}
    )
    unknown = await client.post(
        "/api/v1/auth/login", json={"email": "nobody@example.test", "password": PASSWORD}
    )
    for response in (wrong, unknown):
        assert response.status_code == 401
        assert response.json()["detail"] == "Invalid email or password"
    failures = [a for a in await _audit_actions(db_urls[1]) if a[0] == "auth.login_failed"]
    assert len(failures) == 2


async def test_lockout_after_five_failures_persists(users: Users, db_urls: tuple[str, str]) -> None:
    await users.register("carol@example.test")
    client = users.client()
    for _ in range(5):
        response = await client.post(
            "/api/v1/auth/login",
            json={"email": "carol@example.test", "password": "wrong-password-123"},
        )
        assert response.status_code == 401
    locked = await client.post(
        "/api/v1/auth/login", json={"email": "carol@example.test", "password": PASSWORD}
    )
    assert locked.status_code == 429
    assert int(locked.headers["retry-after"]) > 0
    rows = await owner_sql(
        db_urls[1], "SELECT locked_until IS NOT NULL FROM users WHERE email = 'carol@example.test'"
    )
    assert rows == [(True,)]


async def test_password_policy_is_enforced(users: Users) -> None:
    client = users.client()
    for password, fragment in [("short-pass", "at least 12"), ("password1234", "breaches")]:
        response = await client.post(
            "/api/v1/auth/register",
            json={"email": "dave@example.test", "password": password, "display_name": "Dave"},
        )
        assert response.status_code == 422
        error = response.json()["errors"][0]
        assert error["loc"] == ["body", "password"]
        assert fragment in error["msg"]


async def test_duplicate_email_conflicts(users: Users) -> None:
    await users.register("erin@example.test")
    client = users.client()
    response = await client.post(
        "/api/v1/auth/register",
        json={"email": "Erin@Example.test", "password": PASSWORD, "display_name": "Erin 2"},
    )
    assert response.status_code == 409


async def test_csrf_and_origin_are_required_for_writes(users: Users) -> None:
    frank = await users.register("frank@example.test")
    no_token = await frank.client.post("/api/v1/orgs", json={"name": "Second"})
    assert no_token.status_code == 403
    assert no_token.json()["code"] == "csrf_failed"

    wrong_token = await frank.client.post(
        "/api/v1/orgs", json={"name": "Second"}, headers={"X-CSRF-Token": "0" * 64}
    )
    assert wrong_token.status_code == 403

    foreign_origin = await frank.post(
        "/api/v1/orgs", json={"name": "Second"}, headers={"Origin": "https://evil.example"}
    )
    assert foreign_origin.status_code == 403

    ok = await frank.post("/api/v1/orgs", json={"name": "Second"})
    assert ok.status_code == 201
    assert (await frank.get("/api/v1/auth/csrf")).json()["csrf_token"] == frank.csrf


async def test_login_rejects_foreign_origin(users: Users) -> None:
    await users.register("gina@example.test")
    client = users.client()
    response = await client.post(
        "/api/v1/auth/login",
        json={"email": "gina@example.test", "password": PASSWORD},
        headers={"Origin": "https://evil.example"},
    )
    assert response.status_code == 403


async def test_password_change_rotates_sessions(users: Users) -> None:
    hank = await users.register("hank@example.test")
    other_device = users.client()
    login = await other_device.post(
        "/api/v1/auth/login", json={"email": "hank@example.test", "password": PASSWORD}
    )
    assert login.status_code == 200
    sessions = (await hank.get("/api/v1/auth/sessions")).json()["items"]
    assert len(sessions) == 2
    assert sum(1 for s in sessions if s["current"]) == 1

    changed = await hank.post(
        "/api/v1/auth/password/change",
        json={"current_password": PASSWORD, "new_password": "amber-lantern-orbit-42"},
    )
    assert changed.status_code == 200
    hank.csrf = changed.json()["csrf_token"]
    assert (await hank.get("/api/v1/auth/me")).status_code == 200  # fresh session issued
    assert (await other_device.get("/api/v1/auth/me")).status_code == 401  # others revoked


async def test_signup_disabled_and_rate_limited(db_urls: tuple[str, str]) -> None:
    import httpx

    app = create_app(make_settings(db_urls[0], allow_signup=False, rate_limit_login_per_min=2))
    transport = httpx.ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(
            transport=transport, base_url=ORIGIN, headers={"Origin": ORIGIN}
        ) as client:
            body = {"email": "ivy@example.test", "password": PASSWORD, "display_name": "Ivy"}
            first = await client.post("/api/v1/auth/register", json=body)
            assert first.status_code == 403
            await client.post("/api/v1/auth/register", json=body)
            limited = await client.post("/api/v1/auth/register", json=body)
            assert limited.status_code == 429
            assert "retry-after" in limited.headers
    finally:
        await app.state.engine.dispose()


async def test_profile_org_settings_and_session_revocation(users: Users) -> None:
    jane = await users.register("jane@example.test", "Jane Co")

    profile = await jane.patch(
        "/api/v1/auth/me", json={"display_name": "Jane D.", "settings": {"theme": "dark"}}
    )
    assert profile.status_code == 200
    assert profile.json()["display_name"] == "Jane D."
    assert profile.json()["settings"] == {"theme": "dark"}

    org_url = f"/api/v1/orgs/{jane.org_id}"
    org = await jane.get(org_url)
    assert org.json()["my_role"] == "owner"
    etag = org.headers["etag"]
    patched = await jane.patch(
        org_url,
        json={"name": "Jane Company", "settings": {"require_plan_approval": True}},
        headers={"If-Match": etag},
    )
    assert patched.status_code == 200
    assert patched.json()["name"] == "Jane Company"
    assert patched.json()["settings"] == {"require_plan_approval": True}
    stale = await jane.patch(org_url, json={"name": "Again"}, headers={"If-Match": etag})
    assert stale.status_code == 412
    unknown = await jane.patch(org_url, json={"settings": {"sandbox_overrides": {}}})
    assert unknown.status_code == 422  # only documented settings keys are editable

    second = users.client()
    await second.post(
        "/api/v1/auth/login", json={"email": "jane@example.test", "password": PASSWORD}
    )
    sessions = (await jane.get("/api/v1/auth/sessions")).json()["items"]
    other = next(s for s in sessions if not s["current"])
    assert (await jane.delete(f"/api/v1/auth/sessions/{other['id']}")).status_code == 204
    assert (await second.get("/api/v1/auth/me")).status_code == 401
    assert (await jane.delete(f"/api/v1/auth/sessions/{other['id']}")).status_code == 404
    assert (await jane.get("/api/v1/auth/me")).status_code == 200
