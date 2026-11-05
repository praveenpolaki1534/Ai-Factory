"""Personal API tokens (13 §1.2-1.4, §2.3; 09 SC-03; FR-IAM-07).

Covers: shown once and stored hashed, bearer auth without CSRF, scope caps (read is read-only,
write caps at member/editor, admin has no cap), one-organization binding (404 elsewhere),
session-only endpoints, revocation, expiry, role changes and member removal, audit attribution
and the SSE access re-check.
"""

from __future__ import annotations

import hashlib
from datetime import timedelta
from typing import Any
from uuid import UUID

import httpx

from aifp.api.v1.events import StreamCredential, _still_allowed
from aifp.iam.service import SessionPolicy
from tests.integration.conftest import ORIGIN, ApiUser, Users, add_org_member, owner_sql

TOKENS = "/api/v1/auth/tokens"


def bearer(users: Users, token: str, *, origin: bool = False) -> httpx.AsyncClient:
    """A non-browser client: no cookies, no CSRF token, no Origin unless asked."""
    transport = httpx.ASGITransport(app=users.app, raise_app_exceptions=False)
    headers = {"Authorization": f"Bearer {token}"}
    if origin:
        headers["Origin"] = ORIGIN
    client = httpx.AsyncClient(transport=transport, base_url=ORIGIN, headers=headers)
    users.clients.append(client)
    return client


async def issue(
    user: ApiUser, org_id: UUID | str, scopes: list[str], *, name: str = "CI", days: int = 30
) -> dict[str, Any]:
    response = await user.post(
        TOKENS,
        json={
            "name": name,
            "organization_id": str(org_id),
            "scopes": scopes,
            "expires_in_days": days,
        },
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


async def create_project(client: ApiUser | httpx.AsyncClient, name: str, **extra: Any) -> Any:
    response = await client.post("/api/v1/projects", json={"name": name, "mode": "build", **extra})
    assert response.status_code == 201, response.text
    return response.json()


async def test_token_is_shown_once_stored_hashed_and_works_without_csrf(
    users: Users, db_urls: tuple[str, str]
) -> None:
    alice = await users.register("alice@pat.test", "Alpha")
    created = await alice.post(
        TOKENS,
        json={"name": "CI deploy", "organization_id": str(alice.org_id), "scopes": ["write"]},
    )
    assert created.status_code == 201, created.text
    assert created.headers["cache-control"] == "no-store"
    body = created.json()
    token = body["token"]
    assert token.startswith("aifp_pat_")
    assert len(token) == len("aifp_pat_") + 43
    assert body["token_prefix"] == token[:15]
    assert body["scopes"] == ["write"]
    assert body["organization"]["id"] == str(alice.org_id)
    assert body["expired"] is False
    assert body["last_used_at"] is None

    # Only the SHA-256 is stored; the listing never repeats the token.
    rows = await owner_sql(
        db_urls[1],
        "SELECT token_hash, expires_at - created_at FROM api_tokens WHERE id = :id",
        {"id": body["id"]},
    )
    assert bytes(rows[0][0]) == hashlib.sha256(token.encode()).digest()
    assert rows[0][1] == timedelta(days=30)  # default lifetime
    listed = (await alice.get(TOKENS)).json()["items"]
    assert [item["id"] for item in listed] == [body["id"]]
    assert "token" not in listed[0]

    # Bearer requests need no CSRF token and no Origin header.
    ci = bearer(users, token)
    assert (
        await ci.get("/api/v1/projects", params={"org_id": str(alice.org_id)})
    ).status_code == 200
    project = await create_project(ci, "From CI")
    assert project["my_role"] == "editor"  # owner, capped by the write scope

    used = (await alice.get(TOKENS)).json()["items"][0]
    assert used["last_used_at"] is not None
    assert used["last_used_ip"] == "127.0.0.1"

    # Actions taken with the token are attributed to it (FR-IAM-07).
    audit = await owner_sql(
        db_urls[1],
        "SELECT actor_type, actor_id, details->>'user_id' FROM audit_logs "
        "WHERE action = 'project.create'",
    )
    assert [tuple(row) for row in audit] == [("api_token", body["id"], str(alice.id))]

    # Revocation takes effect immediately; a second revoke is 404.
    assert (await alice.delete(f"{TOKENS}/{body['id']}")).status_code == 204
    gone = await ci.get("/api/v1/projects", params={"org_id": str(alice.org_id)})
    assert gone.status_code == 401
    assert gone.headers["www-authenticate"].startswith("Bearer")
    assert (await alice.delete(f"{TOKENS}/{body['id']}")).status_code == 404
    assert (await alice.get(TOKENS)).json()["items"] == []
    actions = await owner_sql(
        db_urls[1],
        "SELECT action FROM audit_logs WHERE target_type = 'api_token' ORDER BY id",
    )
    assert [row[0] for row in actions] == ["api_token.create", "api_token.revoke"]


async def test_read_scope_can_only_read(users: Users) -> None:
    alice = await users.register("alice@read.test", "Alpha")
    private = await create_project(alice, "Private shop")
    token = (await issue(alice, alice.org_id, ["read"]))["token"]
    ro = bearer(users, token)

    assert (await ro.get(f"/api/v1/orgs/{alice.org_id}/members")).status_code == 200
    seen = (await ro.get(f"/api/v1/projects/{private['id']}")).json()
    assert seen["my_role"] == "viewer"
    orgs = (await ro.get("/api/v1/orgs")).json()["items"]
    assert [(o["id"], o["role"]) for o in orgs] == [(str(alice.org_id), "viewer")]

    denied = [
        await ro.post("/api/v1/projects", json={"name": "Nope", "mode": "build"}),
        await ro.patch(f"/api/v1/projects/{private['id']}", json={"name": "Renamed"}),
        await ro.delete(f"/api/v1/projects/{private['id']}"),
        await ro.patch(f"/api/v1/orgs/{alice.org_id}", json={"name": "Renamed"}),
    ]
    assert [r.status_code for r in denied] == [403, 403, 403, 403]
    assert "read scope" in denied[0].json()["detail"]


async def test_write_scope_caps_and_admin_scope_does_not(users: Users) -> None:
    alice = await users.register("alice@caps.test", "Alpha")
    project = await create_project(alice, "Shop")
    pid, org = project["id"], alice.org_id
    write = bearer(users, (await issue(alice, org, ["read", "write"]))["token"])
    admin = bearer(users, (await issue(alice, org, ["admin"], name="ops"))["token"])

    # write: org role capped at member, project role at editor.
    assert (await write.get(f"/api/v1/projects/{pid}")).json()["my_role"] == "editor"
    assert (await write.get(f"/api/v1/orgs/{org}/invitations")).status_code == 403
    assert (await write.patch(f"/api/v1/projects/{pid}", json={"name": "X"})).status_code == 403
    assert (await write.get(f"/api/v1/orgs/{org}/models/providers")).status_code == 200
    member_patch = await write.patch(
        f"/api/v1/orgs/{org}/members/{alice.id}", json={"role": "viewer"}
    )
    assert member_patch.status_code == 403
    assert (await write.patch(f"/api/v1/orgs/{org}", json={"name": "X"})).status_code == 403
    assert [o["role"] for o in (await write.get("/api/v1/orgs")).json()["items"]] == ["member"]

    # admin: the user's own roles, uncapped.
    assert (await admin.get(f"/api/v1/projects/{pid}")).json()["my_role"] == "maintainer"
    assert (await admin.get(f"/api/v1/orgs/{org}/invitations")).status_code == 200
    renamed = await admin.patch(f"/api/v1/projects/{pid}", json={"name": "Shop v2"})
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "Shop v2"


async def test_token_is_bound_to_one_organization(users: Users) -> None:
    alice = await users.register("alice@bound.test", "Alpha")
    org_a = alice.org_id
    second = await alice.post("/api/v1/orgs", json={"name": "Beta"})
    assert second.status_code == 201, second.text
    org_b = second.json()["id"]
    project_b = await create_project(alice, "Beta shop", organization_id=org_b)
    token_a = await issue(alice, org_a, ["admin"], name="a")
    token_b = await issue(alice, org_b, ["admin"], name="b")
    pat = bearer(users, token_a["token"])

    hidden = [
        await pat.get(f"/api/v1/orgs/{org_b}"),
        await pat.get(f"/api/v1/orgs/{org_b}/members"),
        await pat.get("/api/v1/projects", params={"org_id": org_b}),
        await pat.get(f"/api/v1/projects/{project_b['id']}"),
        await pat.post(
            "/api/v1/projects", json={"name": "Sneaky", "mode": "build", "organization_id": org_b}
        ),
        await pat.delete(f"{TOKENS}/{token_b['id']}"),
    ]
    assert [r.status_code for r in hidden] == [404] * len(hidden)
    assert [o["id"] for o in (await pat.get("/api/v1/orgs")).json()["items"]] == [str(org_a)]
    assert [t["id"] for t in (await pat.get(TOKENS)).json()["items"]] == [token_a["id"]]
    # The session sees both organizations' tokens.
    assert len((await alice.get(TOKENS)).json()["items"]) == 2

    # A token can revoke itself (CI clean-up).
    assert (await pat.delete(f"{TOKENS}/{token_a['id']}")).status_code == 204
    assert (await pat.get(TOKENS)).status_code == 401


async def test_session_endpoints_reject_tokens_and_bad_headers(users: Users) -> None:
    alice = await users.register("alice@session.test", "Alpha")
    token = (await issue(alice, alice.org_id, ["admin"]))["token"]
    pat = bearer(users, token, origin=True)

    session_only = [
        await pat.get("/api/v1/auth/me"),
        await pat.get("/api/v1/auth/sessions"),
        await pat.get("/api/v1/auth/csrf"),
        await pat.post("/api/v1/auth/logout"),
        await pat.post(
            TOKENS, json={"name": "child", "organization_id": str(alice.org_id), "scopes": ["read"]}
        ),
        await pat.post("/api/v1/orgs", json={"name": "Gamma"}),
        await pat.post("/api/v1/invitations/accept", json={"token": "x" * 43}),
    ]
    assert [r.status_code for r in session_only] == [403] * len(session_only)

    client = users.client()
    for header in ("Basic YWxpY2U6cHc=", "Bearer", "Bearer aifp_pat_short", f"Bearer {token}x"):
        response = await client.get("/api/v1/orgs", headers={"Authorization": header})
        assert response.status_code == 401, header
    unknown = "aifp_pat_" + "A" * 43
    response = await client.get("/api/v1/orgs", headers={"Authorization": f"Bearer {unknown}"})
    assert response.status_code == 401

    # A bad bearer token never falls back to the browser session in the same request.
    with_cookie = await alice.get("/api/v1/orgs", headers={"Authorization": f"Bearer {unknown}"})
    assert with_cookie.status_code == 401
    assert (await alice.get("/api/v1/orgs")).status_code == 200


async def test_validation_and_expiry(users: Users, db_urls: tuple[str, str]) -> None:
    alice = await users.register("alice@valid.test", "Alpha")
    mallory = await users.register("mallory@valid.test", "Mallet")
    org = str(alice.org_id)
    bad = [
        {"name": "x", "organization_id": org, "scopes": ["read"], "expires_in_days": 91},
        {"name": "x", "organization_id": org, "scopes": ["read"], "expires_in_days": 0},
        {"name": "x", "organization_id": org, "scopes": []},
        {"name": "x", "organization_id": org, "scopes": ["root"]},
        {"name": "", "organization_id": org, "scopes": ["read"]},
        {"name": "x", "organization_id": org, "scopes": ["read"], "token": "chosen"},
    ]
    for payload in bad:
        response = await alice.post(TOKENS, json=payload)
        assert response.status_code == 422, (payload, response.text)
    foreign = await mallory.post(
        TOKENS, json={"name": "x", "organization_id": org, "scopes": ["read"]}
    )
    assert foreign.status_code == 404

    longest = await issue(alice, org, ["read", "read"], days=90)
    assert longest["scopes"] == ["read"]
    token = await issue(alice, org, ["read"])
    await owner_sql(
        db_urls[1],
        "UPDATE api_tokens SET created_at = now() - interval '10 days', "
        "expires_at = now() - interval '1 second' WHERE id = :id",
        {"id": token["id"]},
    )
    expired = bearer(users, token["token"])
    assert (await expired.get("/api/v1/orgs")).status_code == 401
    listed = {t["id"]: t["expired"] for t in (await alice.get(TOKENS)).json()["items"]}
    assert listed == {longest["id"]: False, token["id"]: True}


async def test_role_changes_apply_and_removal_revokes(
    users: Users, db_urls: tuple[str, str]
) -> None:
    alice = await users.register("alice@member.test", "Alpha")
    bob = await users.register("bob@member.test")
    await add_org_member(db_urls[1], alice.org_id, bob.id, "member")
    pat = bearer(users, (await issue(bob, alice.org_id, ["admin"]))["token"])
    await create_project(pat, "Bob's")

    demoted = await alice.patch(
        f"/api/v1/orgs/{alice.org_id}/members/{bob.id}", json={"role": "viewer"}
    )
    assert demoted.status_code == 200, demoted.text
    blocked = await pat.post("/api/v1/projects", json={"name": "Again", "mode": "build"})
    assert blocked.status_code == 403

    assert (await alice.delete(f"/api/v1/orgs/{alice.org_id}/members/{bob.id}")).status_code == 204
    assert (await pat.get("/api/v1/orgs")).status_code == 401
    revoked = await owner_sql(
        db_urls[1],
        "SELECT revoked_at IS NOT NULL FROM api_tokens WHERE user_id = :u",
        {"u": bob.id},
    )
    assert [row[0] for row in revoked] == [True]


async def test_event_stream_recheck_uses_the_token(users: Users) -> None:
    alice = await users.register("alice@sse.test", "Alpha")
    project = await create_project(alice, "Live")
    token = await issue(alice, alice.org_id, ["read"])
    policy = SessionPolicy(idle_timeout=timedelta(hours=8), absolute_timeout=timedelta(days=7))
    credential = StreamCredential("token", token["token"], "127.0.0.1")
    sessions = users.app.state.sessionmaker
    project_id = UUID(project["id"])

    assert await _still_allowed(sessions, credential, policy, project_id) is True
    assert (await alice.delete(f"{TOKENS}/{token['id']}")).status_code == 204
    assert await _still_allowed(sessions, credential, policy, project_id) is False
