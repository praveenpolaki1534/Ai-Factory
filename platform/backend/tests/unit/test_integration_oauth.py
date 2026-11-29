"""Signing in to project-management tools (17 §6, E7): consent URLs with PKCE and the state, the
code exchange and refresh for each tool (a stand-in token endpoint, no network), Jira Cloud's
site, Trello's authorization page, and OAuth tokens used as bearer tokens."""

from __future__ import annotations

import base64
import hashlib
import json
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from pydantic import SecretStr

from aifp.core.provider_http import ProviderError
from aifp.core.settings import Settings
from aifp.integrations import oauth, providers
from aifp.integrations.providers import Credential

SECRET = "app-secret-" + "s" * 20  # the shape of a client secret, not a real one
ACCESS = "acc-" + "a" * 30
REFRESH = "ref-" + "r" * 30


def settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "app_base_url": "https://factory.example.test",
        "oauth_jira_client_id": "jira-app",
        "oauth_jira_client_secret": SecretStr(SECRET),
        "oauth_github_client_id": "gh-app",
        "trello_api_key": "trello-key",
        **overrides,
    }
    return Settings.model_validate(values)


def query(url: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


def test_the_consent_url_carries_pkce_and_the_state() -> None:
    verifier = oauth.new_verifier()
    url = oauth.authorize_url(
        "jira", client="jira-app", redirect="https://f.test/cb", state="o.s.x", verifier=verifier
    )
    assert url.startswith("https://auth.atlassian.com/authorize?")
    q = query(url)
    assert (q["client_id"], q["redirect_uri"], q["state"], q["response_type"]) == (
        "jira-app", "https://f.test/cb", "o.s.x", "code",
    )  # fmt: skip
    assert q["audience"] == "api.atlassian.com"
    assert "offline_access" in q["scope"]
    expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
    assert (q["code_challenge"], q["code_challenge_method"]) == (expected.decode(), "S256")
    assert 43 <= len(verifier) <= 128  # RFC 7636
    secret, hashed = oauth.new_state()
    assert oauth.state_hash(secret) == hashed and len(secret) >= 40  # noqa: PT018


def test_what_the_platform_offers() -> None:
    configured = settings()
    assert oauth.configured(configured) == ["jira", "github_projects"]
    assert oauth.redirect_uri(configured) == (
        "https://factory.example.test/api/v1/integrations/oauth/callback"
    )
    trello = oauth.trello_authorize_url(configured)
    assert trello is not None
    q = query(trello)
    assert (q["key"], q["response_type"], q["callback_method"]) == (
        "trello-key",
        "token",
        "fragment",
    )
    assert q["return_url"] == "https://factory.example.test/settings/integrations/trello"
    assert oauth.trello_authorize_url(settings(trello_api_key=None)) is None
    assert oauth.client_secret(configured, "github_projects") is None  # the api has no secret


class TokenEndpoint:
    def __init__(self, answers: dict[str, Any]) -> None:
        self.answers = answers
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        answer = self.answers[request.url.host + request.url.path]
        return answer if isinstance(answer, httpx.Response) else httpx.Response(200, json=answer)

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)

    def body(self, i: int = -1) -> dict[str, str]:
        request = self.requests[i]
        if request.headers["Content-Type"].startswith("application/json"):
            return dict(json.loads(request.content))
        return {k: v[0] for k, v in parse_qs(request.content.decode()).items()}


async def test_the_code_exchange_for_each_tool() -> None:
    endpoint = TokenEndpoint({
        "auth.atlassian.com/oauth/token": {"access_token": ACCESS, "refresh_token": REFRESH,
                                           "expires_in": 3600},
        "login.microsoftonline.com/organizations/oauth2/v2.0/token": {
            "access_token": ACCESS, "refresh_token": REFRESH, "expires_in": 3599},
        "api.linear.app/oauth/token": {"access_token": ACCESS, "expires_in": 315705599},
        "github.com/login/oauth/access_token": {"access_token": ACCESS, "scope": "project,repo"},
    })  # fmt: skip
    for provider in ("jira", "azure_devops", "linear", "github_projects"):
        tokens = await oauth.exchange(
            provider, client="c", secret=SECRET, code="the-code", verifier="v" * 50,
            redirect="https://f.test/cb", transport=endpoint.transport,
        )  # fmt: skip
        assert tokens.access == ACCESS
        sent = endpoint.body()
        assert sent == {"grant_type": "authorization_code", "client_id": "c",
                        "client_secret": SECRET, "code": "the-code",
                        "redirect_uri": "https://f.test/cb", "code_verifier": "v" * 50}  # fmt: skip
        assert SECRET not in str(endpoint.requests[-1].url)
    # Jira takes JSON; the others a form.
    kinds = [r.headers["Content-Type"] for r in endpoint.requests]
    assert kinds[0] == "application/json"
    assert all(k == "application/x-www-form-urlencoded" for k in kinds[1:])
    github = await oauth.exchange(
        "github_projects", client="c", secret=SECRET, code="x", verifier="v" * 50,
        redirect="r", transport=endpoint.transport,
    )  # fmt: skip
    assert (github.refresh, github.expires_at) == (None, None)  # GitHub OAuth apps: no expiry


async def test_refused_codes_and_revoked_sign_ins() -> None:
    endpoint = TokenEndpoint({
        "github.com/login/oauth/access_token": {"error": "bad_verification_code",
                                                "error_description": "The code is wrong"},
        "auth.atlassian.com/oauth/token": httpx.Response(403, json={"error": "invalid_grant"}),
        "api.linear.app/oauth/token": httpx.Response(400, json={"error": "invalid_grant"}),
    })  # fmt: skip
    with pytest.raises(oauth.OAuthError) as github:
        await oauth.exchange("github_projects", client="c", secret=SECRET, code="x",
                             verifier="v", redirect="r", transport=endpoint.transport)  # fmt: skip
    assert github.value.revoked
    with pytest.raises(oauth.OAuthError) as linear:
        await oauth.refresh("linear", client="c", secret=SECRET, refresh_token=REFRESH,
                            transport=endpoint.transport)  # fmt: skip
    assert linear.value.revoked
    assert SECRET not in linear.value.message
    assert REFRESH not in linear.value.message
    with pytest.raises(oauth.OAuthError) as jira:
        await oauth.refresh("jira", client="c", secret=SECRET, refresh_token=REFRESH,
                            transport=endpoint.transport)  # fmt: skip
    assert not jira.value.revoked  # a 403 is the provider's refusal, not a spent grant


def test_a_sign_in_can_register_the_webhook() -> None:
    """Registering a webhook (E12) through a signed-in connection needs its own scope: Jira's
    dynamic webhooks ``manage:jira-webhook``, GitHub's organization webhooks
    ``admin:org_hook``. Linear's would need ``admin`` (every admin endpoint), so it is not
    asked for."""

    def scopes(provider: str) -> set[str]:
        url = oauth.authorize_url(
            provider, client="c", redirect="https://f.test/cb", state="s", verifier="v" * 43
        )
        return set(query(url)["scope"].replace(",", " ").split())

    assert "manage:jira-webhook" in scopes("jira")
    assert "admin:org_hook" in scopes("github_projects")
    assert "admin" not in scopes("linear")


async def test_a_refresh_keeps_the_refresh_token_a_tool_does_not_rotate() -> None:
    endpoint = TokenEndpoint({
        "login.microsoftonline.com/organizations/oauth2/v2.0/token": {
            "access_token": "new-access", "expires_in": 3600},
        "auth.atlassian.com/oauth/token": {"access_token": "new-access",
                                           "refresh_token": "rotated", "expires_in": 3600},
    })  # fmt: skip
    kept = await oauth.refresh(
        "azure_devops", client="c", secret=SECRET, refresh_token=REFRESH,
        transport=endpoint.transport,
    )  # fmt: skip
    assert (kept.access, kept.refresh) == ("new-access", REFRESH)
    assert endpoint.body()["scope"].endswith("offline_access")
    rotated = await oauth.refresh(
        "jira", client="c", secret=SECRET, refresh_token=REFRESH, transport=endpoint.transport
    )
    assert rotated.refresh == "rotated"
    assert endpoint.body()["grant_type"] == "refresh_token"


async def test_jira_cloud_finds_the_site_the_person_chose() -> None:
    sites = [
        {"id": "c-1", "url": "https://first.atlassian.net", "name": "First"},
        {"id": "c-2", "url": "https://acme.atlassian.net", "name": "Acme"},
    ]
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=sites)

    transport = httpx.MockTransport(handler)
    assert await oauth.jira_site(ACCESS, "https://acme.atlassian.net", transport=transport) == (
        "https://acme.atlassian.net",
        "https://api.atlassian.com/ex/jira/c-2",
    )
    assert seen[0].headers["Authorization"] == f"Bearer {ACCESS}"
    assert (await oauth.jira_site(ACCESS, None, transport=transport))[0] == (
        "https://first.atlassian.net"
    )
    with pytest.raises(oauth.OAuthError, match=r"does not reach other.atlassian.net"):
        await oauth.jira_site(ACCESS, "https://other.atlassian.net", transport=transport)


async def test_signed_in_tokens_are_bearer_tokens_on_the_api_base() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"accountId": "a", "displayName": "Mia"})

    jira = providers.client_for(
        Credential("jira", "https://acme.atlassian.net", None, ACCESS, oauth=True,
                   api_base="https://api.atlassian.com/ex/jira/c-2"),
        transport=httpx.MockTransport(handler),
    )  # fmt: skip
    assert (await jira.account()).name == "Mia"
    assert str(seen[0].url) == "https://api.atlassian.com/ex/jira/c-2/rest/api/3/myself"
    assert seen[0].headers["Authorization"] == f"Bearer {ACCESS}"
    # Issue links still go to the site.
    assert isinstance(jira, providers.Jira)
    assert jira.site == "https://acme.atlassian.net"
    for provider in ("azure_devops", "linear"):
        credential = Credential(provider, "https://dev.azure.com/acme", None, ACCESS, oauth=True)
        headers = providers.CLIENTS[provider].headers(credential)
        assert headers == {"Authorization": f"Bearer {ACCESS}"}
    # A pasted Linear key still goes as it is.
    assert providers.Linear.headers(Credential("linear", None, None, ACCESS)) == {
        "Authorization": ACCESS
    }


async def test_signing_in_with_figma() -> None:
    """Figma (design references, not work items): its consent page with PKCE, the client in a
    Basic header (never in the form), a refresh endpoint of its own, bearer API calls."""
    figma_settings = settings(
        oauth_figma_client_id="figma-app", oauth_figma_client_secret=SecretStr(SECRET)
    )
    assert "figma" in oauth.configured(figma_settings)
    assert oauth.client_secret(figma_settings, "figma") == SECRET
    url = oauth.authorize_url(
        "figma", client="figma-app", redirect="https://f.test/cb", state="o.s.x", verifier="v" * 50
    )
    assert url.startswith("https://www.figma.com/oauth?")
    q = query(url)
    assert (q["client_id"], q["response_type"], q["state"]) == ("figma-app", "code", "o.s.x")
    assert q["scope"] == "file_content:read,current_user:read"
    assert q["code_challenge_method"] == "S256"

    endpoint = TokenEndpoint({
        "api.figma.com/v1/oauth/token": {"user_id_string": "42", "access_token": ACCESS,
                                         "token_type": "bearer", "expires_in": 7776000,
                                         "refresh_token": REFRESH},
        "api.figma.com/v1/oauth/refresh": {"access_token": ACCESS + "2", "token_type": "bearer",
                                           "expires_in": 7776000},
    })  # fmt: skip
    tokens = await oauth.exchange(
        "figma", client="figma-app", secret=SECRET, code="the-code", verifier="v" * 50,
        redirect="https://f.test/cb", transport=endpoint.transport,
    )  # fmt: skip
    assert (tokens.access, tokens.refresh) == (ACCESS, REFRESH)
    basic = "Basic " + base64.b64encode(f"figma-app:{SECRET}".encode()).decode()
    assert endpoint.requests[-1].headers["Authorization"] == basic
    assert endpoint.body() == {
        "grant_type": "authorization_code",
        "code": "the-code",
        "redirect_uri": "https://f.test/cb",
        "code_verifier": "v" * 50,
    }
    refreshed = await oauth.refresh(
        "figma", client="figma-app", secret=SECRET, refresh_token=REFRESH,
        transport=endpoint.transport,
    )  # fmt: skip
    assert endpoint.requests[-1].url.path == "/v1/oauth/refresh"
    assert endpoint.requests[-1].headers["Authorization"] == basic
    assert endpoint.body() == {"refresh_token": REFRESH}
    # Figma does not rotate refresh tokens: the one it had is kept.
    assert (refreshed.access, refreshed.refresh) == (ACCESS + "2", REFRESH)
    assert all(SECRET not in str(r.url) and SECRET not in r.content.decode()
               for r in endpoint.requests)  # fmt: skip


async def test_a_figma_sign_in_is_checked_by_its_account_and_reaches_no_boards() -> None:
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"id": "42", "handle": "Praveen", "email": "p@x.test"})

    credential = Credential("figma", None, None, ACCESS, oauth=True)
    client = providers.client_for(credential, transport=httpx.MockTransport(answer))
    account = await client.account()
    assert (account.id, account.name) == ("42", "Praveen")
    assert seen[0].url == httpx.URL("https://api.figma.com/v1/me")
    assert seen[0].headers["Authorization"] == f"Bearer {ACCESS}"
    assert await client.resources() == []
    assert "figma" in providers.NOT_BINDABLE
    with pytest.raises(ProviderError, match="design references"):
        await client.states("x")
