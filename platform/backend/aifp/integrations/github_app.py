"""Installing the GitHub App (17 §6, E14): an organization's projects reached as the app, not
with a person's token.

1. The api sends the person to the app's installation page with a one-use state (the same
   states as the OAuth sign-in, :mod:`aifp.integrations.oauth`).
2. GitHub sends them back with the installation's id and, because the app requests user
   authorization during installation, a code.
3. The worker exchanges the code for the person's token and checks that the installation is
   one of theirs (``GET /user/installations``). Without that check, an installation id in a
   crafted callback could reach another organization's installation of the same app. Only
   then does it mint an installation token.
4. An installation token lasts an hour: it is minted again, with a JWT signed by the app's
   private key, which only the worker has.
"""

from __future__ import annotations

import base64
import json
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from aifp.core.netguard import Resolver, system_resolver
from aifp.core.provider_http import Http, ProviderError
from aifp.core.settings import Settings
from aifp.integrations.oauth import OAuthError

API = "https://api.github.com"
INSTALL_RETURN_PATH = "/api/v1/integrations/github-app/callback"


@dataclass(frozen=True, slots=True)
class Installation:
    id: int
    owner: str
    owner_kind: str  # Organization | User
    token: str
    expires_at: datetime | None


def configured(settings: Settings) -> bool:
    """The api can send people to the app: it has the app's slug and its client id."""
    return bool((settings.github_app_slug or "").strip() and settings.github_app_client_id)


def install_url(settings: Settings, state: str) -> str:
    slug = (settings.github_app_slug or "").strip()
    return f"https://github.com/apps/{slug}/installations/new?state={state}"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def app_jwt(app_id: int | str, private_key_pem: str, *, now: float | None = None) -> str:
    """The app's JWT (RS256), valid ten minutes from a minute ago (GitHub allows clock skew)."""
    issued = int(now if now is not None else time.time()) - 60
    header = _b64(json.dumps({"alg": "RS256", "typ": "JWT"}, separators=(",", ":")).encode())
    claims = {"iat": issued, "exp": issued + 600, "iss": str(app_id)}
    payload = _b64(json.dumps(claims, separators=(",", ":")).encode())
    key = serialization.load_pem_private_key(private_key_pem.encode(), password=None)
    if not isinstance(key, rsa.RSAPrivateKey):
        msg = "the GitHub App's private key is not an RSA key"
        raise OAuthError(msg)
    signature = key.sign(f"{header}.{payload}".encode(), padding.PKCS1v15(), hashes.SHA256())
    return f"{header}.{payload}.{_b64(signature)}"


def _app_secrets(settings: Settings) -> tuple[str, str]:
    app_id = settings.github_app_id
    key = settings.github_app_private_key
    if not app_id or key is None:
        msg = "this worker has no GitHub App id or private key"
        raise OAuthError(msg)
    return str(app_id), key.get_secret_value()


def _http(base: str, token: str | None, transport: Any, resolver: Resolver) -> Http:
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return Http(base, headers, transport=transport, resolver=resolver)


async def user_owns(
    settings: Settings,
    code: str,
    installation_id: int,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    resolver: Resolver = system_resolver,
) -> None:
    """Exchange the installation's code for the person's token and check the installation is
    theirs; raise :class:`OAuthError` otherwise."""
    secret = settings.github_app_client_secret
    if not settings.github_app_client_id or secret is None:
        msg = "this worker has no GitHub App client id or secret"
        raise OAuthError(msg)
    login = Http("https://github.com", {"Accept": "application/json"}, transport=transport,
                 resolver=resolver)  # fmt: skip
    try:
        answer = await login.call(
            "POST",
            "login/oauth/access_token",
            form_body={"client_id": settings.github_app_client_id,
                       "client_secret": secret.get_secret_value(), "code": code},
        ) or {}  # fmt: skip
    except ProviderError as exc:
        raise OAuthError(exc.message, retryable=exc.retryable) from None
    person = answer.get("access_token") if isinstance(answer, dict) else None
    if not person:
        raise OAuthError("GitHub did not accept the installation's sign-in: install again",
                         revoked=True)  # fmt: skip
    api = _http(API, str(person), transport, resolver)
    try:
        listed = await api.call("GET", "user/installations", params={"per_page": 100}) or {}
    except ProviderError as exc:
        raise OAuthError(exc.message, retryable=exc.retryable) from None
    ids = {int(i["id"]) for i in listed.get("installations") or [] if isinstance(i, dict)}
    if installation_id not in ids:
        raise OAuthError("that installation is not one of yours: install the app again")


async def mint(
    settings: Settings,
    installation_id: int,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    resolver: Resolver = system_resolver,
) -> Installation:
    """An installation token for the app's installation, with who it belongs to."""
    app_id, key = _app_secrets(settings)
    api = _http(API, app_jwt(app_id, key), transport, resolver)
    try:
        about = await api.call("GET", f"app/installations/{int(installation_id)}") or {}
        made = await api.call("POST", f"app/installations/{int(installation_id)}/access_tokens")
    except ProviderError as exc:
        if exc.status in {401, 403, 404}:
            raise OAuthError(
                "GitHub no longer has that installation: install the app again", revoked=True
            ) from None
        raise OAuthError(exc.message, retryable=exc.retryable) from None
    account = about.get("account") or {}
    token = (made or {}).get("token")
    if not token or not account.get("login"):
        raise OAuthError("GitHub did not give an installation token")
    expires = (made or {}).get("expires_at")
    return Installation(
        id=int(installation_id),
        owner=str(account["login"]),
        owner_kind=str(account.get("type") or "Organization"),
        token=str(token),
        expires_at=datetime.fromisoformat(str(expires).replace("Z", "+00:00")) if expires else None,
    )
