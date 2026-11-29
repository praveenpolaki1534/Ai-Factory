"""Signing in to a remote MCP server with OAuth (MCP authorization, 2025-06-18; P10 slice 27).

A plugin's MCP server that answers ``401`` asks for sign-in. The steps, each request through the
platform's outbound rules (:class:`aifp.core.provider_http.Http`: https, public addresses,
pinned connections, no redirects):

1. :func:`server_auth`: the server's protected resource metadata (RFC 9728), at the
   ``resource_metadata`` URL of its ``WWW-Authenticate`` challenge or its well-known path, names
   its authorization server; that server's metadata (RFC 8414, or OpenID discovery) gives the
   authorization, token and registration endpoints. A server without resource metadata (the
   2025-03-26 revision) is its own authorization server.
2. :func:`register`: dynamic client registration (RFC 7591) as a public client, when the server
   offers it; otherwise the organization registers an app with the service and gives its client
   id (and secret).
3. :func:`authorize_url`: the authorization code flow with PKCE (S256), a one-use state and the
   ``resource`` parameter (RFC 8707) naming the MCP server, so the token is for it only.
4. :func:`exchange` and :func:`refresh` (the worker's): the code, and later the refresh token,
   for tokens.

The state, the PKCE verifier and the sealing follow the platform's other sign-ins
(:mod:`aifp.integrations.oauth`): the api never reads a code, a secret or a token back.
"""

from __future__ import annotations

import base64
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx

from aifp.core.netguard import Resolver, system_resolver
from aifp.core.provider_http import Http, ProviderError
from aifp.core.settings import Settings
from aifp.integrations.oauth import challenge as pkce_challenge

CALLBACK_PATH = "/api/v1/plugins/oauth/callback"
RETURN_PATH = "/settings/plugins/oauth"  # where the person lands; the wizard follows the sign-in
STATE_TTL = timedelta(minutes=10)
# Refresh a token this long before it expires, so a call never starts with one about to lapse.
REFRESH_MARGIN = timedelta(minutes=2)
CLIENT_NAME = "AI Factory"
_PARAM = re.compile(r'(\w+)="([^"]*)"')


class SignInError(Exception):
    """A sign-in step that failed. ``message`` is safe to show and store; ``reason`` names the
    step (``metadata``, ``client_required``, ``registration``, ``token``); ``revoked``: the grant
    is gone and the person must sign in again; ``retryable``: trying later may help."""

    def __init__(
        self, message: str, reason: str, *, revoked: bool = False, retryable: bool = False
    ) -> None:
        super().__init__(message)
        self.message = message
        self.reason = reason
        self.revoked = revoked
        self.retryable = retryable


@dataclass(frozen=True, slots=True)
class ServerAuth:
    """Where and how a server's tokens are obtained."""

    resource: str
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    registration_endpoint: str | None
    scopes: tuple[str, ...]
    token_auth_methods: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Tokens:
    access: str
    refresh: str | None
    expires_at: datetime | None
    scope: str | None


@dataclass(frozen=True, slots=True)
class Network:
    """How the sign-in reaches outside servers; tests replace the network and the resolver."""

    transport: httpx.AsyncBaseTransport | None = None
    resolver: Resolver = system_resolver
    allow_private: bool = False


def redirect_uri(settings: Settings) -> str:
    return settings.app_base_url.rstrip("/") + CALLBACK_PATH


def challenge_params(challenge: str | None) -> dict[str, str]:
    """The parameters of a ``WWW-Authenticate: Bearer`` challenge (``resource_metadata``,
    ``scope``, ...)."""
    return {k.lower(): v for k, v in _PARAM.findall(challenge or "")}


def _split(url: str) -> tuple[str, str]:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}", parts.path


async def _get_json(url: str, net: Network) -> dict[str, Any] | None:
    """A metadata document, or None when there is none at ``url`` (any refusal)."""
    origin, path = _split(url)
    http = Http(origin, {}, transport=net.transport, resolver=net.resolver,
                allow_private=net.allow_private)  # fmt: skip
    try:
        answer = await http.call("GET", path)
    except ProviderError as exc:
        if exc.retryable:
            raise SignInError(
                "The server's sign-in details could not be read; try again", "metadata",
                retryable=True,
            ) from None  # fmt: skip
        return None
    return answer if isinstance(answer, dict) else None


def _well_known(url: str, name: str) -> list[str]:
    """RFC 8414 §3.1 / RFC 9728 §3.1: the well-known name inserted before the URL's path, then
    at the origin."""
    origin, path = _split(url)
    path = path.rstrip("/")
    found = [f"{origin}/.well-known/{name}{path}"] if path else []
    return [*found, f"{origin}/.well-known/{name}"]


async def server_auth(
    server_url: str, challenge: str | None, net: Network | None = None
) -> ServerAuth:
    """Find how ``server_url`` (an MCP server that asked for sign-in) issues tokens."""
    net = net or Network()
    params = challenge_params(challenge)
    resource_meta: dict[str, Any] | None = None
    candidates = [params["resource_metadata"]] if params.get("resource_metadata") else []
    for url in [*candidates, *_well_known(server_url, "oauth-protected-resource")]:
        resource_meta = await _get_json(url, net)
        if resource_meta is not None and resource_meta.get("authorization_servers"):
            break
        resource_meta = None
    if resource_meta is not None:
        servers = resource_meta["authorization_servers"]
        issuer = str(servers[0]) if isinstance(servers, list) and servers else ""
        resource = str(resource_meta.get("resource") or server_url)
    else:  # the 2025-03-26 revision: the server is its own authorization server
        issuer, resource = _split(server_url)[0], server_url
    if not issuer.startswith(("https://", "http://")):
        raise SignInError("The server names no authorization server", "metadata")
    issuer_meta: dict[str, Any] | None = None
    for url in [
        *_well_known(issuer, "oauth-authorization-server"),
        *_well_known(issuer, "openid-configuration"),
        issuer.rstrip("/") + "/.well-known/openid-configuration",
    ]:
        issuer_meta = await _get_json(url, net)
        if (
            issuer_meta is not None
            and issuer_meta.get("authorization_endpoint")
            and (issuer_meta.get("token_endpoint"))
        ):
            break
        issuer_meta = None
    if issuer_meta is None:
        raise SignInError(
            "This server does not publish how to sign in to it (no OAuth metadata)", "metadata"
        )
    methods = issuer_meta.get("code_challenge_methods_supported")
    if isinstance(methods, list) and "S256" not in methods:
        raise SignInError("The server's sign-in does not support PKCE (S256)", "metadata")
    scopes = resource_meta.get("scopes_supported") if resource_meta else None
    scopes = scopes or issuer_meta.get("scopes_supported") or []
    auth_methods = issuer_meta.get("token_endpoint_auth_methods_supported") or []
    return ServerAuth(
        resource=resource,
        issuer=issuer,
        authorization_endpoint=str(issuer_meta["authorization_endpoint"]),
        token_endpoint=str(issuer_meta["token_endpoint"]),
        registration_endpoint=(
            str(issuer_meta["registration_endpoint"])
            if issuer_meta.get("registration_endpoint")
            else None
        ),
        scopes=tuple(str(s) for s in scopes if isinstance(s, str)),
        token_auth_methods=tuple(str(m) for m in auth_methods if isinstance(m, str)),
    )


async def register(
    auth: ServerAuth, redirect: str, net: Network | None = None
) -> tuple[str, str | None]:
    """A client of the server's authorization server, by dynamic registration (RFC 7591):
    its id and, if the server issued one, its secret."""
    net = net or Network()
    if auth.registration_endpoint is None:
        raise SignInError(
            "This service needs an OAuth app registered with it: enter the app's client ID "
            f"(its redirect URL is {redirect})",
            "client_required",
        )
    origin, path = _split(auth.registration_endpoint)
    http = Http(origin, {}, transport=net.transport, resolver=net.resolver,
                allow_private=net.allow_private)  # fmt: skip
    try:
        answer = await http.call(
            "POST",
            path,
            json_body={
                "client_name": CLIENT_NAME,
                "redirect_uris": [redirect],
                "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"],
                "token_endpoint_auth_method": "none",
            },
        )
    except ProviderError as exc:
        if exc.status == 403:
            # Figma's MCP server, for one, registers only the clients it approved.
            raise SignInError(
                "The service lets only the apps it approved sign in to its MCP server, so this "
                "platform cannot register (403). Use the service's own sign-in if the platform "
                "offers one (Figma: Settings, Integrations)",
                "registration",
            ) from None
        raise SignInError(
            f"The service refused to register this platform as a client ({exc.message})",
            "registration",
            retryable=exc.retryable,
        ) from None
    client = answer.get("client_id") if isinstance(answer, dict) else None
    if not isinstance(client, str) or not client:
        raise SignInError("The service's registration answer has no client id", "registration")
    secret = answer.get("client_secret") if isinstance(answer, dict) else None
    return client, secret if isinstance(secret, str) and secret else None


def authorize_url(
    auth: ServerAuth,
    *,
    client_id: str,
    redirect: str,
    state: str,
    verifier: str,
    scope: str | None,
) -> str:
    query = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": redirect,
        "state": state,
        "code_challenge": pkce_challenge(verifier),
        "code_challenge_method": "S256",
        "resource": auth.resource,
    }
    if scope:
        query["scope"] = scope
    separator = "&" if "?" in auth.authorization_endpoint else "?"
    return f"{auth.authorization_endpoint}{separator}{urlencode(query)}"


async def _token_call(
    token_endpoint: str,
    fields: dict[str, str],
    *,
    client_id: str,
    client_secret: str | None,
    basic: bool,
    net: Network,
) -> Tokens:
    origin, path = _split(token_endpoint)
    headers: dict[str, str] = {}
    body = {**fields, "client_id": client_id}
    if client_secret is not None:
        if basic:
            pair = f"{client_id}:{client_secret}".encode()
            headers["Authorization"] = "Basic " + base64.b64encode(pair).decode()
        else:
            body["client_secret"] = client_secret
    http = Http(origin, headers, transport=net.transport, resolver=net.resolver,
                allow_private=net.allow_private)  # fmt: skip
    try:
        answer = await http.call("POST", path, form_body=body)
    except ProviderError as exc:
        # A code or refresh token that is no longer good is answered with 400 or 401.
        if exc.status in {400, 401}:
            raise SignInError(
                "The service did not accept the sign-in: sign in again", "token", revoked=True
            ) from None
        raise SignInError(exc.message, "token", retryable=exc.retryable) from None
    if not isinstance(answer, dict):
        raise SignInError("The service's token answer is not JSON", "token")
    access = answer.get("access_token")
    if not isinstance(access, str) or not access:
        raise SignInError("The service's token answer has no access token", "token")
    kind = str(answer.get("token_type") or "bearer").lower()
    if kind != "bearer":
        raise SignInError(f"The service issued a {kind} token, not a bearer token", "token")
    expires = answer.get("expires_in")
    refresh = answer.get("refresh_token")
    scope = answer.get("scope")
    return Tokens(
        access=access,
        refresh=refresh if isinstance(refresh, str) and refresh else None,
        expires_at=(
            datetime.now(UTC) + timedelta(seconds=int(expires))
            if isinstance(expires, int | float) and expires > 0
            else None
        ),
        scope=scope if isinstance(scope, str) else None,
    )


def client_auth(auth: ServerAuth, client_secret: str | None) -> str:
    """How the client proves itself at the token endpoint: ``none`` (a public client), ``post``
    (the secret in the form) or ``basic`` (HTTP Basic, where the server takes no other way)."""
    if client_secret is None:
        return "none"
    methods = auth.token_auth_methods
    return (
        "basic"
        if "client_secret_basic" in methods and "client_secret_post" not in methods
        else "post"
    )


async def exchange(
    token_endpoint: str,
    *,
    client_id: str,
    client_secret: str | None,
    code: str,
    verifier: str,
    redirect: str,
    resource: str,
    basic: bool = False,
    net: Network | None = None,
) -> Tokens:
    fields = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect,
        "code_verifier": verifier,
        "resource": resource,
    }
    return await _token_call(
        token_endpoint, fields, client_id=client_id, client_secret=client_secret,
        basic=basic, net=net or Network(),
    )  # fmt: skip


async def refresh(
    token_endpoint: str,
    *,
    client_id: str,
    client_secret: str | None,
    refresh_token: str,
    resource: str,
    basic: bool = False,
    net: Network | None = None,
) -> Tokens:
    fields = {"grant_type": "refresh_token", "refresh_token": refresh_token, "resource": resource}
    return await _token_call(
        token_endpoint, fields, client_id=client_id, client_secret=client_secret,
        basic=basic, net=net or Network(),
    )  # fmt: skip
