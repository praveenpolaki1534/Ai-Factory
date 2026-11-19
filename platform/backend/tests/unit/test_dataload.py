"""The seed data carried into a migrated target and verified (P6 slice 9, 15 §5.6): the real
:data:`dataload.LOAD_SCRIPT` on SQLite targets with the backend's own SQLAlchemy, the snapshot
shaped as the runner reads PostgreSQL (``to_jsonb``: ISO timestamps, JSON numbers)."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

from aifp.migration import dataload

SCHEMA = """
CREATE TABLE users (id INTEGER PRIMARY KEY, email VARCHAR(255) NOT NULL,
                    password VARCHAR(255) NOT NULL, is_admin BOOLEAN NOT NULL,
                    created_at DATETIME);
CREATE TABLE posts (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users (id),
                    title VARCHAR(255) NOT NULL, price NUMERIC(8, 2), published_on DATE);
CREATE TABLE alembic_version (version_num VARCHAR(32) PRIMARY KEY);
"""

USERS: dict[str, Any] = {
    "table": "users",
    "columns": ["id", "email", "password", "is_admin", "created_at"],
    "key": ["id"],
    "total": 2,
    "rows": [
        {"id": 1, "email": "admin@example.test", "password": "$2y$12$abc", "is_admin": True,
         "created_at": "2026-11-19T10:00:00"},
        {"id": 2, "email": "b@example.test", "password": "$2y$12$def", "is_admin": False,
         "created_at": "2026-11-19T10:00:00.5"},
    ],
    "truncated": False,
}  # fmt: skip
POSTS: dict[str, Any] = {
    "table": "posts",
    "columns": ["id", "user_id", "title", "price", "published_on"],
    "key": ["id"],
    "total": 2,
    "rows": [
        {"id": 7, "user_id": 1, "title": "Hello", "price": 1.50, "published_on": "2026-11-01"},
        {"id": 3, "user_id": 2, "title": "Second", "price": 2, "published_on": None},
    ],
    "truncated": False,
}  # fmt: skip
MIGRATIONS = {"table": "migrations", "columns": ["id", "migration"], "key": ["id"], "total": 1,
              "rows": [{"id": 1, "migration": "create_users"}], "truncated": False}  # fmt: skip


def load(
    tmp_path: Path, schema: str, snapshot: list[dict[str, Any]], tables: list[str]
) -> dict[str, Any]:
    database = tmp_path / "target.sqlite3"
    with sqlite3.connect(database) as connection:
        connection.executescript(schema)
    (tmp_path / "args.json").write_text(dataload.args_document(snapshot, tables), "utf-8")
    done = subprocess.run(
        [sys.executable, "-c", dataload.LOAD_SCRIPT, "DATABASE_URL", "args.json", "out.json"],
        cwd=tmp_path,
        env={**os.environ, "DATABASE_URL": f"sqlite:///{database.as_posix()}"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    result: dict[str, Any] = json.loads((tmp_path / "out.json").read_text("utf-8"))
    return result


def test_the_seed_data_is_carried_and_verified(tmp_path: Path) -> None:
    result = load(tmp_path, SCHEMA, [USERS, POSTS, MIGRATIONS], ["posts", "users"])
    assert result["error"] is None
    assert dataload.blockers(result) == []
    metrics = dataload.metrics(result, "snap_1")
    assert (metrics["tables"], metrics["rows"], metrics["verified"]) == (2, 4, True)
    assert metrics["per_table"]["posts"] == {
        "source_rows": 2, "carried": 2, "target_rows": 2, "checksum_equal": True, "orphans": 0,
        "truncated": False, "missing_columns": [],
    }  # fmt: skip
    assert metrics["sequences"] == {}  # SQLite has none
    # The framework's own table is not the application's data: never carried.
    assert "migrations" not in result["tables"]
    with sqlite3.connect(tmp_path / "target.sqlite3") as connection:
        rows = connection.execute(
            "SELECT id, email, password, is_admin FROM users ORDER BY id"
        ).fetchall()
        assert rows == [
            (1, "admin@example.test", "$2y$12$abc", 1),
            (2, "b@example.test", "$2y$12$def", 0),
        ]
        assert connection.execute("SELECT price FROM posts WHERE id = 7").fetchone()[0] == 1.5


def test_what_the_target_lacks_or_changes_is_a_blocker(tmp_path: Path) -> None:
    narrow = (
        "CREATE TABLE users (id INTEGER PRIMARY KEY, email VARCHAR(255) NOT NULL, "
        "is_admin BOOLEAN NOT NULL, created_at DATETIME);\n"
        "CREATE TABLE posts (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL "
        "REFERENCES users (id), title VARCHAR(255) NOT NULL, price NUMERIC(8, 2), "
        "published_on DATE);\n"
        # A target that rewrites what it stores: the copy is not the source's data.
        "CREATE TRIGGER shout AFTER INSERT ON posts BEGIN "
        "UPDATE posts SET title = upper(title) WHERE id = new.id; END;\n"
    )
    # Users read only in part: the second post's author never reached the target.
    users = {**USERS, "rows": USERS["rows"][:1], "total": 2, "truncated": True}
    comments = {"table": "comments", "columns": ["id"], "key": ["id"], "total": 0, "rows": [],
                "truncated": False}  # fmt: skip
    result = load(tmp_path, narrow, [users, POSTS, comments], ["comments", "posts", "users"])
    found = {b["id"]: b for b in dataload.blockers(result)}
    assert set(found) == {"data-comments-table", "data-users-columns", "data-posts-checksum",
                          "data-posts-orphans"}  # fmt: skip
    assert found["data-users-columns"]["summary"] == "`users` lacks the source's `password`"
    difference = json.loads(found["data-posts-checksum"]["excerpt"])
    assert (difference["source"]["title"], difference["target"]["title"]) == ("Second", "SECOND")
    assert found["data-posts-orphans"]["summary"] == (
        "`posts` has 1 rows whose parent row is missing"
    )
    assert result["tables"]["users"]["truncated"] is True
    assert dataload.metrics(result, "snap_1")["verified"] is False


def test_a_load_the_target_refuses_stops_with_the_reason(tmp_path: Path) -> None:
    strict = SCHEMA.replace("title VARCHAR(255) NOT NULL", "title VARCHAR(255) NOT NULL, "
                            "slug VARCHAR(255) NOT NULL")  # fmt: skip
    result = load(tmp_path, strict, [USERS, POSTS], ["posts", "users"])
    [blocker] = dataload.blockers(result)
    assert blocker["id"] == "data-load"
    assert "IntegrityError" in blocker["summary"]
    assert "slug" in blocker["summary"]
    with sqlite3.connect(tmp_path / "target.sqlite3") as connection:  # nothing half-loaded
        assert connection.execute("SELECT count(*) FROM users").fetchone()[0] == 0


def test_the_tables_carried_are_the_entities() -> None:
    model = {"entities": [{"name": "Post", "table": "posts"}, {"name": "User", "table": "users"},
                          {"name": "Ghost"}]}  # fmt: skip
    assert dataload.entity_tables(model) == ["posts", "users"]
