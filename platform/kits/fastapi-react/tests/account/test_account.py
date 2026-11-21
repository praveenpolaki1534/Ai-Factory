"""The own account: profile, regional formats, preferences, the profile picture and activity."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.storage import get_storage
from app.modules.account.notifications import wants_email
from app.modules.audit.models import AuditEvent
from app.modules.users.models import User
from tests.conftest import PASSWORD

API = "/api/v1/account"
MakeUser = Callable[..., User]
Headers = Callable[[User], dict[str, str]]
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
WEBP = b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"\x00" * 64


@pytest.fixture(autouse=True)
def _storage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Pictures go to a fresh directory for each test."""
    monkeypatch.setattr(settings, "STORAGE_BACKEND", "local")
    monkeypatch.setattr(settings, "STORAGE_DIR", str(tmp_path / "storage"))
    get_storage.cache_clear()
    yield tmp_path / "storage"
    get_storage.cache_clear()


def actions(db: Session, user: User) -> list[str]:
    db.expire_all()
    rows = db.scalars(select(AuditEvent).where(AuditEvent.user_id == user.id).order_by(AuditEvent.created_at))
    return [row.action for row in rows]


def test_the_account_starts_with_the_browsers_formats_and_default_emails(
    client: TestClient, make_user: MakeUser, auth_headers: Headers
) -> None:
    user = make_user(role="admin", full_name="Ada Lovelace")
    body = client.get(API, headers=auth_headers(user)).json()
    assert body["full_name"] == "Ada Lovelace"
    assert body["email"] == user.email
    assert (body["theme"], body["density"]) == ("system", "comfortable")
    assert body["timezone"] is None and body["locale"] is None and body["avatar_url"] is None
    topics = {t["key"]: t["enabled"] for t in body["notifications"]}
    assert topics == {"security": True, "activity": True, "digest": False}
    assert client.get(API).status_code == 401


def test_the_profile_is_validated_and_saved(
    client: TestClient, make_user: MakeUser, auth_headers: Headers, db: Session
) -> None:
    user = make_user()
    headers = auth_headers(user)
    changes = {
        "full_name": "  Ada King  ",
        "display_name": "Ada",
        "job_title": "Analyst",
        "phone": "+91 98765-43210",
        "timezone": "Asia/Kolkata",
        "locale": "en-IN",
        "date_format": "dd/mm/yyyy",
        "number_format": "12,34,567.89",
    }
    response = client.patch(f"{API}/profile", json=changes, headers=headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["full_name"] == "Ada King"
    assert body["phone"] == "+919876543210"  # kept in E.164
    assert (body["timezone"], body["locale"], body["date_format"]) == ("Asia/Kolkata", "en-IN", "dd/mm/yyyy")
    # The signed-in user (/auth/me) shows the display name too.
    assert client.get("/api/v1/auth/me", headers=headers).json()["display_name"] == "Ada"

    # A field left out stays; an empty one is cleared.
    cleared = client.patch(f"{API}/profile", json={"job_title": "", "timezone": None}, headers=headers).json()
    assert cleared["job_title"] is None and cleared["timezone"] is None
    assert cleared["phone"] == "+919876543210"

    # The trail names the fields, never their values.
    db.expire_all()
    event = db.scalars(select(AuditEvent).where(AuditEvent.action == "account.profile_updated")).first()
    assert event is not None
    assert set(event.detail["fields"]) >= {"full_name", "phone", "timezone"}
    assert "9876543210" not in str(event.detail)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("phone", "98765 43210"),  # no country code
        ("phone", "+12"),
        ("timezone", "Mars/Olympus"),
        ("locale", "english"),
        ("date_format", "dd.mm.yy"),
        ("number_format", "1_234"),
        ("display_name", "x" * 101),
        ("full_name", ""),
    ],
)
def test_invalid_profile_values_are_refused(
    client: TestClient, make_user: MakeUser, auth_headers: Headers, field: str, value: str
) -> None:
    response = client.patch(f"{API}/profile", json={field: value}, headers=auth_headers(make_user()))
    assert response.status_code == 422, response.text


def test_preferences_and_email_topics_are_kept_per_person(
    client: TestClient, make_user: MakeUser, auth_headers: Headers, db: Session
) -> None:
    user, other = make_user(), make_user()
    response = client.patch(
        f"{API}/preferences",
        json={"theme": "dark", "density": "compact", "notifications": {"digest": True, "activity": False}},
        headers=auth_headers(user),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["theme"], body["density"]) == ("dark", "compact")
    assert {t["key"]: t["enabled"] for t in body["notifications"]} == {
        "security": True,
        "activity": False,
        "digest": True,
    }
    db.expire_all()
    stored = db.get(User, user.id)
    assert stored is not None
    assert wants_email(stored, "digest") and not wants_email(stored, "activity")
    assert client.get(API, headers=auth_headers(other)).json()["theme"] == "system"

    refused = client.patch(
        f"{API}/preferences", json={"notifications": {"spam": True}}, headers=auth_headers(user)
    )
    assert refused.status_code == 422
    assert (
        client.patch(f"{API}/preferences", json={"theme": "neon"}, headers=auth_headers(user)).status_code
        == 422
    )
    assert actions(db, user) == ["account.preferences_updated"]


def test_a_profile_picture_is_uploaded_served_replaced_and_removed(
    client: TestClient, make_user: MakeUser, auth_headers: Headers, db: Session, _storage: Path
) -> None:
    user = make_user()
    headers = auth_headers(user)
    uploaded = client.put(f"{API}/avatar", files={"file": ("me.png", PNG, "image/png")}, headers=headers)
    assert uploaded.status_code == 200, uploaded.text
    url = uploaded.json()["avatar_url"]
    assert url.startswith(f"/api/v1/account/avatars/{user.id}/") and url.endswith(".png")

    # An <img> sends no token: the picture is served without one, cached for good.
    picture = client.get(url)
    assert picture.status_code == 200
    assert picture.content == PNG
    assert picture.headers["content-type"] == "image/png"
    assert "immutable" in picture.headers["cache-control"]
    assert client.get("/api/v1/users/" + str(user.id), headers=headers).json()["avatar_url"] == url

    # The type comes from the bytes, not the name: a JPEG called .png is stored as a JPEG.
    replaced = client.put(f"{API}/avatar", files={"file": ("me.png", JPEG, "image/png")}, headers=headers)
    new_url = replaced.json()["avatar_url"]
    assert new_url.endswith(".jpg") and new_url != url
    assert client.get(url).status_code == 404  # the old picture is gone
    assert len([p for p in _storage.rglob("*") if p.is_file()]) == 1

    removed = client.delete(f"{API}/avatar", headers=headers)
    assert removed.json()["avatar_url"] is None
    assert client.get(new_url).status_code == 404
    assert not [p for p in _storage.rglob("*") if p.is_file()]
    assert actions(db, user) == ["account.avatar_changed", "account.avatar_changed", "account.avatar_removed"]


def test_a_webp_picture_is_accepted(client: TestClient, make_user: MakeUser, auth_headers: Headers) -> None:
    response = client.put(
        f"{API}/avatar", files={"file": ("me.webp", WEBP, "image/webp")}, headers=auth_headers(make_user())
    )
    assert response.status_code == 200, response.text
    assert response.json()["avatar_url"].endswith(".webp")


def test_pictures_that_are_not_images_or_too_large_are_refused(
    client: TestClient, make_user: MakeUser, auth_headers: Headers, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = auth_headers(make_user())
    svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
    assert (
        client.put(
            f"{API}/avatar", files={"file": ("x.svg", svg, "image/svg+xml")}, headers=headers
        ).status_code
        == 415
    )
    assert (
        client.put(f"{API}/avatar", files={"file": ("x.png", b"", "image/png")}, headers=headers).status_code
        == 422
    )
    monkeypatch.setattr(settings, "AVATAR_MAX_BYTES", 32)
    too_big = client.put(f"{API}/avatar", files={"file": ("x.png", PNG, "image/png")}, headers=headers)
    assert too_big.status_code == 413
    assert "MB" in too_big.json()["detail"]
    assert client.put(f"{API}/avatar", files={"file": ("x.png", PNG, "image/png")}).status_code == 401


def test_only_current_pictures_with_a_safe_name_are_served(client: TestClient, make_user: MakeUser) -> None:
    user = make_user()
    assert client.get(f"{API}/avatars/{user.id}/{'a' * 32}.png").status_code == 404
    assert client.get(f"{API}/avatars/{user.id}/..%2F..%2Fsecret.png").status_code == 404


def test_the_activity_lists_sign_ins_and_changes_newest_first(
    client: TestClient, make_user: MakeUser, auth_headers: Headers
) -> None:
    admin = make_user(role="admin", full_name="Grace Admin")
    member = make_user(role="admin")
    wrong = client.post("/api/v1/auth/login", json={"email": member.email, "password": "nope-nope"})
    assert wrong.status_code == 401
    signed_in = client.post(
        "/api/v1/auth/login",
        json={"email": member.email, "password": PASSWORD},
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0) Chrome/131.0"},
    )
    assert signed_in.status_code == 200
    client.patch(f"{API}/profile", json={"job_title": "Lead"}, headers=auth_headers(member))
    client.patch(f"/api/v1/users/{member.id}", json={"is_active": False}, headers=auth_headers(admin))
    client.patch(f"/api/v1/users/{member.id}", json={"is_active": True}, headers=auth_headers(admin))

    page = client.get(f"{API}/activity", headers=auth_headers(member)).json()
    assert page["total"] == 5
    assert [item["action"] for item in page["items"]] == [
        "users.reactivated",
        "users.deactivated",
        "account.profile_updated",
        "auth.signed_in",
        "auth.sign_in_failed",
    ]
    assert page["items"][0]["actor"] == {"id": str(admin.id), "full_name": "Grace Admin"}
    assert page["items"][2]["actor"] is None  # the person's own change
    assert page["items"][3]["user_agent"].startswith("Mozilla/5.0")
    assert page["items"][3]["ip_address"] == "testclient"

    second = client.get(
        f"{API}/activity", params={"limit": 2, "offset": 2}, headers=auth_headers(member)
    ).json()
    assert [item["action"] for item in second["items"]] == ["account.profile_updated", "auth.signed_in"]
    # Another person's activity is never in the list.
    assert client.get(f"{API}/activity", headers=auth_headers(admin)).json()["total"] == 0


def test_times_are_answered_in_utc(client: TestClient, make_user: MakeUser, auth_headers: Headers) -> None:
    """SQLite gives naive datetimes back; the answers say they are UTC, so browsers agree."""
    user = make_user()
    client.patch(f"{API}/profile", json={"job_title": "Lead"}, headers=auth_headers(user))
    body = client.get(API, headers=auth_headers(user)).json()
    assert body["created_at"].endswith(("Z", "+00:00"))
    event = client.get(f"{API}/activity", headers=auth_headers(user)).json()["items"][0]
    assert event["created_at"].endswith(("Z", "+00:00"))
