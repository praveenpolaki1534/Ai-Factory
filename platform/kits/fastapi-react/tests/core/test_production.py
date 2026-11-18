"""The production defaults every application starts with: request ids, security headers,
readiness, sign-in rate limits, a refused default secret, safe rich text, database paging and
safe file storage."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.core.config import DEFAULT_SECRET_KEY, Settings
from app.core.html import SafeHtml, sanitize_html
from app.core.pagination import paginate
from app.core.storage import LocalStorage, StorageError
from app.db.session import get_db
from app.main import app
from app.modules.users.models import User
from tests.conftest import API, PASSWORD

MakeUser = Callable[..., User]


def test_every_response_has_a_request_id_and_security_headers(client: TestClient) -> None:
    response = client.get(f"{API}/auth/me")
    assert response.status_code == 401
    assert len(response.headers["x-request-id"]) == 32
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["content-security-policy"] == "default-src 'none'; frame-ancestors 'none'"
    # A caller's request id is kept, so a request can be followed across services.
    traced = client.get("/health", headers={"X-Request-ID": "trace-123"})
    assert traced.headers["x-request-id"] == "trace-123"
    forged = client.get("/health", headers={"X-Request-ID": "<script>"})
    assert forged.headers["x-request-id"] != "<script>"


def test_ready_checks_the_database(client: TestClient) -> None:
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/ready").json() == {"status": "ok", "database": "ok"}

    class Down:
        def execute(self, *args: object, **kwargs: object) -> None:
            raise OperationalError("SELECT 1", {}, Exception("connection refused"))

    def down() -> Iterator[Down]:
        yield Down()

    previous = app.dependency_overrides[get_db]
    app.dependency_overrides[get_db] = down
    try:
        answer = client.get("/ready")
    finally:
        app.dependency_overrides[get_db] = previous
    assert (answer.status_code, answer.json()["database"]) == (503, "unreachable")


def test_sign_in_is_rate_limited(client: TestClient, make_user: MakeUser) -> None:
    user = make_user(role="admin")
    wrong = {"email": user.email, "password": "not-the-password"}
    statuses = [client.post(f"{API}/auth/login", json=wrong).status_code for _ in range(10)]
    assert set(statuses) == {401}
    blocked = client.post(f"{API}/auth/login", json={"email": user.email, "password": PASSWORD})
    assert blocked.status_code == 429  # even the right password waits for the window to end
    assert int(blocked.headers["retry-after"]) >= 1


@pytest.mark.parametrize("key", [DEFAULT_SECRET_KEY, "change-me-to-a-long-random-string", "short"])
def test_production_refuses_a_known_or_short_secret(key: str) -> None:
    with pytest.raises(ValidationError, match="SECRET_KEY"):
        Settings(ENVIRONMENT="production", SECRET_KEY=key)
    assert Settings(ENVIRONMENT="development", SECRET_KEY=key).SECRET_KEY == key
    strong = "x" * 48
    assert Settings(ENVIRONMENT="production", SECRET_KEY=strong).is_production


def test_rich_text_keeps_formatting_and_loses_scripts() -> None:
    dirty = (
        '<p onclick="steal()">Read <strong>chapter 2</strong></p>'
        "<script>alert(1)</script>"
        '<img src="x" onerror="alert(1)">'
        '<a href="javascript:alert(1)">bad</a> <a href="https://example.com">good</a>'
        "<iframe src='https://evil.example'></iframe>"
    )
    clean = sanitize_html(dirty)
    assert "<strong>chapter 2</strong>" in clean
    for gone in ("onclick", "<script", "onerror", "javascript:", "<iframe"):
        assert gone not in clean
    assert 'href="https://example.com"' in clean
    assert 'rel="noopener noreferrer"' in clean

    class Assignment(BaseModel):
        instructions: SafeHtml

    assert Assignment(instructions="<b>Go</b><script>x</script>").instructions == "<b>Go</b>"


def test_pages_are_counted_and_cut_by_the_database(db: Session, make_user: MakeUser) -> None:
    for _ in range(7):
        make_user(role="student")
    stmt = select(User).order_by(User.email)
    first, total = paginate(db, stmt, limit=3, offset=0)
    last, _ = paginate(db, stmt, limit=3, offset=6)
    assert (len(first), len(last), total) == (3, 1, 7)
    assert [u.email for u in first] == sorted(u.email for u in first)


def test_local_storage_keeps_files_inside_its_root(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path / "files")
    storage.save("reports/2026/summary.pdf", b"%PDF-1.7")
    assert storage.read("reports/2026/summary.pdf") == b"%PDF-1.7"
    assert storage.url("reports/2026/summary.pdf") is None  # the API serves local files
    storage.delete("reports/2026/summary.pdf")
    with pytest.raises(StorageError):
        storage.read("reports/2026/summary.pdf")
    for unsafe in ("../outside.txt", "/etc/passwd", "a/../../b", "dir\\file", ""):
        with pytest.raises(StorageError):
            storage.save(unsafe, b"x")
