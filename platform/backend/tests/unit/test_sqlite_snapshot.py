"""A SQLite source's seed data, read by the worker (P6 slice 14): the same shape as the runner's
PostgreSQL snapshot, read-only; and the ASP.NET Core adapter's seed command."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from aifp.adapters.aspnetcore import AspNetCoreAdapter
from aifp.migration import snapshot

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures"


def test_a_sqlite_database_is_read_as_the_runner_reads_postgresql(tmp_path: Path) -> None:
    path = tmp_path / ".aifp-db-x.sqlite3"
    with sqlite3.connect(path) as db:
        db.executescript(
            'CREATE TABLE "Products" (Id INTEGER PRIMARY KEY, Name TEXT NOT NULL, Price TEXT);'
            'CREATE TABLE "AspNetUserRoles" (UserId TEXT, RoleId TEXT, Stamp BLOB, '
            "PRIMARY KEY (UserId, RoleId));"
            'CREATE TABLE "odd ""name" (label TEXT);'
            "INSERT INTO Products VALUES (2, 'b', '1.50'), (1, 'a', NULL);"
            "INSERT INTO AspNetUserRoles VALUES ('u1', 'r1', x'0aff');"
            "INSERT INTO \"odd \"\"name\" VALUES ('z'), ('y');"
        )
    tables = {t["table"]: t for t in snapshot.read_sqlite(path, max_rows=1)}
    assert sorted(tables) == ["AspNetUserRoles", "Products", 'odd "name']
    assert tables["Products"] == {
        "table": "Products", "columns": ["Id", "Name", "Price"], "key": ["Id"], "total": 2,
        "rows": [{"Id": 1, "Name": "a", "Price": None}], "truncated": True,
    }  # fmt: skip
    roles = tables["AspNetUserRoles"]
    assert (roles["key"], roles["rows"]) == (
        ["UserId", "RoleId"],
        [{"UserId": "u1", "RoleId": "r1", "Stamp": "0aff"}],
    )
    assert tables['odd "name']["key"] == []
    # Read-only: the file is never changed by the read.
    before = path.read_bytes()
    snapshot.read_sqlite(path)
    assert path.read_bytes() == before
    with pytest.raises(sqlite3.Error):
        snapshot.read_sqlite(tmp_path / "missing.sqlite3")


def test_the_dotnet_seeder_is_the_application_started_with_seed(tmp_path: Path) -> None:
    adapter = AspNetCoreAdapter()
    argv = adapter.seed_cmd(FIXTURES / "dotnet-mini")
    assert argv is not None
    assert argv[-7:] == ["run", "--no-build", "-c", "Release", "--no-launch-profile", "--",
                         "--seed"]  # fmt: skip
    (tmp_path / "Program.cs").write_text("var app = WebApplication.Create(args);\n", "utf-8")
    assert adapter.seed_cmd(tmp_path) is None  # no --seed switch: nothing to run
