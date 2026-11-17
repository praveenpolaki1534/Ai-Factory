"""The Claude session on the providers API: what the host reports, and the organization's choice
between the session and its provider key. The CLI is not started (the status is a stub)."""

from __future__ import annotations

from datetime import UTC, datetime

from aifp.agents.session_status import SessionStatus
from tests.integration.conftest import Users, add_org_member, owner_sql

SIGNED_IN = SessionStatus(
    "signed_in",
    auth="login",
    account="builder@example.test",
    organization="Example Team",
    subscription="max",
    login_expires_at=datetime(2026, 12, 16, tzinfo=UTC),
)


class FixedStatus:
    def __init__(self, status: SessionStatus) -> None:
        self.status = status
        self.refreshed = 0

    async def get(self, *, refresh: bool = False) -> SessionStatus:
        self.refreshed += int(refresh)
        return self.status


async def test_the_session_is_shown_and_chosen_per_organization(
    users: Users, db_urls: tuple[str, str]
) -> None:
    owner = await users.register("owner@session.test", "Session Co")
    base = f"/api/v1/orgs/{owner.org_id}/models/session"
    app = users.app

    # A deployment without sessions: nothing to show, nothing to switch on.
    app.state.session_status = None
    off = (await owner.get(base)).json()
    assert (off["offered"], off["enabled"], off["state"]) == (False, False, "not_offered")
    refused = await owner.put(base, json={"enabled": True})
    assert refused.status_code == 409

    # A deployment with sessions: on unless the organization chooses its key.
    stub = FixedStatus(SIGNED_IN)
    app.state.session_status = stub
    shown = (await owner.get(base)).json()
    assert shown["offered"] is True
    assert shown["enabled"] is True
    assert (shown["state"], shown["auth"], shown["subscription"]) == ("signed_in", "login", "max")
    assert shown["account"] == "builder@example.test"

    chosen = await owner.put(base, json={"enabled": False})
    assert chosen.status_code == 200
    assert chosen.json()["enabled"] is False
    [row] = await owner_sql(
        db_urls[1], "SELECT settings->>'agent_backend' FROM organizations WHERE id = :id",
        {"id": owner.org_id},
    )  # fmt: skip
    assert row[0] == "api"
    assert (await owner.put(base, json={"enabled": True})).json()["enabled"] is True

    checked = await owner.post(f"{base}/check")
    assert checked.status_code == 200
    assert stub.refreshed == 1

    # A member sees the state but not whose account it is, and cannot change the choice.
    member = await users.register("member@session.test", "Other Co")
    await add_org_member(db_urls[1], owner.org_id, member.id, "member")
    seen = (await member.get(base)).json()
    assert seen["state"] == "signed_in"
    assert seen["account"] is None
    assert seen["organization"] is None
    assert (await member.put(base, json={"enabled": False})).status_code == 403
    assert (await member.post(f"{base}/check")).status_code == 403
