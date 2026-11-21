"""The sessions list (Account > Security): every browser signed in, which one is this, and ending
one or all the others."""

from __future__ import annotations

from collections.abc import Callable

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.audit.models import AuditEvent
from app.modules.auth.router import CSRF_HEADER, REFRESH_COOKIE
from app.modules.users.models import User
from tests.conftest import PASSWORD

API = "/api/v1/auth"
CSRF = {CSRF_HEADER: "XMLHttpRequest"}
MakeUser = Callable[..., User]
CHROME = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"
SAFARI = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Version/18.0 Safari/604.1"
)


def sign_in(client: TestClient, user: User, agent: str) -> tuple[str, str]:
    """(access token, refresh cookie) of a new sign-in from the browser ``agent``."""
    client.cookies.clear()
    response = client.post(
        f"{API}/login", json={"email": user.email, "password": PASSWORD}, headers={"User-Agent": agent}
    )
    assert response.status_code == 200, response.text
    return response.json()["access_token"], response.cookies[REFRESH_COOKIE]


def as_browser(client: TestClient, access: str, cookie: str | None) -> dict[str, str]:
    client.cookies.clear()
    if cookie:
        client.cookies.set(REFRESH_COOKIE, cookie)
    return {"Authorization": f"Bearer {access}", **CSRF}


def listed(client: TestClient, access: str, cookie: str | None) -> list[dict[str, object]]:
    response = client.get(f"{API}/sessions", headers=as_browser(client, access, cookie))
    assert response.status_code == 200, response.text
    sessions: list[dict[str, object]] = response.json()
    return sessions


def refresh(client: TestClient, cookie: str, agent: str = SAFARI) -> httpx.Response:
    client.cookies.clear()
    client.cookies.set(REFRESH_COOKIE, cookie)
    return client.post(f"{API}/refresh", headers={**CSRF, "User-Agent": agent})


def test_each_sign_in_is_a_session_and_this_browsers_is_marked(
    client: TestClient, make_user: MakeUser
) -> None:
    user = make_user()
    laptop_access, laptop = sign_in(client, user, CHROME)
    _, phone = sign_in(client, user, SAFARI)
    sessions = listed(client, laptop_access, laptop)
    assert len(sessions) == 2
    assert [s["user_agent"] for s in sessions] == [SAFARI, CHROME]  # most recently active first
    assert [s["current"] for s in sessions] == [False, True]
    assert all(s["ip_address"] == "testclient" for s in sessions)
    # A refresh keeps the session (same id) and updates when it was last seen.
    before = next(s for s in sessions if s["user_agent"] == SAFARI)
    rotated = refresh(client, phone)
    assert rotated.status_code == 200
    after = listed(client, laptop_access, laptop)
    assert len(after) == 2
    again = next(s for s in after if s["user_agent"] == SAFARI)
    assert again["id"] == before["id"]
    assert again["started_at"] == before["started_at"]
    # Without the cookie (another origin, an old tab) nothing is marked current.
    assert not any(s["current"] for s in listed(client, laptop_access, None))


def test_ending_another_session_signs_that_browser_out(
    client: TestClient, make_user: MakeUser, db: Session
) -> None:
    user = make_user()
    laptop_access, laptop = sign_in(client, user, CHROME)
    _, phone = sign_in(client, user, SAFARI)
    phone_session = next(s for s in listed(client, laptop_access, laptop) if not s["current"])
    ended = client.delete(
        f"{API}/sessions/{phone_session['id']}", headers=as_browser(client, laptop_access, laptop)
    )
    assert ended.status_code == 204
    assert refresh(client, phone).status_code == 401  # the phone signs in again
    assert len(listed(client, laptop_access, laptop)) == 1
    # Ended already, or never this person's: not found.
    gone = client.delete(
        f"{API}/sessions/{phone_session['id']}", headers=as_browser(client, laptop_access, laptop)
    )
    assert gone.status_code == 404
    db.expire_all()
    assert "auth.session_revoked" in db.scalars(select(AuditEvent.action)).all()


def test_the_current_session_is_ended_by_signing_out(client: TestClient, make_user: MakeUser) -> None:
    user = make_user()
    access, cookie = sign_in(client, user, CHROME)
    [mine] = listed(client, access, cookie)
    response = client.delete(f"{API}/sessions/{mine['id']}", headers=as_browser(client, access, cookie))
    assert response.status_code == 400
    assert "sign out" in response.json()["detail"]


def test_signing_out_everywhere_else_keeps_this_browser(client: TestClient, make_user: MakeUser) -> None:
    user = make_user()
    _, first = sign_in(client, user, SAFARI)
    _, second = sign_in(client, user, SAFARI)
    access, mine = sign_in(client, user, CHROME)
    response = client.post(f"{API}/sessions/revoke-others", headers=as_browser(client, access, mine))
    assert response.status_code == 200
    assert response.json() == {"revoked": 2}
    assert refresh(client, first).status_code == 401
    assert refresh(client, second).status_code == 401
    [left] = listed(client, access, mine)
    assert left["user_agent"] == CHROME and left["current"] is True


def test_another_persons_sessions_are_out_of_reach(client: TestClient, make_user: MakeUser) -> None:
    owner, intruder = make_user(), make_user()
    owner_access, owner_cookie = sign_in(client, owner, CHROME)
    intruder_access, intruder_cookie = sign_in(client, intruder, SAFARI)
    [session] = listed(client, owner_access, owner_cookie)
    response = client.delete(
        f"{API}/sessions/{session['id']}", headers=as_browser(client, intruder_access, intruder_cookie)
    )
    assert response.status_code == 404
    assert refresh(client, owner_cookie).status_code == 200
    assert client.get(f"{API}/sessions").status_code == 401
