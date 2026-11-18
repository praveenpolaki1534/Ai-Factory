"""Shared fixtures for every test: an in-memory database, an API client and signed-in users.

    def test_admin_lists_users(client, make_user, auth_headers):
        admin = make_user(role="admin")
        response = client.get("/api/v1/users", headers=auth_headers(admin))

Mark a test with the requirement it verifies, so requirement coverage counts it:
``@pytest.mark.req("REQ-0012")``.
"""

from __future__ import annotations

import os

# Before the application is imported: fast hashing and a fixed key in tests.
os.environ.setdefault("BCRYPT_ROUNDS", "4")
os.environ.setdefault("SECRET_KEY", "a-test-secret-key-that-is-long-enough-for-hs256")
os.environ.setdefault("ALLOW_SIGNUP", "true")

from collections.abc import Callable, Iterator  # noqa: E402
from itertools import count  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import Engine, create_engine, event  # noqa: E402
from sqlalchemy.orm import Session, sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app.core.ratelimit import limiter  # noqa: E402
from app.core.security import create_access_token, hash_password  # noqa: E402
from app.db.base import Base  # noqa: E402
from app.db.registry import load_all_models  # noqa: E402
from app.db.session import get_db  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.users.models import User  # noqa: E402

API = "/api/v1"
PASSWORD = "Correct-Horse-9"


@pytest.fixture(autouse=True)
def _fresh_rate_limits() -> Iterator[None]:
    """Every test starts with no attempts counted (sign-in limits are per client)."""
    limiter().clear()
    yield
    limiter().clear()


@pytest.fixture
def engine() -> Iterator[Engine]:
    eng = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(eng, "connect")
    def _foreign_keys(dbapi_connection, _record):  # type: ignore[no-untyped-def]
        dbapi_connection.execute("PRAGMA foreign_keys=ON")

    load_all_models()
    Base.metadata.create_all(eng)
    yield eng
    Base.metadata.drop_all(eng)
    eng.dispose()


@pytest.fixture
def sessions(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@pytest.fixture
def db(sessions: sessionmaker[Session]) -> Iterator[Session]:
    with sessions() as session:
        yield session


@pytest.fixture
def client(sessions: sessionmaker[Session]) -> Iterator[TestClient]:
    def override() -> Iterator[Session]:
        with sessions() as session:
            yield session

    app.dependency_overrides[get_db] = override
    # Not entered as a context manager: the startup seed stays away from any real database.
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.fixture
def make_user(db: Session) -> Callable[..., User]:
    numbers = count(1)

    def make(
        role: str = "admin",
        *,
        email: str | None = None,
        full_name: str | None = None,
        password: str = PASSWORD,
        is_active: bool = True,
    ) -> User:
        n = next(numbers)
        user = User(
            email=(email or f"{role}{n}@example.com").lower(),
            full_name=full_name or f"{role.title()} {n}",
            password_hash=hash_password(password),
            role=role,
            is_active=is_active,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        return user

    return make


@pytest.fixture
def auth_headers() -> Callable[[User], dict[str, str]]:
    def headers(user: User) -> dict[str, str]:
        return {"Authorization": f"Bearer {create_access_token(str(user.id), user.role)}"}

    return headers
