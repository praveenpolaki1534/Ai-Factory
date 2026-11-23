"""Signing in to a project-management tool with OAuth, end to end (17 §6, E7), against a
stand-in Jira Cloud (an httpx mock transport: no network in tests) with real PostgreSQL, sealing
and jobs: the consent URL, the callback's checks, the worker's exchange, the check with a bearer
token on Jira's API base, a refresh before expiry, and a revoked sign-in."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.core.sealing import generate_key_pair_pem, keyring_from_pems
from aifp.integrations.jobs import integration_check, integration_oauth
from aifp.integrations.service import CHECK_JOB, OAUTH_JOB
from aifp.jobs.queue import Job
from aifp.jobs.worker import JobContext
from aifp.main_api import create_app
from tests.integration.conftest import ORIGIN, Users, add_org_member, make_settings, owner_sql
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures
    app_sessions,
    system_sessions,
)

SECRET = "app-secret-" + "s" * 20  # the shape of a client secret, not a real one
CODE = "code-" + "c" * 30
ACCESS, REFRESH = "acc-one-" + "a" * 30, "ref-one-" + "r" * 30
ACCESS_2, REFRESH_2 = "acc-two-" + "a" * 30, "ref-two-" + "r" * 30
API = "/ex/jira/c-2/rest/api/3"


@pytest.fixture
async def oauth_users(db_urls: tuple[str, str]) -> AsyncIterator[tuple[Users, str]]:
    private_pem, public_pem = generate_key_pair_pem()
    settings = make_settings(
        db_urls[0],
        master_public_key=SecretStr(public_pem),
        master_key_id=1,
        oauth_jira_client_id="jira-app",
        oauth_azure_devops_client_id="ado-app",
        trello_api_key="trello-key",
    )
    app = create_app(settings)
    factory = Users(app)
    try:
        yield factory, private_pem
    finally:
        await factory.close()
        await app.state.engine.dispose()


class FakeAtlassian:
    """auth.atlassian.com's token endpoint, the accessible sites and a Jira site's API."""

    def __init__(self) -> None:
        self.token_calls: list[dict[str, Any]] = []
        self.api_auth: list[str] = []
        self.revoked = False

    def handler(self, request: httpx.Request) -> httpx.Response:
        where = request.url.host + request.url.path
        if where == "auth.atlassian.com/oauth/token":
            body = json.loads(request.content)
            self.token_calls.append(body)
            if body["grant_type"] == "authorization_code":
                assert body["code"] == CODE
                first = {"access_token": ACCESS, "refresh_token": REFRESH, "expires_in": 3600}
                return httpx.Response(200, json=first)
            if self.revoked:
                return httpx.Response(400, json={"error": "invalid_grant"})
            assert body["refresh_token"] == REFRESH
            second = {"access_token": ACCESS_2, "refresh_token": REFRESH_2, "expires_in": 3600}
            return httpx.Response(200, json=second)
        if where == "api.atlassian.com/oauth/token/accessible-resources":
            return httpx.Response(200, json=[
                {"id": "c-1", "url": "https://other.atlassian.net", "name": "Other"},
                {"id": "c-2", "url": "https://acme.atlassian.net", "name": "Acme"}])  # fmt: skip
        if request.url.host == "api.atlassian.com" and request.url.path.startswith(API):
            self.api_auth.append(request.headers["Authorization"])
            if request.url.path.endswith("/myself"):
                return httpx.Response(200, json={"accountId": "a1", "displayName": "Mia"})
            projects = {"values": [{"id": "100", "key": "HR", "name": "HRMS"}], "isLast": True}
            return httpx.Response(200, json=projects)
        return httpx.Response(404)


async def test_signing_in_to_jira_cloud(
    oauth_users: tuple[Users, str],
    db_urls: tuple[str, str],
    app_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
    system_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
) -> None:
    users, private_pem = oauth_users
    owner = db_urls[1]
    user = await users.register("admin@oauth.test", "OAuth Co")
    org = user.org_id
    atlassian = FakeAtlassian()
    worker_settings = make_settings(
        db_urls[0],
        oauth_jira_client_id="jira-app",
        oauth_jira_client_secret=SecretStr(SECRET),
    )
    ctx = JobContext(
        app_sessions=app_sessions,
        system_sessions=system_sessions,
        services={
            "keyring": keyring_from_pems(private_pem, 1),
            "settings": worker_settings,
            "integration_transport": httpx.MockTransport(atlassian.handler),
        },
    )

    async def run(job_type: str, handler: Any) -> dict[str, Any]:
        rows = await owner_sql(
            owner,
            "SELECT id, payload FROM jobs WHERE job_type = :t AND status = 'queued' ORDER BY id",
            {"t": job_type},
        )
        assert rows, f"no queued {job_type} job"
        job_id, payload = rows[-1]
        await owner_sql(owner, "UPDATE jobs SET status = 'succeeded' WHERE id = :i", {"i": job_id})
        await handler(Job(job_id, org, "ingestion", job_type, payload, 0, 3, 0), ctx)
        return dict(payload)

    # --- what the platform offers, and who may start
    options = (await user.get("/api/v1/integrations/sign-in")).json()["items"]
    assert [(o["provider"], o["kind"], o["base_url"]) for o in options] == [
        ("jira", "oauth", "optional"), ("azure_devops", "oauth", "required"),
        ("trello", "trello", None),
    ]  # fmt: skip
    assert options[2]["api_key"] == "trello-key"
    start = f"/api/v1/orgs/{org}/integrations/oauth"
    member = await users.register("dev@oauth.test", "Elsewhere")
    await add_org_member(owner, org, member.id, "member")
    assert (await member.post(start, json={"provider": "jira"})).status_code == 403
    linear = await user.post(start, json={"provider": "linear"})
    assert linear.status_code == 422  # no app for Linear on this platform
    ado = await user.post(start, json={"provider": "azure_devops"})
    assert ado.status_code == 422  # the organization URL is needed

    began = await user.post(
        start, json={"provider": "jira", "base_url": "https://acme.atlassian.net"}
    )
    assert began.status_code == 201, began.text
    sign_in_id = began.json()["id"]
    consent = began.json()["authorize_url"]
    q = {k: v[0] for k, v in parse_qs(urlsplit(consent).query).items()}
    assert consent.startswith("https://auth.atlassian.com/authorize?")
    assert q["redirect_uri"] == f"{ORIGIN}/api/v1/integrations/oauth/callback"
    assert q["code_challenge_method"] == "S256"
    state = q["state"]
    assert state.startswith(f"{org}.{sign_in_id}.")

    # --- the callback: only the person who started, with the state as it was sent, once
    callback = "/api/v1/integrations/oauth/callback"
    page = f"{ORIGIN}/settings/integrations"
    forged = await user.get(callback, params={"state": state[:-4] + "xxxx", "code": CODE})
    assert (forged.status_code, forged.headers["location"]) == (303, f"{page}?oauth_error=invalid")
    stranger = await member.get(callback, params={"state": state, "code": CODE})
    assert stranger.headers["location"] == f"{page}?oauth_error=invalid"
    signed_out = httpx.AsyncClient(transport=httpx.ASGITransport(app=users.app),
                                   base_url="http://test")  # fmt: skip
    async with signed_out:
        anonymous = await signed_out.get(callback, params={"state": state, "code": CODE})
    assert anonymous.headers["location"] == f"{page}?oauth_error=signed_out"
    back = await user.get(callback, params={"state": state, "code": CODE})
    assert (back.status_code, back.headers["location"]) == (303, f"{page}?oauth={sign_in_id}")
    again = await user.get(callback, params={"state": state, "code": CODE})
    assert again.headers["location"] == f"{page}?oauth_error=invalid"  # used
    status_url = f"{start}/{sign_in_id}"
    assert (await user.get(status_url)).json()["status"] == "exchanging"
    [hidden] = await owner_sql(
        owner,
        "SELECT has_column_privilege('aifp_app', 'integration_oauth_states', 'code_verifier', "
        "'SELECT'), has_column_privilege('aifp_app', 'integration_oauth_states', "
        "'code_ciphertext', 'SELECT'), has_column_privilege('aifp_app', "
        "'integration_connections', 'refresh_ciphertext', 'SELECT')",
    )
    assert tuple(hidden) == (False, False, False)

    # --- the worker exchanges the code and checks the new connection
    await run(OAUTH_JOB, integration_oauth)
    [exchange] = atlassian.token_calls
    assert (exchange["client_secret"], exchange["redirect_uri"]) == (
        SECRET, f"{ORIGIN}/api/v1/integrations/oauth/callback",
    )  # fmt: skip
    done = (await user.get(status_url)).json()
    assert (done["status"], done["error"]) == ("connected", None)
    [(code_left,)] = await owner_sql(
        owner, "SELECT code_ciphertext FROM integration_oauth_states WHERE id = :i",
        {"i": UUID(sign_in_id)},
    )  # fmt: skip
    assert code_left is None  # the code is gone once used
    await run(CHECK_JOB, integration_check)
    [connection] = (await user.get(f"/api/v1/orgs/{org}/integrations")).json()["items"]
    assert connection["id"] == done["connection_id"]
    assert (connection["auth_kind"], connection["status"], connection["base_url"]) == (
        "oauth", "connected", "https://acme.atlassian.net",
    )  # fmt: skip
    assert connection["account"]["name"] == "Mia"
    assert connection["resources"][0]["key"] == "HR"
    assert set(atlassian.api_auth) == {f"Bearer {ACCESS}"}
    fingerprint = connection["token_fingerprint"]

    # --- a token about to expire is refreshed first, and the new ones are kept sealed
    connection_id = UUID(connection["id"])
    await owner_sql(
        owner,
        "UPDATE integration_connections SET token_expires_at = now() + interval '30 seconds' "
        "WHERE id = :c",
        {"c": connection_id},
    )
    await user.post(f"/api/v1/orgs/{org}/integrations/{connection_id}/check")
    await run(CHECK_JOB, integration_check)
    assert atlassian.token_calls[-1]["grant_type"] == "refresh_token"
    assert atlassian.api_auth[-1] == f"Bearer {ACCESS_2}"
    [renewed] = (await user.get(f"/api/v1/orgs/{org}/integrations")).json()["items"]
    assert renewed["status"] == "connected"
    assert renewed["token_fingerprint"] != fingerprint
    leaked = await owner_sql(
        owner,
        "SELECT count(*) FROM integration_connections WHERE row_to_json(integration_connections)"
        "::text LIKE ANY(:t) UNION ALL SELECT count(*) FROM jobs WHERE payload::text LIKE ANY(:t) "
        "UNION ALL SELECT count(*) FROM audit_logs WHERE details::text LIKE ANY(:t) UNION ALL "
        "SELECT count(*) FROM integration_oauth_states WHERE "
        "row_to_json(integration_oauth_states)::text LIKE ANY(:t)",
        {"t": [f"%{v}%" for v in (ACCESS, REFRESH, ACCESS_2, REFRESH_2, CODE, SECRET)]},
    )
    assert [r[0] for r in leaked] == [0, 0, 0, 0]

    # --- a revoked sign-in fails the connection, which says to sign in again
    atlassian.revoked = True
    await owner_sql(
        owner,
        "UPDATE integration_connections SET token_expires_at = now() WHERE id = :c",
        {"c": connection_id},
    )
    await user.post(f"/api/v1/orgs/{org}/integrations/{connection_id}/check")
    await run(CHECK_JOB, integration_check)
    [failed] = (await user.get(f"/api/v1/orgs/{org}/integrations")).json()["items"]
    assert failed["status"] == "failed"
    assert "sign in again" in failed["error"]

    # --- a person who cancels at the tool
    cancelled = await user.post(start, json={"provider": "jira"})
    cancel_state = parse_qs(urlsplit(cancelled.json()["authorize_url"]).query)["state"][0]
    refused = await user.get(callback, params={"state": cancel_state, "error": "access_denied"})
    assert refused.headers["location"] == f"{page}?oauth={cancelled.json()['id']}"
    told = (await user.get(f"{start}/{cancelled.json()['id']}")).json()
    assert (told["status"], told["error"]) == (
        "failed", "The sign-in was cancelled or refused at the tool",
    )  # fmt: skip


# --- installing the GitHub App (E14) -----------------------------------------------------------


@pytest.fixture
async def app_users(db_urls: tuple[str, str]) -> AsyncIterator[tuple[Users, str]]:
    private_pem, public_pem = generate_key_pair_pem()
    settings = make_settings(
        db_urls[0],
        master_public_key=SecretStr(public_pem),
        master_key_id=1,
        github_app_slug="ai-factory",
        github_app_client_id="Iv1.app",
    )
    app = create_app(settings)
    factory = Users(app)
    try:
        yield factory, private_pem
    finally:
        await factory.close()
        await app.state.engine.dispose()


class FakeGitHubApp:
    def __init__(self) -> None:
        self.minted = 0
        self.graphql_auth: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        where = request.url.host + request.url.path
        if where == "github.com/login/oauth/access_token":
            return httpx.Response(200, json={"access_token": "person-token"})
        if where == "api.github.com/user/installations":
            return httpx.Response(200, json={"installations": [{"id": 7}]})
        if where == "api.github.com/app/installations/7":
            assert request.headers["Authorization"].count(".") == 2  # the app's JWT
            return httpx.Response(200, json={"account": {"login": "acme", "type": "Organization"}})
        if where == "api.github.com/app/installations/7/access_tokens":
            self.minted += 1
            expires = "2030-01-01T00:00:00Z" if self.minted > 1 else "2020-01-01T00:00:00Z"
            return httpx.Response(201, json={"token": f"ghs_{self.minted}", "expires_at": expires})
        if where == "api.github.com/graphql":
            self.graphql_auth.append(request.headers["Authorization"])
            query = json.loads(request.content)["query"]
            if query.startswith("query Owner"):
                org = {"id": "O", "login": "acme"}
                return httpx.Response(200, json={"data": {"organization": org}})
            projects = {"nodes": [{"id": "PVT_9", "number": 4, "title": "Roadmap"}]}
            owner = {"login": "acme", "projectsV2": projects}
            return httpx.Response(200, json={"data": {"organization": owner}})
        return httpx.Response(404)


async def test_installing_the_github_app(
    app_users: tuple[Users, str],
    db_urls: tuple[str, str],
    app_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
    system_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
) -> None:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    users, private_pem = app_users
    owner = db_urls[1]
    user = await users.register("admin@app.test", "App Co")
    org = user.org_id
    github = FakeGitHubApp()
    app_key = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()  # fmt: skip
    ctx = JobContext(
        app_sessions=app_sessions,
        system_sessions=system_sessions,
        services={
            "keyring": keyring_from_pems(private_pem, 1),
            "settings": make_settings(
                db_urls[0],
                github_app_id=12345,
                github_app_client_id="Iv1.app",
                github_app_client_secret=SecretStr(SECRET),
                github_app_private_key=SecretStr(app_key),
            ),
            "integration_transport": httpx.MockTransport(github.handler),
        },
    )

    async def run(job_type: str, handler: Any) -> None:
        rows = await owner_sql(
            owner,
            "SELECT id, payload FROM jobs WHERE job_type = :t AND status = 'queued' ORDER BY id",
            {"t": job_type},
        )
        job_id, payload = rows[-1]
        await owner_sql(owner, "UPDATE jobs SET status = 'succeeded' WHERE id = :i", {"i": job_id})
        await handler(Job(job_id, org, "ingestion", job_type, payload, 0, 3, 0), ctx)

    options = (await user.get("/api/v1/integrations/sign-in")).json()["items"]
    assert [(o["provider"], o["kind"]) for o in options] == [("github_projects", "github_app")]
    began = await user.post(f"/api/v1/orgs/{org}/integrations/github-app", json={})
    assert began.status_code == 201, began.text
    install = began.json()["authorize_url"]
    assert install.startswith("https://github.com/apps/ai-factory/installations/new?state=")
    state = install.split("state=", 1)[1]
    callback = "/api/v1/integrations/github-app/callback"
    page = f"{ORIGIN}/settings/integrations"
    back = await user.get(
        callback, params={"state": state, "code": CODE, "installation_id": 7,
                          "setup_action": "install"},
    )  # fmt: skip
    assert back.headers["location"] == f"{page}?oauth={began.json()['id']}"
    await run(OAUTH_JOB, integration_oauth)
    done = (await user.get(f"/api/v1/orgs/{org}/integrations/oauth/{began.json()['id']}")).json()
    assert (done["status"], done["error"]) == ("connected", None), done
    await run(CHECK_JOB, integration_check)  # the first token had expired: minted again
    [connection] = (await user.get(f"/api/v1/orgs/{org}/integrations")).json()["items"]
    assert (connection["auth_kind"], connection["status"], connection["name"]) == (
        "github_app", "connected", "GitHub: acme",
    )  # fmt: skip
    assert connection["account"]["name"] == "acme (GitHub App)"
    assert connection["resources"] == [{"id": "PVT_9", "name": "acme: Roadmap", "key": "#4",
                                        "kind": "project"}]  # fmt: skip
    assert github.minted == 2
    assert set(github.graphql_auth) == {"Bearer ghs_2"}
    leaked = await owner_sql(
        owner,
        "SELECT count(*) FROM integration_connections WHERE row_to_json(integration_connections)"
        "::text LIKE ANY(:t)",
        {"t": ["%ghs_1%", "%ghs_2%", "%person-token%"]},
    )
    assert leaked[0][0] == 0

    # An installation id that is not the installing person's is refused.
    again = await user.post(f"/api/v1/orgs/{org}/integrations/github-app", json={})
    forged_state = again.json()["authorize_url"].split("state=", 1)[1]
    await user.get(callback, params={"state": forged_state, "code": CODE, "installation_id": 8})
    await run(OAUTH_JOB, integration_oauth)
    refused = (await user.get(f"/api/v1/orgs/{org}/integrations/oauth/{again.json()['id']}")).json()
    assert refused["status"] == "failed"
    assert "not one of yours" in refused["error"]
