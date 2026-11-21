"""Signing in and out, signing up, the session and the own account: ``/api/v1/auth``.

A session is two tokens. The access token, a JWT valid for ACCESS_TOKEN_MINUTES, is answered in the
body and sent back as ``Authorization: Bearer``; the web app keeps it in memory only. The refresh
token is an HttpOnly cookie that no script can read and that only these routes receive:
``POST /auth/refresh`` trades it for a new access token and a new cookie (that is how a reload or a
new tab restores the session), and ``POST /auth/logout`` revokes it.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse

from app.core.config import settings
from app.core.deps import CurrentUser, DbSession
from app.core.ratelimit import rate_limit
from app.core.roles import DEFAULT_ROLE
from app.core.security import create_access_token, hash_password, verify_password
from app.db.base import utcnow
from app.modules.audit.service import client_of, record
from app.modules.auth import service as tokens
from app.modules.auth.schemas import (
    LoginIn,
    PasswordChange,
    ProfileUpdate,
    RegisterIn,
    SessionOut,
    SessionsRevoked,
    TokenOut,
)
from app.modules.users import service
from app.modules.users.models import User
from app.modules.users.schemas import UserOut

router = APIRouter(prefix="/auth", tags=["auth"])
# Password guessing and sign-up floods: a few attempts per client and minute (AUTH_RATE_*).
Limited = [Depends(rate_limit("auth"))]

# The refresh cookie: HttpOnly (no script reads it), SameSite=Strict (no other site's page sends
# it), Secure in production (COOKIE_SECURE), and sent to this router's routes only.
REFRESH_COOKIE = "__APP_SLUG__-refresh"
REFRESH_COOKIE_PATH = "/api/v1/auth"
# The routes the cookie authenticates also require this header: a page on another site cannot add
# it without the API's CORS approval, so it cannot spend or revoke the cookie (CSRF).
CSRF_HEADER = "X-Requested-With"
RefreshCookie = Annotated[str | None, Cookie(alias=REFRESH_COOKIE)]


def require_csrf_header(request: Request) -> None:
    if not request.headers.get(CSRF_HEADER):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=f"The {CSRF_HEADER} header is required"
        )


def _session(response: Response, user: User, refresh_token: str) -> TokenOut:
    """A session's answer: the access token in the body, the refresh token in the cookie."""
    response.set_cookie(
        REFRESH_COOKIE,
        refresh_token,
        max_age=settings.REFRESH_TOKEN_DAYS * 24 * 60 * 60,
        path=REFRESH_COOKIE_PATH,
        secure=settings.cookie_secure,
        httponly=True,
        samesite="strict",
    )
    return TokenOut(
        access_token=create_access_token(str(user.id), user.role),
        expires_in=settings.ACCESS_TOKEN_MINUTES * 60,
        user=UserOut.model_validate(user),
    )


def _forget_cookie(response: Response) -> None:
    response.delete_cookie(
        REFRESH_COOKIE,
        path=REFRESH_COOKIE_PATH,
        secure=settings.cookie_secure,
        httponly=True,
        samesite="strict",
    )


def _refused(status_code: int, detail: str) -> JSONResponse:
    """A refresh that failed: the cookie goes too, so the browser stops presenting it."""
    response = JSONResponse({"detail": detail}, status_code=status_code)
    _forget_cookie(response)
    return response


@router.post("/login", response_model=TokenOut, dependencies=Limited)
def login(body: LoginIn, db: DbSession, request: Request, response: Response) -> TokenOut:
    user = service.get_by_email(db, body.email)
    if user is None or not verify_password(body.password, user.password_hash):
        if user is not None:  # the account's own Activity shows attempts on it
            record(db, user, "auth.sign_in_failed", request=request)
            db.commit()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Wrong email or password")
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This account has been deactivated")
    user.last_login_at = utcnow()
    refresh_token = tokens.issue(db, user, client=client_of(request))
    record(db, user, "auth.signed_in", request=request)
    db.commit()
    db.refresh(user)
    return _session(response, user, refresh_token)


@router.post(
    "/register",
    response_model=TokenOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=Limited,
)
def register(body: RegisterIn, db: DbSession, request: Request, response: Response) -> TokenOut:
    if not settings.ALLOW_SIGNUP:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Sign-up is closed; ask an administrator"
        )
    try:
        user = service.create_user(
            db,
            email=body.email,
            full_name=body.full_name,
            password=body.password,
            role=DEFAULT_ROLE,
        )
    except service.EmailTaken:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="An account with this email exists"
        ) from None
    refresh_token = tokens.issue(db, user, client=client_of(request))
    record(db, user, "auth.signed_up", request=request)
    db.commit()
    return _session(response, user, refresh_token)


@router.post(
    "/refresh",
    response_model=TokenOut,
    # Counted apart from signing in: reloads and new tabs refresh, and must not use up its attempts.
    dependencies=[Depends(rate_limit("auth-refresh")), Depends(require_csrf_header)],
)
def refresh(
    db: DbSession, request: Request, response: Response, refresh_token: RefreshCookie = None
) -> TokenOut | JSONResponse:
    """A new access token for the refresh cookie, which is rotated: the cookie presented is spent
    and a new one set. A spent cookie presented again ends its whole session."""
    try:
        user, successor = tokens.rotate(db, refresh_token, client=client_of(request))
    except tokens.AccountDeactivated:
        return _refused(status.HTTP_403_FORBIDDEN, "This account has been deactivated")
    except tokens.RefreshRaced:
        # Another tab refreshed with this cookie first; the browser holds its successor now, so
        # the cookie is kept and the web app asks once more.
        return JSONResponse(
            {"detail": "The session was refreshed by another tab; try again"},
            status_code=status.HTTP_409_CONFLICT,
        )
    except tokens.RefreshRefused:
        return _refused(status.HTTP_401_UNAUTHORIZED, "The session has expired; sign in again")
    return _session(response, user, successor)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(require_csrf_header)])
def logout(db: DbSession, request: Request, refresh_token: RefreshCookie = None) -> Response:
    """Revoke the cookie's session and delete the cookie; done again, nothing changes. Not
    rate-limited: signing out must always work, and an unknown cookie changes nothing."""
    user_id = tokens.revoke(db, refresh_token)
    if user_id is not None:
        record(db, user_id, "auth.signed_out", request=request)
        db.commit()
    response = Response(status_code=status.HTTP_204_NO_CONTENT)
    _forget_cookie(response)
    return response


@router.get("/me", response_model=UserOut)
def me(user: CurrentUser) -> User:
    return user


@router.patch("/me", response_model=UserOut)
def update_me(body: ProfileUpdate, db: DbSession, user: CurrentUser) -> User:
    """The name only; the whole profile is ``PATCH /api/v1/account/profile``."""
    return service.update_user(db, user, full_name=body.full_name)


@router.post("/change-password", status_code=status.HTTP_204_NO_CONTENT, dependencies=Limited)
def change_password(
    body: PasswordChange,
    db: DbSession,
    user: CurrentUser,
    request: Request,
    refresh_token: RefreshCookie = None,
) -> Response:
    if not verify_password(body.current_password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="The current password is wrong")
    user.password_hash = hash_password(body.new_password)
    # The sessions opened with the old password end; this browser keeps its own (its cookie).
    ended = tokens.revoke_others(db, user, keep=refresh_token)
    record(db, user, "auth.password_changed", request=request, detail={"sessions_ended": ended})
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# Sessions live here, not under /account: only the /auth routes receive the refresh cookie, which
# tells which session is the asking browser's own. Signing in again elsewhere starts a new one; an
# ended session's access token stops working within ACCESS_TOKEN_MINUTES (it is never refreshed).


@router.get("/sessions", response_model=list[SessionOut])
def list_sessions(
    db: DbSession, user: CurrentUser, refresh_token: RefreshCookie = None
) -> list[tokens.OpenSession]:
    """The browsers signed in to this account, the most recently active first."""
    return tokens.sessions(db, user, refresh_token)


@router.post("/sessions/revoke-others", response_model=SessionsRevoked)
def revoke_other_sessions(
    db: DbSession, user: CurrentUser, request: Request, refresh_token: RefreshCookie = None
) -> SessionsRevoked:
    """Sign out everywhere else: every session but this browser's ends."""
    ended = tokens.revoke_others(db, user, keep=refresh_token)
    record(db, user, "auth.sessions_revoked", request=request, detail={"sessions_ended": ended})
    db.commit()
    return SessionsRevoked(revoked=ended)


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_session(
    session_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    request: Request,
    refresh_token: RefreshCookie = None,
) -> Response:
    """End one session (another browser); this browser's own ends with ``POST /auth/logout``."""
    current = next((s for s in tokens.sessions(db, user, refresh_token) if s.current), None)
    if current is not None and current.id == session_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="This is your current session; sign out instead"
        )
    if not tokens.revoke_session(db, user, session_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    record(db, user, "auth.session_revoked", request=request)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
