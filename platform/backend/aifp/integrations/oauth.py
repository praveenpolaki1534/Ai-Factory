"""Signing in to a project-management tool with OAuth 2 (17 §6, E7).

The authorization-code flow with PKCE (S256) and a one-use state:

1. The api builds the tool's consent URL (:func:`authorize_url`) for an app the organization
   registered, whose client id is in the settings.
2. The tool sends the person back with a code, which the api seals at once.
3. The worker exchanges the code (:func:`exchange`) with the client secret, which only the
   worker has, and keeps the access token and the refresh token sealed.
4. It refreshes them before they expire (:func:`refresh`).

Jira Cloud's tokens reach its API at ``api.atlassian.com/ex/jira/<cloud id>``: the site the
person chose is found among the token's accessible resources (:func:`jira_site`).

Trello has no OAuth 2 app: its sign-in page (:func:`trello_authorize_url`) hands a token for the
platform's API key to the browser, which connects it like a pasted token.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx

from aifp.core.netguard import Resolver, system_resolver
from aifp.core.provider_http import Http, ProviderError
from aifp.core.settings import Settings

CALLBACK_PATH = "/api/v1/integrations/oauth/callback"
TRELLO_RETURN_PATH = "/settings/integrations/trello"
STATE_TTL = timedelta(minutes=10)
# Refresh a token this long before it expires, so a call never starts with one about to lapse.
REFRESH_MARGIN = timedelta(minutes=2)


@dataclass(frozen=True, slots=True)
class App:
    provider: str
    authorize: str
    token: str
    scopes: str
    form: bool  # the token endpoint takes a form, else JSON
    extra: tuple[tuple[str, str], ...] = ()
    # The client id and secret go in an HTTP Basic header instead of the form (Figma).
    basic: bool = False
    # Refresh tokens go to this endpoint instead of the token endpoint (Figma).
    refresh: str | None = None


APPS: dict[str, App] = {
    "jira": App(
        "jira",
        "https://auth.atlassian.com/authorize",
        "https://auth.atlassian.com/oauth/token",
        # manage:jira-webhook: the dynamic webhook E12 registers for a signed-in Jira (Atlassian
        # requires it of OAuth apps; found checking the setup against Atlassian's reference).
        "read:jira-work write:jira-work read:jira-user manage:jira-webhook offline_access",
        form=False,
        extra=(("audience", "api.atlassian.com"), ("prompt", "consent")),
    ),
    "azure_devops": App(
        "azure_devops",
        "https://login.microsoftonline.com/organizations/oauth2/v2.0/authorize",
        "https://login.microsoftonline.com/organizations/oauth2/v2.0/token",
        # Azure DevOps' resource id, and a refresh token.
        "499b84ac-1321-427f-aa17-267ca6975798/.default offline_access",
        form=True,
    ),
    "linear": App(
        "linear",
        "https://linear.app/oauth/authorize",
        "https://api.linear.app/oauth/token",
        "read,write",
        form=True,
        extra=(("prompt", "consent"),),
    ),
    "github_projects": App(
        "github_projects",
        "https://github.com/login/oauth/authorize",
        "https://github.com/login/oauth/access_token",
        # admin:org_hook: only organization webhooks, which E12 registers for project items. Linear
        # gets no such scope: its webhooks need `admin`, every admin endpoint, so a workspace
        # administrator's key registers them, or the manual URL is used.
        "project repo read:org admin:org_hook",
        form=True,
    ),
    # Figma: not a work-item tool. Its sign-in lets the agents that build screens open the
    # Figma designs a project names as its references (design.view). PKCE S256 is supported;
    # the client authenticates with Basic auth, and refreshing has its own endpoint.
    "figma": App(
        "figma",
        "https://www.figma.com/oauth",
        "https://api.figma.com/v1/oauth/token",
        "file_content:read,current_user:read",
        form=True,
        basic=True,
        refresh="https://api.figma.com/v1/oauth/refresh",
    ),
}
ACCESSIBLE_RESOURCES = "https://api.atlassian.com/oauth/token/accessible-resources"


class OAuthError(Exception):
    """A sign-in step that failed; ``message`` is safe to show and store. ``revoked``: the
    grant itself is gone (the person must sign in again)."""

    def __init__(self, message: str, *, revoked: bool = False, retryable: bool = False) -> None:
        super().__init__(message)
        self.message = message
        self.revoked = revoked
        self.retryable = retryable


@dataclass(frozen=True, slots=True)
class Tokens:
    access: str
    refresh: str | None
    expires_at: datetime | None


def client_id(settings: Settings, provider: str) -> str | None:
    value = getattr(settings, f"oauth_{_setting(provider)}_client_id", None)
    return str(value).strip() or None if value else None


def client_secret(settings: Settings, provider: str) -> str | None:
    value = getattr(settings, f"oauth_{_setting(provider)}_client_secret", None)
    return value.get_secret_value() if value is not None else None


def _setting(provider: str) -> str:
    return "github" if provider == "github_projects" else provider


def configured(settings: Settings) -> list[str]:
    """The tools this platform can sign in to with OAuth (their app's client id is set)."""
    return [p for p in APPS if client_id(settings, p)]


def redirect_uri(settings: Settings) -> str:
    return settings.app_base_url.rstrip("/") + CALLBACK_PATH


def new_state() -> tuple[str, bytes]:
    """A state's secret part for the URL and the hash stored for it."""
    token = secrets.token_urlsafe(32)
    return token, state_hash(token)


def state_hash(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def new_verifier() -> str:
    return secrets.token_urlsafe(64)[:96]


def challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def authorize_url(provider: str, *, client: str, redirect: str, state: str, verifier: str) -> str:
    app = APPS[provider]
    query = {
        "client_id": client,
        "redirect_uri": redirect,
        "response_type": "code",
        "scope": app.scopes,
        "state": state,
        "code_challenge": challenge(verifier),
        "code_challenge_method": "S256",
        **dict(app.extra),
    }
    return f"{app.authorize}?{urlencode(query)}"


def trello_authorize_url(settings: Settings) -> str | None:
    key = (settings.trello_api_key or "").strip()
    if not key:
        return None
    query = {
        "expiration": "never",
        "name": "AI Factory",
        "scope": "read,write",
        "response_type": "token",
        "key": key,
        "callback_method": "fragment",
        "return_url": settings.app_base_url.rstrip("/") + TRELLO_RETURN_PATH,
    }
    return f"https://trello.com/1/authorize?{urlencode(query)}"


def _origin(url: str) -> tuple[str, str]:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}", parts.path


async def _token_call(
    app: App,
    fields: dict[str, str],
    *,
    transport: httpx.AsyncBaseTransport | None,
    resolver: Resolver,
) -> Tokens:
    url = app.refresh if fields.get("grant_type") == "refresh_token" and app.refresh else app.token
    origin, path = _origin(url)
    headers: dict[str, str] = {}
    if app.basic:
        pair = f"{fields.pop('client_id')}:{fields.pop('client_secret')}".encode()
        headers["Authorization"] = "Basic " + base64.b64encode(pair).decode("ascii")
        if app.refresh and url == app.refresh:
            fields = {"refresh_token": fields["refresh_token"]}
    http = Http(origin, headers, transport=transport, resolver=resolver)
    try:
        answer = await (
            http.call("POST", path, form_body=fields)
            if app.form
            else http.call("POST", path, json_body=fields)
        )
    except ProviderError as exc:
        # Token endpoints answer 400 or 401 for a code or refresh token that is no longer good.
        if exc.status in {400, 401}:
            raise OAuthError(
                "the tool did not accept the sign-in: sign in again", revoked=True
            ) from None
        raise OAuthError(exc.message, retryable=exc.retryable) from None
    if not isinstance(answer, dict):
        raise OAuthError("the tool's token answer is not JSON")
    if answer.get("error"):  # GitHub answers errors with 200
        revoked = answer["error"] in {"bad_verification_code", "invalid_grant", "bad_refresh_token"}
        raise OAuthError(
            "the tool did not accept the sign-in: sign in again"
            if revoked
            else f"the tool refused the sign-in ({str(answer['error'])[:60]})",
            revoked=revoked,
        )
    access = answer.get("access_token")
    if not isinstance(access, str) or not access:
        raise OAuthError("the tool's answer has no access token")
    expires = answer.get("expires_in")
    return Tokens(
        access=access,
        refresh=answer.get("refresh_token")
        if isinstance(answer.get("refresh_token"), str)
        else None,
        expires_at=(
            datetime.now(UTC) + timedelta(seconds=int(expires))
            if isinstance(expires, int | float) and expires > 0
            else None
        ),
    )


async def exchange(
    provider: str,
    *,
    client: str,
    secret: str,
    code: str,
    verifier: str,
    redirect: str,
    transport: httpx.AsyncBaseTransport | None = None,
    resolver: Resolver = system_resolver,
) -> Tokens:
    fields = {
        "grant_type": "authorization_code",
        "client_id": client,
        "client_secret": secret,
        "code": code,
        "redirect_uri": redirect,
        "code_verifier": verifier,
    }
    return await _token_call(APPS[provider], fields, transport=transport, resolver=resolver)


async def refresh(
    provider: str,
    *,
    client: str,
    secret: str,
    refresh_token: str,
    transport: httpx.AsyncBaseTransport | None = None,
    resolver: Resolver = system_resolver,
) -> Tokens:
    app = APPS[provider]
    fields = {
        "grant_type": "refresh_token",
        "client_id": client,
        "client_secret": secret,
        "refresh_token": refresh_token,
    }
    if provider == "azure_devops":
        fields["scope"] = app.scopes
    tokens = await _token_call(app, fields, transport=transport, resolver=resolver)
    # A tool that does not rotate refresh tokens keeps the one it had.
    return Tokens(tokens.access, tokens.refresh or refresh_token, tokens.expires_at)


async def jira_site(
    access: str,
    wanted: str | None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    resolver: Resolver = system_resolver,
) -> tuple[str, str]:
    """The Jira site a token reaches, as ``(site URL, API base URL)``: the one the person named,
    else the first."""
    origin, path = _origin(ACCESSIBLE_RESOURCES)
    http = Http(origin, {"Authorization": f"Bearer {access}"}, transport=transport,
                resolver=resolver)  # fmt: skip
    try:
        sites: Any = await http.call("GET", path)
    except ProviderError as exc:
        raise OAuthError(exc.message, retryable=exc.retryable) from None
    found = [s for s in sites or [] if isinstance(s, dict) and s.get("id") and s.get("url")]
    if not found:
        raise OAuthError("the sign-in reaches no Jira site")
    host = urlsplit(wanted).hostname if wanted else None
    chosen = next((s for s in found if urlsplit(str(s["url"])).hostname == host), None)
    if host and chosen is None:
        raise OAuthError(f"the sign-in does not reach {host}")
    site = chosen or found[0]
    return str(site["url"]).rstrip("/"), f"https://api.atlassian.com/ex/jira/{site['id']}"
