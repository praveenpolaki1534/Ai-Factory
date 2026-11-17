"""`claude auth status` output as the providers page shows it (aifp.agents.session_status)."""

from __future__ import annotations

import pytest

from aifp.agents.session_status import parse


@pytest.mark.unit
def test_auth_status_output_is_parsed_without_secrets() -> None:
    raw = (
        '{"loggedIn": true, "authMethod": "claude.ai", "email": "a@b.test", "orgName": "Team",'
        ' "subscriptionType": "max", "loginExpiresAt": "2026-12-16T02:38:35.124Z"}'
    )
    status = parse(raw, token=False)
    assert (status.state, status.auth, status.account, status.subscription) == (
        "signed_in", "login", "a@b.test", "max",
    )  # fmt: skip
    assert status.login_expires_at is not None
    assert status.login_expires_at.year == 2026
    assert parse('{"loggedIn": false}', token=False).state == "signed_out"
    assert parse('{"loggedIn": true}', token=True).auth == "token"
    assert parse("not json", token=False).state == "unavailable"
