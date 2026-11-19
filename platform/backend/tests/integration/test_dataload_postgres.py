"""The seed-data loader on a PostgreSQL target (P6 slice 9, 15 §5.6 step 4): real ``timestamp``,
``numeric`` and ``boolean`` columns, a foreign key PostgreSQL enforces, and the sequences set past
the carried keys so the target's next insert does not collide. A scratch database on the test
server; the loader runs as the target's sandbox runs it (``python -c``), with psycopg and
SQLAlchemy as the FastAPI target has them (from uv's cache: the backend itself uses asyncpg)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import asyncpg
import pytest
from sqlalchemy.engine import make_url

from aifp.migration import dataload
from tests.integration.conftest import _urls

SCHEMA = """
CREATE TABLE users (id bigserial PRIMARY KEY, email varchar(255) NOT NULL,
                    password varchar(255) NOT NULL, is_admin boolean NOT NULL,
                    created_at timestamp(0) without time zone);
CREATE TABLE posts (id bigserial PRIMARY KEY,
                    user_id bigint NOT NULL REFERENCES users (id) ON DELETE CASCADE,
                    slug varchar(255) NOT NULL UNIQUE, price numeric(8, 2),
                    published_at timestamptz);
"""
SNAPSHOT: list[dict[str, Any]] = [
    {"table": "users", "columns": ["id", "email", "password", "is_admin", "created_at"],
     "key": ["id"], "total": 2,
     "rows": [{"id": 1, "email": "admin@example.test", "password": "$2y$12$seeded",
               "is_admin": True, "created_at": "2026-11-19T10:00:00"},
              {"id": 5, "email": "b@example.test", "password": "$2y$12$other",
               "is_admin": False, "created_at": None}],
     "truncated": False},
    {"table": "posts", "columns": ["id", "user_id", "slug", "price", "published_at"],
     "key": ["id"], "total": 1,
     "rows": [{"id": 9, "user_id": 5, "slug": "hello", "price": 1.50,
               "published_at": "2026-11-19T10:00:00+00:00"}],
     "truncated": False},
]  # fmt: skip


@pytest.fixture
async def scratch() -> AsyncIterator[str]:
    """A new database on the test server with the target's schema, as the target's URL
    (``postgresql+psycopg://``); dropped afterwards."""
    _, owner = _urls()
    url = make_url(owner).set(drivername="postgresql")
    admin = url.render_as_string(hide_password=False)
    name = f"aifp_seed_{uuid4().hex[:12]}"
    connection = await asyncpg.connect(admin)
    try:
        await connection.execute(f'CREATE DATABASE "{name}"')
    except asyncpg.InsufficientPrivilegeError as exc:
        pytest.skip(f"the test role cannot create a scratch database: {exc}")
    finally:
        await connection.close()
    target = url.set(database=name)
    try:
        created = await asyncpg.connect(target.render_as_string(hide_password=False))
        await created.execute(SCHEMA)
        await created.close()
        yield target.set(drivername="postgresql+psycopg").render_as_string(hide_password=False)
    finally:
        connection = await asyncpg.connect(admin)
        await connection.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        await connection.close()


TARGET_PYTHON = ["uv", "run", "--offline", "--no-project", "--python", "3.12",
                 "--with", "psycopg[binary]", "--with", "sqlalchemy", "python"]  # fmt: skip


async def test_the_seed_data_lands_in_postgresql_with_its_sequences_moved(
    scratch: str, tmp_path: Path
) -> None:
    if shutil.which("uv") is None:
        pytest.skip("needs uv for the target's psycopg and SQLAlchemy")
    (tmp_path / "args.json").write_text(
        dataload.args_document(SNAPSHOT, ["posts", "users"]), "utf-8"
    )
    done = subprocess.run(  # noqa: ASYNC221 - the loader is a separate program, as in a sandbox
        [*TARGET_PYTHON, "-c", dataload.LOAD_SCRIPT, "DATABASE_URL", "args.json", "out.json"],
        cwd=tmp_path,
        env={**os.environ, "DATABASE_URL": scratch},
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-2000:]
    result = json.loads((tmp_path / "out.json").read_text("utf-8"))
    assert dataload.blockers(result) == []
    metrics = dataload.metrics(result, "snap_pg")
    assert (metrics["dialect"], metrics["verified"], metrics["rows"]) == ("postgresql", True, 3)
    assert metrics["sequences"] == {"users": 5, "posts": 9}
    connection = await asyncpg.connect(scratch.replace("postgresql+psycopg://", "postgresql://"))
    try:
        # The next row the target writes gets a key after the carried ones.
        fresh = await connection.fetchval(
            "INSERT INTO users (email, password, is_admin) VALUES ('n@x.test', 'h', false) "
            "RETURNING id"
        )
        assert fresh == 6
        row = await connection.fetchrow(
            "SELECT price::text, (published_at AT TIME ZONE 'UTC')::text FROM posts"
        )
        assert tuple(row) == ("1.50", "2026-11-19 10:00:00")  # the same instant, in UTC
    finally:
        await connection.close()
