"""Request dependencies: DB session, request metadata, authentication, CSRF and Origin checks.

09 SC-03: session cookie ``__Host-aifp_session`` (HttpOnly, Secure, SameSite=Lax, Path=/).
09 SC-04: unsafe methods need a matching ``Origin``/``Referer``; cookie-authenticated ones also need
``X-CSRF-Token`` equal to the ``__Host-aifp_csrf`` cookie and to HMAC(secret, session id).
With ``AIFP_COOKIE_SECURE=false`` (local/ci over plain http) the ``__Host-`` prefix is dropped,
because browsers reject prefixed cookies without ``Secure``.

Personal API tokens (13 §1.2, SC-03) arrive only as ``Authorization: Bearer aifp_pat_…`` (never from
cookies or query strings). Bearer requests skip CSRF and Origin checks, a ``read`` token may only
use safe methods, and the token's grant is bound to the request's DB session
(:mod:`aifp.iam.grants`). Routes that manage the browser session itself depend on
:data:`SessionPrincipalDep`, which rejects bearer requests.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import timedelta
from ipaddress import ip_address
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import BackgroundTasks, Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.errors import ProblemCode, problem
from aifp.core.mailer import Email, Mailer, send_quietly
from aifp.core.ratelimit import TokenBucketLimiter
from aifp.core.security import csrf_matches, csrf_token
from aifp.core.settings import Settings
from aifp.iam import api_tokens
from aifp.iam.audit import RequestMeta
from aifp.iam.grants import bind_grant
from aifp.iam.policy import scope_allows_method
from aifp.iam.service import (
    IssuedSession,
    Principal,
    SessionPolicy,
    SessionPrincipal,
    resolve_session,
)

UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
CSRF_HEADER = "X-CSRF-Token"


def get_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


SettingsDep = Annotated[Settings, Depends(get_settings)]


async def get_db(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.sessionmaker() as session:
        yield session


DbDep = Annotated[AsyncSession, Depends(get_db)]


def _valid_ip(host: str | None) -> str | None:
    """Client address if it is an IP literal (inet columns reject names like 'testclient')."""
    if not host:
        return None
    try:
        return str(ip_address(host))
    except ValueError:
        return None


def request_meta(request: Request) -> RequestMeta:
    request_id = getattr(request.state, "request_id", None)
    return RequestMeta(
        ip=_valid_ip(request.client.host if request.client else None),
        user_agent=request.headers.get("user-agent"),
        request_id=request_id if isinstance(request_id, str) else None,
    )


MetaDep = Annotated[RequestMeta, Depends(request_meta)]


def session_policy(settings: SettingsDep) -> SessionPolicy:
    return SessionPolicy(
        idle_timeout=timedelta(minutes=settings.session_idle_timeout_min),
        absolute_timeout=timedelta(hours=settings.session_absolute_timeout_h),
    )


PolicyDep = Annotated[SessionPolicy, Depends(session_policy)]


def cookie_names(settings: Settings) -> tuple[str, str]:
    prefix = "__Host-" if settings.cookie_secure else ""
    return f"{prefix}aifp_session", f"{prefix}aifp_csrf"


def _secret(settings: Settings) -> str:
    assert settings.session_secret is not None  # enforced in create_app
    return settings.session_secret.get_secret_value()


def _origin_of(url: str) -> str | None:
    parts = urlsplit(url)
    if not parts.scheme or not parts.netloc:
        return None
    return f"{parts.scheme}://{parts.netloc}".lower()


def check_origin(request: Request, settings: SettingsDep) -> None:
    """SC-04: unsafe requests must originate from AIFP_APP_BASE_URL."""
    if request.method not in UNSAFE_METHODS:
        return
    expected = _origin_of(settings.app_base_url)
    origin = request.headers.get("origin")
    referer = request.headers.get("referer")
    presented = _origin_of(origin) if origin else (_origin_of(referer) if referer else None)
    if presented is None or presented != expected:
        raise problem(ProblemCode.CSRF_FAILED, 403, "Request origin is not allowed")


OriginDep = Annotated[None, Depends(check_origin)]


def bearer_credential(request: Request) -> str | None:
    """The bearer token from ``Authorization``, or None when the header is absent."""
    header = request.headers.get("authorization")
    if header is None:
        return None
    scheme, _, value = header.partition(" ")
    if scheme.lower() != "bearer" or not value.strip():
        raise problem(
            ProblemCode.UNAUTHENTICATED,
            401,
            "Send personal API tokens as 'Authorization: Bearer aifp_pat_…'",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return value.strip()


async def _token_principal(request: Request, db: AsyncSession, plain: str) -> Principal:
    async with db.begin():
        grant = await api_tokens.authenticate(db, plain, ip=request_meta(request).ip)
    if grant is None:
        raise problem(
            ProblemCode.UNAUTHENTICATED,
            401,
            "The API token is invalid, expired or revoked",
            headers={"WWW-Authenticate": 'Bearer error="invalid_token"'},
        )
    if not scope_allows_method(grant.scope, request.method):
        raise problem(
            ProblemCode.FORBIDDEN, 403, "This API token has the read scope and cannot change data"
        )
    bind_grant(db, grant)
    request.state.user_id = str(grant.user_id)
    request.state.api_token_id = str(grant.token_id)
    return Principal(user_id=grant.user_id, is_platform_admin=False, grant=grant)


async def current_principal(
    request: Request, db: DbDep, settings: SettingsDep, policy: PolicyDep
) -> Principal:
    """A browser session or a personal API token."""
    plain = bearer_credential(request)
    if plain is not None:
        return await _token_principal(request, db, plain)
    found = await _session_principal(request, db, settings, policy)
    return Principal(
        user_id=found.user_id,
        is_platform_admin=found.is_platform_admin,
        session_id=found.session_id,
    )


async def current_session_principal(
    request: Request, db: DbDep, settings: SettingsDep, policy: PolicyDep
) -> SessionPrincipal:
    """Browser session only: account, session and token management (13 §1.2)."""
    if "authorization" in request.headers:
        raise problem(
            ProblemCode.FORBIDDEN,
            403,
            "API tokens cannot be used on this endpoint. Sign in to the web app instead.",
        )
    return await _session_principal(request, db, settings, policy)


async def _session_principal(
    request: Request, db: AsyncSession, settings: Settings, policy: SessionPolicy
) -> SessionPrincipal:
    session_cookie, csrf_cookie = cookie_names(settings)
    raw = request.cookies.get(session_cookie)
    if not raw:
        raise problem(ProblemCode.UNAUTHENTICATED, 401)
    async with db.begin():
        principal = await resolve_session(db, raw, policy)
    if principal is None:
        raise problem(ProblemCode.UNAUTHENTICATED, 401)
    if request.method in UNSAFE_METHODS:
        check_origin(request, settings)
        header = request.headers.get(CSRF_HEADER)
        session_id = str(principal.session_id)
        if header != request.cookies.get(csrf_cookie) or not csrf_matches(
            _secret(settings), session_id, header
        ):
            raise problem(ProblemCode.CSRF_FAILED, 403, "Missing or invalid CSRF token")
    request.state.user_id = str(principal.user_id)
    return principal


PrincipalDep = Annotated[Principal, Depends(current_principal)]
SessionPrincipalDep = Annotated[SessionPrincipal, Depends(current_session_principal)]


def set_session_cookies(response: Response, settings: Settings, issued: IssuedSession) -> str:
    """Set the session and CSRF cookies; returns the CSRF token for the response body."""
    session_cookie, csrf_cookie = cookie_names(settings)
    token = csrf_token(_secret(settings), str(issued.session_id))
    max_age = settings.session_absolute_timeout_h * 3600
    common = {"secure": settings.cookie_secure, "samesite": "lax", "path": "/", "max_age": max_age}
    response.set_cookie(session_cookie, issued.raw_token, httponly=True, **common)  # type: ignore[arg-type]
    response.set_cookie(csrf_cookie, token, httponly=False, **common)  # type: ignore[arg-type]
    return token


def set_csrf_cookie(response: Response, settings: Settings, principal: SessionPrincipal) -> str:
    _, csrf_cookie = cookie_names(settings)
    token = csrf_token(_secret(settings), str(principal.session_id))
    response.set_cookie(
        csrf_cookie,
        token,
        httponly=False,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
        max_age=settings.session_absolute_timeout_h * 3600,
    )
    return token


def clear_session_cookies(response: Response, settings: Settings) -> None:
    for name in cookie_names(settings):
        response.delete_cookie(name, path="/", secure=settings.cookie_secure, samesite="lax")


def auth_rate_limit(request: Request) -> None:
    """13 §1.9: login/register/password endpoints, per client IP."""
    limiter: TokenBucketLimiter = request.app.state.auth_limiter
    key = request.client.host if request.client else "unknown"
    decision = limiter.hit(key)
    if not decision.allowed:
        raise problem(
            ProblemCode.RATE_LIMITED,
            429,
            "Too many requests. Try again later.",
            headers={"Retry-After": str(decision.retry_after_s)},
        )


RateLimitDep = Annotated[None, Depends(auth_rate_limit)]


def mailer_or_503(request: Request) -> Mailer:
    """The configured mailer; features that need email answer 503 when there is none."""
    mailer: Mailer | None = request.app.state.mailer
    if mailer is None:
        raise problem(
            ProblemCode.SERVICE_UNAVAILABLE,
            503,
            "Email delivery is not configured on this server (AIFP_MAIL_BACKEND)",
        )
    return mailer


MailerDep = Annotated[Mailer, Depends(mailer_or_503)]


def mail_allowed(request: Request, key: str) -> bool:
    """Per-recipient mail budget (5/hour) so links cannot be used to flood a mailbox."""
    limiter: TokenBucketLimiter = request.app.state.mail_limiter
    return limiter.hit(key).allowed


def send_later(background: BackgroundTasks, mailer: Mailer, email: Email) -> None:
    """Deliver after the response: timing and failures never reach the client."""
    background.add_task(send_quietly, mailer, email)


def send_detached(request: Request, mailer: Mailer, email: Email) -> None:
    """For routes that end in an error response (which skips BackgroundTasks)."""
    tasks: set[asyncio.Task[None]] = request.app.state.mail_tasks
    task = asyncio.get_running_loop().create_task(send_quietly(mailer, email))
    tasks.add(task)  # keep a reference until done
    task.add_done_callback(tasks.discard)
