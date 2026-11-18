"""The session: a short-lived access token in the body, and a refresh token in an HttpOnly cookie
that is rotated at every use, with reuse detection."""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import Settings, settings
from app.core.security import decode_access_token, hash_refresh_token
from app.db.base import utcnow
from app.modules.auth.models import RefreshToken
from app.modules.auth.router import CSRF_HEADER, REFRESH_COOKIE, REFRESH_COOKIE_PATH
from app.modules.auth.service import REUSE_GRACE
from app.modules.users.models import User
from tests.conftest import PASSWORD

API = "/api/v1/auth"
CSRF = {CSRF_HEADER: "XMLHttpRequest"}
MakeUser = Callable[..., User]


def sign_in(client: TestClient, user: User) -> httpx.Response:
    response = client.post(f"{API}/login", json={"email": user.email, "password": PASSWORD})
    assert response.status_code == 200, response.text
    return response


def cookie_of(response: httpx.Response) -> str:
    """The refresh token a response set."""
    token = response.cookies.get(REFRESH_COOKIE)
    assert token, response.headers.get_list("set-cookie")
    return token


def flags_of(response: httpx.Response) -> set[str]:
    """The attributes of the refresh cookie a response set (or deleted), lowercased."""
    [header] = response.headers.get_list("set-cookie")
    name, *attributes = (part.strip() for part in header.split(";"))
    assert name.startswith(f"{REFRESH_COOKIE}="), header
    return {attribute.lower() for attribute in attributes}


def present(client: TestClient, token: str | None) -> None:
    """Make ``token`` the only cookie the client sends, as a browser holding it would."""
    client.cookies.clear()
    if token is not None:
        client.cookies.set(REFRESH_COOKIE, token)


def refresh(client: TestClient, token: str | None, *, csrf: bool = True) -> httpx.Response:
    present(client, token)
    return client.post(f"{API}/refresh", headers=CSRF if csrf else {})


def test_signing_in_sets_an_httponly_strict_cookie_for_the_auth_routes(
    client: TestClient, make_user: MakeUser, db: Session
) -> None:
    response = sign_in(client, make_user())
    body = response.json()
    assert set(body) == {"access_token", "token_type", "expires_in", "user"}  # no refresh token
    assert body["expires_in"] == settings.ACCESS_TOKEN_MINUTES * 60
    claims = decode_access_token(body["access_token"])
    assert claims["exp"] - claims["iat"] == settings.ACCESS_TOKEN_MINUTES * 60

    flags = flags_of(response)
    assert {"httponly", "samesite=strict", f"path={REFRESH_COOKIE_PATH}"} <= flags
    assert f"max-age={settings.REFRESH_TOKEN_DAYS * 24 * 60 * 60}" in flags
    assert ("secure" in flags) is settings.cookie_secure
    # The database keeps the token's hash, never the token.
    token = cookie_of(response)
    assert db.scalars(select(RefreshToken.token_hash)).all() == [hash_refresh_token(token)]


def test_the_cookie_is_secure_in_production(
    client: TestClient, make_user: MakeUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "COOKIE_SECURE", True)
    assert "secure" in flags_of(sign_in(client, make_user()))
    strong = "x" * 48
    assert Settings(ENVIRONMENT="production", SECRET_KEY=strong, COOKIE_SECURE=None).cookie_secure
    assert not Settings(ENVIRONMENT="development", COOKIE_SECURE=None).cookie_secure
    # Off on purpose: a deployment without HTTPS (the cookie would never come back otherwise).
    assert not Settings(ENVIRONMENT="production", SECRET_KEY=strong, COOKIE_SECURE=False).cookie_secure


def test_a_refresh_rotates_the_cookie_and_the_spent_one_is_refused(
    client: TestClient, make_user: MakeUser
) -> None:
    first = cookie_of(sign_in(client, make_user()))
    renewed = refresh(client, first)
    assert renewed.status_code == 200, renewed.text
    second = cookie_of(renewed)
    assert second != first
    assert {"httponly", "samesite=strict", f"path={REFRESH_COOKIE_PATH}"} <= flags_of(renewed)
    bearer = {"Authorization": f"Bearer {renewed.json()['access_token']}"}
    assert client.get(f"{API}/me", headers=bearer).status_code == 200
    third = refresh(client, second)
    assert third.status_code == 200, third.text

    # Moments later the spent cookie is a sibling tab that lost the race: "try again", no token.
    raced = refresh(client, first)
    assert raced.status_code == 409
    assert "access_token" not in raced.json()
    assert raced.headers.get_list("set-cookie") == []  # the browser keeps its newer cookie


def age(db: Session, token: str, by: timedelta) -> None:
    """Move a spent token's spending back in time."""
    db.execute(
        update(RefreshToken)
        .where(RefreshToken.token_hash == hash_refresh_token(token))
        .values(revoked_at=utcnow() - by)
    )
    db.commit()


def test_a_spent_cookie_presented_again_revokes_its_whole_session(
    client: TestClient, make_user: MakeUser, db: Session
) -> None:
    user = make_user()
    stolen = cookie_of(sign_in(client, user))
    latest = cookie_of(refresh(client, stolen))  # the person's browser rotates it
    age(db, stolen, REUSE_GRACE + timedelta(seconds=1))
    spent = refresh(client, stolen)  # the copy comes back after the race window
    assert spent.status_code == 401
    assert "max-age=0" in flags_of(spent)  # the browser drops the cookie
    assert refresh(client, latest).status_code == 401  # and the session is over for everyone
    assert db.scalars(select(RefreshToken).where(RefreshToken.revoked_at.is_(None))).all() == []
    # Signing in again starts a new session.
    assert refresh(client, cookie_of(sign_in(client, user))).status_code == 200


def test_a_revoked_session_is_not_a_race(
    client: TestClient, make_user: MakeUser, db: Session
) -> None:
    """Within the race window, a token whose whole family was revoked (signed out) is refused."""
    first = cookie_of(sign_in(client, make_user()))
    second = cookie_of(refresh(client, first))
    present(client, second)
    assert client.post(f"{API}/logout", headers=CSRF).status_code == 204
    assert refresh(client, first).status_code == 401


def test_signing_out_revokes_the_session_and_deletes_the_cookie(
    client: TestClient, make_user: MakeUser
) -> None:
    token = cookie_of(sign_in(client, make_user()))
    present(client, token)
    signed_out = client.post(f"{API}/logout", headers=CSRF)
    assert signed_out.status_code == 204
    assert {"max-age=0", f"path={REFRESH_COOKIE_PATH}"} <= flags_of(signed_out)
    assert refresh(client, token).status_code == 401
    # Again, or without a cookie: nothing left to do, and the same answer.
    present(client, token)
    assert client.post(f"{API}/logout", headers=CSRF).status_code == 204
    present(client, None)
    assert client.post(f"{API}/logout", headers=CSRF).status_code == 204


def test_the_cookie_routes_refuse_a_request_without_the_csrf_header(
    client: TestClient, make_user: MakeUser
) -> None:
    token = cookie_of(sign_in(client, make_user()))
    forged = refresh(client, token, csrf=False)
    assert forged.status_code == 403
    assert "set-cookie" not in forged.headers  # the cookie is left as it was
    present(client, token)
    assert client.post(f"{API}/logout").status_code == 403
    assert refresh(client, token).status_code == 200  # neither spent nor revoked


def test_a_missing_unknown_or_expired_cookie_is_refused(
    client: TestClient, make_user: MakeUser, db: Session
) -> None:
    assert refresh(client, None).status_code == 401
    assert refresh(client, "not-a-token-we-issued").status_code == 401

    token = cookie_of(sign_in(client, make_user()))
    db.execute(update(RefreshToken).values(expires_at=utcnow() - timedelta(seconds=1)))
    db.commit()
    expired = refresh(client, token)
    assert expired.status_code == 401
    assert expired.json()["detail"] == "The session has expired; sign in again"
    assert "max-age=0" in flags_of(expired)


def test_a_deactivated_account_cannot_refresh(
    client: TestClient, make_user: MakeUser, db: Session
) -> None:
    user = make_user()
    token = cookie_of(sign_in(client, user))
    user.is_active = False
    db.commit()
    refused = refresh(client, token)
    assert refused.status_code == 403  # as signing in answers
    assert refused.json()["detail"] == "This account has been deactivated"
    assert "max-age=0" in flags_of(refused)
    # The session is over, even once the account is active again.
    user.is_active = True
    db.commit()
    assert refresh(client, token).status_code == 401


def test_changing_the_password_ends_the_other_sessions(
    client: TestClient, make_user: MakeUser
) -> None:
    user = make_user()
    here = sign_in(client, user)
    elsewhere = cookie_of(sign_in(client, user))  # another browser
    present(client, cookie_of(here))
    changed = client.post(
        f"{API}/change-password",
        json={"current_password": PASSWORD, "new_password": "Another-pass-2"},
        headers={"Authorization": f"Bearer {here.json()['access_token']}"},
    )
    assert changed.status_code == 204, changed.text
    assert refresh(client, elsewhere).status_code == 401
    assert refresh(client, cookie_of(here)).status_code == 200


def test_refreshes_are_rate_limited_apart_from_signing_in(
    client: TestClient, make_user: MakeUser
) -> None:
    statuses = [refresh(client, None).status_code for _ in range(settings.AUTH_RATE_LIMIT)]
    assert set(statuses) == {401}
    limited = refresh(client, None)
    assert limited.status_code == 429
    assert int(limited.headers["retry-after"]) >= 1
    sign_in(client, make_user())  # signing in has its own count
