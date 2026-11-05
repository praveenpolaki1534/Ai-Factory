"""Password reset, email verification and invitations (13 §2.1-2.2; FR-IAM-02/05; 09 SC-01)."""

from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx
import pytest

from aifp.core.mailer import Email
from aifp.main_api import create_app
from tests.integration.conftest import (
    ORIGIN,
    PASSWORD,
    ApiUser,
    Users,
    add_org_member,
    make_settings,
    owner_sql,
)

NEW_PASSWORD = "copper-lantern-orbit-58"
_TOKEN = re.compile(r"#token=([A-Za-z0-9_-]+)")


class RecordingMailer:
    def __init__(self) -> None:
        self.sent: list[Email] = []

    async def send(self, email: Email) -> None:
        self.sent.append(email)

    def to(self, address: str) -> list[Email]:
        return [m for m in self.sent if m.to == address]

    def token(self, address: str, path: str) -> str:
        for message in reversed(self.to(address)):
            if path in message.text:
                found = _TOKEN.search(message.text)
                assert found is not None
                return found.group(1)
        msg = f"no {path} mail to {address}"
        raise AssertionError(msg)


AppFactory = Callable[..., tuple[Users, RecordingMailer]]


@pytest.fixture
async def make(db_urls: tuple[str, str]) -> AsyncIterator[AppFactory]:
    apps: list[tuple[Users, Any]] = []

    def factory(**overrides: Any) -> tuple[Users, RecordingMailer]:
        app = create_app(make_settings(db_urls[0], **overrides))
        mailer = RecordingMailer()
        app.state.mailer = mailer
        users = Users(app)
        apps.append((users, app))
        return users, mailer

    yield factory
    for users, app in apps:
        await users.close()
        await app.state.engine.dispose()


async def login(users: Users, email: str, password: str) -> httpx.Response:
    client = users.client()
    return await client.post("/api/v1/auth/login", json={"email": email, "password": password})


async def test_password_reset(make: AppFactory, db_urls: tuple[str, str]) -> None:
    users, mailer = make()
    alice = await users.register("alice@reset.test", "Reset Co")
    anon = users.client()

    assert (
        await anon.post("/api/v1/auth/password/forgot", json={"email": "nobody@reset.test"})
    ).status_code == 204
    assert mailer.to("nobody@reset.test") == []
    forgot = await anon.post("/api/v1/auth/password/forgot", json={"email": "ALICE@reset.test"})
    assert forgot.status_code == 204
    token = mailer.token("alice@reset.test", "/reset-password")
    assert "30 minutes" in mailer.to("alice@reset.test")[-1].text

    weak = await anon.post(
        "/api/v1/auth/password/reset", json={"token": token, "new_password": "short"}
    )
    assert weak.status_code == 422
    assert weak.json()["errors"][0]["loc"] == ["body", "new_password"]

    done = await anon.post(
        "/api/v1/auth/password/reset", json={"token": token, "new_password": NEW_PASSWORD}
    )
    assert done.status_code == 204, done.text
    # Every session of the account is gone; the new password works, the old one does not.
    assert (await alice.get("/api/v1/auth/me")).status_code == 401
    assert (await login(users, "alice@reset.test", PASSWORD)).status_code == 401
    assert (await login(users, "alice@reset.test", NEW_PASSWORD)).status_code == 200

    reused = await anon.post(
        "/api/v1/auth/password/reset", json={"token": token, "new_password": NEW_PASSWORD}
    )
    assert reused.status_code == 422
    assert reused.json()["errors"][0]["loc"] == ["body", "token"]

    await anon.post("/api/v1/auth/password/forgot", json={"email": "alice@reset.test"})
    expired = mailer.token("alice@reset.test", "/reset-password")
    await owner_sql(
        db_urls[1],
        "UPDATE user_tokens SET expires_at = now() - interval '1 second' "
        "WHERE purpose = 'password_reset' AND used_at IS NULL",
    )
    late = await anon.post(
        "/api/v1/auth/password/reset", json={"token": expired, "new_password": NEW_PASSWORD}
    )
    assert late.status_code == 422

    rows = await owner_sql(db_urls[1], "SELECT encode(token_hash, 'hex') FROM user_tokens")
    stored = {r[0] for r in rows}
    assert token not in stored  # only hashes are stored
    assert expired not in stored
    actions = [
        r[0] for r in await owner_sql(db_urls[1], "SELECT action FROM audit_logs ORDER BY id")
    ]
    assert "auth.password_reset_request" in actions
    assert "auth.password_reset" in actions
    audit_text = str(await owner_sql(db_urls[1], "SELECT details FROM audit_logs"))
    assert token not in audit_text


async def test_mail_flood_guard_and_disabled_mail(make: AppFactory) -> None:
    users, mailer = make()
    await users.register("flood@reset.test")
    anon = users.client()
    for _ in range(8):
        response = await anon.post(
            "/api/v1/auth/password/forgot", json={"email": "flood@reset.test"}
        )
        assert response.status_code == 204
    resets = [m for m in mailer.to("flood@reset.test") if "/reset-password" in m.text]
    assert len(resets) == 5

    off, _ = make()
    off.app.state.mailer = None
    client = off.client()
    unavailable = await client.post(
        "/api/v1/auth/password/forgot", json={"email": "flood@reset.test"}
    )
    assert unavailable.status_code == 503
    owner = await off.register("nomail@reset.test", "No Mail Co")  # sign-up still works
    invite = await owner.post(
        f"/api/v1/orgs/{owner.org_id}/invitations", json={"email": "x@reset.test", "role": "member"}
    )
    assert invite.status_code == 503


async def test_email_verification(make: AppFactory) -> None:
    users, mailer = make()
    bea = await users.register("bea@verify.test", "Verify Co")
    assert bea.user["email_verified_at"] is None
    first = mailer.token("bea@verify.test", "/verify-email")

    assert (await bea.post("/api/v1/auth/email/verify/send")).status_code == 204
    second = mailer.token("bea@verify.test", "/verify-email")
    assert second != first
    anon = users.client()
    stale = await anon.post("/api/v1/auth/email/verify", json={"token": first})
    assert stale.status_code == 422  # a new link replaces the old one

    assert (await anon.post("/api/v1/auth/email/verify", json={"token": second})).status_code == 204
    me = (await bea.get("/api/v1/auth/me")).json()
    assert me["user"]["email_verified_at"] is not None
    count = len(mailer.sent)
    assert (await bea.post("/api/v1/auth/email/verify/send")).status_code == 204
    assert len(mailer.sent) == count  # already verified: nothing sent


async def test_invitation_lifecycle(make: AppFactory, db_urls: tuple[str, str]) -> None:
    users, mailer = make(allow_signup=False)  # invitations work even with sign-up closed
    owner = await _owner_with_signup_closed(make, users)
    base = f"/api/v1/orgs/{owner.org_id}/invitations"

    created = await owner.post(base, json={"email": "New.Person@invite.test", "role": "member"})
    assert created.status_code == 201, created.text
    assert created.json()["email"] == "new.person@invite.test"
    token = mailer.token("new.person@invite.test", "/invite")
    listed = (await owner.get(base)).json()["items"]
    assert [i["email"] for i in listed] == ["new.person@invite.test"]

    anon = users.client()
    preview = await anon.post("/api/v1/invitations/lookup", json={"token": token})
    assert preview.json()["organization_name"] == "Invite Co"
    assert preview.json()["role"] == "member"

    blocked = await anon.post(
        "/api/v1/auth/register",
        json={"email": "new@open.test", "password": PASSWORD, "display_name": "x"},
    )
    assert blocked.status_code == 403
    wrong = await anon.post(
        "/api/v1/auth/register",
        json={
            "email": "someone.else@invite.test",
            "password": PASSWORD,
            "display_name": "Else",
            "invite_token": token,
        },
    )
    assert wrong.status_code == 422
    assert wrong.json()["errors"][0]["loc"] == ["body", "email"]
    joined = await anon.post(
        "/api/v1/auth/register",
        json={
            "email": "new.person@invite.test",
            "password": PASSWORD,
            "display_name": "New Person",
            "invite_token": token,
        },
    )
    assert joined.status_code == 201, joined.text
    assert joined.json()["organization"]["id"] == str(owner.org_id)
    assert joined.json()["organization"]["role"] == "member"
    assert joined.json()["user"]["email_verified_at"] is not None
    assert (await owner.get(base)).json()["items"] == []
    again = await users.client().post("/api/v1/invitations/lookup", json={"token": token})
    assert again.status_code == 422

    # Existing members cannot be invited again.
    duplicate = await owner.post(base, json={"email": "new.person@invite.test", "role": "viewer"})
    assert duplicate.status_code == 409

    actions = [
        r[0]
        for r in await owner_sql(
            db_urls[1], "SELECT action FROM audit_logs WHERE target_type = 'invitation' ORDER BY id"
        )
    ]
    assert actions == ["org.invite.create", "org.invite.accept"]


async def _owner_with_signup_closed(make: AppFactory, closed: Users) -> ApiUser:
    """Create the owner through an open app, then act through the closed one."""
    opened, _ = make()
    owner = await opened.register("owner@invite.test", "Invite Co")
    client = closed.client()
    response = await client.post(
        "/api/v1/auth/login", json={"email": "owner@invite.test", "password": PASSWORD}
    )
    assert response.status_code == 200
    return ApiUser(
        client=client, csrf=response.json()["csrf_token"], user=owner.user, org=owner.org
    )


async def test_existing_users_accept_and_role_rules(
    make: AppFactory, db_urls: tuple[str, str]
) -> None:
    users, mailer = make()
    owner = await users.register("own@roles-invite.test", "Roles Invite")
    admin = await users.register("adm@roles-invite.test")
    member = await users.register("mem@roles-invite.test")
    bob = await users.register("bob@roles-invite.test", "Bob Co")
    carol = await users.register("carol@roles-invite.test")
    mallory = await users.register("mallory@roles-invite.test", "Mal Co")
    await add_org_member(db_urls[1], owner.org_id, admin.id, "admin")
    await add_org_member(db_urls[1], owner.org_id, member.id, "member")
    base = f"/api/v1/orgs/{owner.org_id}/invitations"

    # Admins invite below admin only; owners may invite admins; members cannot invite.
    assert (
        await admin.post(base, json={"email": "x@roles-invite.test", "role": "admin"})
    ).status_code == 403
    assert (
        await member.post(base, json={"email": "x@roles-invite.test", "role": "viewer"})
    ).status_code == 403
    assert (
        await owner.post(base, json={"email": "x@roles-invite.test", "role": "admin"})
    ).status_code == 201
    # Other organizations see nothing (TS-Q).
    assert (await mallory.get(base)).status_code == 404
    assert (
        await mallory.post(base, json={"email": "m@x.test", "role": "member"})
    ).status_code == 404

    invited = await admin.post(base, json={"email": "bob@roles-invite.test", "role": "viewer"})
    assert invited.status_code == 201
    first = mailer.token("bob@roles-invite.test", "/invite")
    await admin.post(base, json={"email": "bob@roles-invite.test", "role": "member"})  # replaces
    token = mailer.token("bob@roles-invite.test", "/invite")
    assert (await bob.post("/api/v1/invitations/accept", json={"token": first})).status_code == 422

    # A forwarded link does not work for another account, and is not used up by the attempt.
    stolen = await carol.post("/api/v1/invitations/accept", json={"token": token})
    assert stolen.status_code == 403
    accepted = await bob.post("/api/v1/invitations/accept", json={"token": token})
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["role"] == "member"
    orgs = {o["name"]: o["role"] for o in (await bob.get("/api/v1/orgs")).json()["items"]}
    assert orgs == {"Bob Co": "owner", "Roles Invite": "member"}

    revocable = await owner.post(base, json={"email": "later@roles-invite.test", "role": "member"})
    revoke_url = f"{base}/{revocable.json()['id']}"
    assert (await mallory.delete(revoke_url)).status_code == 404
    assert (await owner.delete(revoke_url)).status_code == 204
    revoked = mailer.token("later@roles-invite.test", "/invite")
    lookup = await users.client().post("/api/v1/invitations/lookup", json={"token": revoked})
    assert lookup.status_code == 422
    assert (await owner.delete(revoke_url)).status_code == 404


async def test_lockout_sends_a_notice(make: AppFactory) -> None:
    """09 SC-02: the owner hears about a lockout, even though the response is an error."""
    users, mailer = make()
    await users.register("locked@notice.test")
    for _ in range(5):
        assert (await login(users, "locked@notice.test", "wrong-password-123")).status_code == 401
    await asyncio.gather(*list(users.app.state.mail_tasks))
    notices = [m for m in mailer.to("locked@notice.test") if "locked" in m.subject]
    assert len(notices) == 1
    assert "wrong-password" not in notices[0].text
    assert (await login(users, "locked@notice.test", PASSWORD)).status_code == 429


async def test_invite_links_and_verification_mail_use_the_app_origin(make: AppFactory) -> None:
    users, mailer = make()
    await users.register("links@invite.test")
    [message] = mailer.to("links@invite.test")
    assert f"{ORIGIN}/verify-email#token=" in message.text
