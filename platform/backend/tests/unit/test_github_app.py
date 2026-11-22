"""The GitHub App (17 §6, E14): its JWT, the check that an installation is the installing
person's own, minting installation tokens, and the GitHub client reaching an installation's
projects. A stand-in GitHub (an httpx mock transport, no network)."""

from __future__ import annotations

import base64
import json
from typing import Any

import httpx
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from pydantic import SecretStr

from aifp.core.settings import Settings
from aifp.integrations import github_app, providers
from aifp.integrations.oauth import OAuthError
from aifp.integrations.providers import Credential

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PEM = KEY.private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
).decode()
SECRET = "app-client-secret-" + "s" * 20  # the shape of a secret, not a real one


def settings(**overrides: Any) -> Settings:
    return Settings.model_validate(
        {
            "github_app_id": 12345,
            "github_app_slug": "ai-factory",
            "github_app_client_id": "Iv1.app",
            "github_app_client_secret": SecretStr(SECRET),
            "github_app_private_key": SecretStr(PEM),
            **overrides,
        }
    )


def unb64(part: str) -> bytes:
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


def test_the_apps_jwt_is_signed_with_its_key() -> None:
    token = github_app.app_jwt(12345, PEM, now=1_800_000_000)
    header, payload, signature = token.split(".")
    assert json.loads(unb64(header)) == {"alg": "RS256", "typ": "JWT"}
    claims = json.loads(unb64(payload))
    assert claims == {"iat": 1_799_999_940, "exp": 1_800_000_540, "iss": "12345"}
    KEY.public_key().verify(
        unb64(signature), f"{header}.{payload}".encode(), padding.PKCS1v15(), hashes.SHA256()
    )  # raises when the signature is wrong


def test_what_the_platform_offers() -> None:
    assert github_app.configured(settings())
    assert not github_app.configured(settings(github_app_slug=None))
    assert github_app.install_url(settings(), "o.s.x") == (
        "https://github.com/apps/ai-factory/installations/new?state=o.s.x"
    )


class FakeGitHub:
    def __init__(self, owned: list[int]) -> None:
        self.owned = owned
        self.requests: list[httpx.Request] = []
        self.minted = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        where = request.url.host + request.url.path
        if where == "github.com/login/oauth/access_token":
            return httpx.Response(200, json={"access_token": "person-token"})
        if where == "api.github.com/user/installations":
            assert request.headers["Authorization"] == "Bearer person-token"
            return httpx.Response(200, json={"installations": [{"id": i} for i in self.owned]})
        if where == "api.github.com/app/installations/7":
            return httpx.Response(200, json={"account": {"login": "acme", "type": "Organization"}})
        if where == "api.github.com/app/installations/7/access_tokens":
            self.minted += 1
            return httpx.Response(
                201, json={"token": f"ghs_{self.minted}", "expires_at": "2026-11-23T11:00:00Z"}
            )
        return httpx.Response(404)


async def test_an_installation_must_be_the_installing_persons() -> None:
    github = FakeGitHub(owned=[7])
    transport = httpx.MockTransport(github.handler)
    await github_app.user_owns(settings(), "the-code", 7, transport=transport)
    form = dict(x.split("=") for x in github.requests[0].content.decode().split("&"))
    assert (form["client_id"], form["code"]) == ("Iv1.app", "the-code")
    with pytest.raises(OAuthError, match="not one of yours"):
        await github_app.user_owns(settings(), "the-code", 8, transport=transport)


async def test_installation_tokens_are_minted_with_the_apps_jwt() -> None:
    github = FakeGitHub(owned=[7])
    minted = await github_app.mint(settings(), 7, transport=httpx.MockTransport(github.handler))
    assert (minted.owner, minted.owner_kind, minted.token) == ("acme", "Organization", "ghs_1")
    assert minted.expires_at is not None
    assert minted.expires_at.isoformat() == "2026-11-23T11:00:00+00:00"
    jwt = github.requests[-1].headers["Authorization"].removeprefix("Bearer ")
    assert len(jwt.split(".")) == 3
    with pytest.raises(OAuthError) as gone:
        await github_app.mint(settings(), 8, transport=httpx.MockTransport(FakeGitHub([]).handler))
    assert gone.value.revoked
    assert "install the app again" in gone.value.message


async def test_without_the_apps_key_nothing_is_minted() -> None:
    with pytest.raises(OAuthError, match="no GitHub App id or private key"):
        await github_app.mint(settings(github_app_private_key=None), 7)


async def test_the_client_reaches_the_installations_projects() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        if body["query"].startswith("query Owner"):
            return httpx.Response(
                200, json={"data": {"organization": {"id": "O", "login": "acme"}}}
            )
        return httpx.Response(200, json={"data": {"organization": {"login": "acme", "projectsV2": {
            "nodes": [{"id": "PVT_9", "number": 4, "title": "Roadmap"}]}}}})  # fmt: skip

    client = providers.client_for(
        Credential("github_projects", None, "acme", "ghs_1", oauth=True, app_owner="acme",
                   app_owner_kind="Organization"),
        transport=httpx.MockTransport(handler),
    )  # fmt: skip
    assert (await client.account()).name == "acme (GitHub App)"
    assert [(r.id, r.name, r.key) for r in await client.resources()] == [
        ("PVT_9", "acme: Roadmap", "#4")
    ]
    assert all(b["variables"] == {"login": "acme"} for b in seen)
    assert "organization(login: $login)" in seen[0]["query"]


def test_empty_settings_are_left_out() -> None:
    """``.env.example`` lists these settings empty: an empty value must not break the
    platform's start, nor count as configured (found in E14)."""
    empty = Settings.model_validate(
        {"github_app_id": "", "github_app_slug": " ", "github_app_private_key": "",
         "github_app_client_id": "", "oauth_jira_client_secret": "", "trello_api_key": ""}
    )  # fmt: skip
    assert empty.github_app_id is None
    assert empty.github_app_private_key is None
    assert empty.oauth_jira_client_secret is None
    assert not github_app.configured(empty)
