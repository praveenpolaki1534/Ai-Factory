"""The source's seed data as a migration keeps it (15 §5.6 step 3a, §5.8 step 1; P6 slice 8).

Planning runs the source's own seeder on its freshly migrated database in the sandbox and reads
the rows back (:meth:`aifp.gates.runner.GateRunner.run_source` with ``seed``): one entry per table
with its columns, primary key, row count and rows (at most a bounded number, ``truncated`` past
it). The run stores it as its ``source-snapshot.json`` artifact; its id is a hash of the content,
so the same seed data always has the same ``snapshot_id`` (the golden case field of 15 §5.8).

The snapshot is the data a migration verifies itself on: the target loads it and is compared row
by row (row counts and checksums, 15 §5.6 step 4). It holds what the application's seeder writes,
password hashes included, which is why it stays a run artifact and is never shown in the UI.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any

ARTIFACT_KIND = "other"  # no dedicated artifact type yet (05 task_artifacts.type)
ARTIFACT_NAME = "source-snapshot.json"


MAX_ROWS = 1000  # per table, as the runner's snapshot reads PostgreSQL


def read_sqlite(path: Path, max_rows: int = MAX_ROWS) -> list[dict[str, Any]]:
    """A SQLite database's rows in the runner snapshot's shape (``{table, columns, key, total,
    rows, truncated}``, P6 slice 14): a source without the PostgreSQL service (ASP.NET Core on
    SQLite) keeps its database as a file in the work directory, which the worker reads itself,
    read-only. Bytes become hex; SQLite's own tables are left out."""
    uri = f"file:{path.as_posix()}?mode=ro"
    tables: list[dict[str, Any]] = []
    with contextlib.closing(sqlite3.connect(uri, uri=True)) as db:
        names = [r[0] for r in db.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' "
            "ORDER BY name"
        )]  # fmt: skip
        for name in names:
            quoted = '"' + name.replace('"', '""') + '"'
            info = db.execute(f"PRAGMA table_info({quoted})").fetchall()
            columns = [str(c[1]) for c in info]
            key = [str(c[1]) for c in sorted((c for c in info if c[5]), key=lambda c: c[5])]
            order = ", ".join('"' + k.replace('"', '""') + '"' for k in key) or "rowid"
            total = int(db.execute(f"SELECT count(*) FROM {quoted}").fetchone()[0])  # noqa: S608
            found = db.execute(
                f"SELECT * FROM {quoted} ORDER BY {order} LIMIT ?",  # noqa: S608 - quoted names
                (max_rows,),
            ).fetchall()
            rows = [
                {
                    c: (v.hex() if isinstance(v, bytes) else v)
                    for c, v in zip(columns, r, strict=True)
                }
                for r in found
            ]
            tables.append({"table": name, "columns": columns, "key": key, "total": total,
                           "rows": rows, "truncated": total > max_rows})  # fmt: skip
    return tables


def to_json(tables: list[dict[str, Any]]) -> str:
    return json.dumps(tables, sort_keys=True, separators=(",", ":"), default=str)


def snapshot_id(tables: list[dict[str, Any]]) -> str:
    return "snap_" + hashlib.sha256(to_json(tables).encode("utf-8")).hexdigest()[:16]


def summary(tables: list[dict[str, Any]] | None, reason: str | None = None) -> dict[str, Any]:
    """What the report and the run say about the seed data: captured with its tables' row
    counts, or not captured and why."""
    if tables is None:
        return {"status": "not_captured", "reason": reason or "the source was not seeded"}
    return {
        "status": "captured",
        "snapshot_id": snapshot_id(tables),
        "tables": len(tables),
        "rows": sum(int(t.get("total") or 0) for t in tables),
        "row_counts": {str(t["table"]): int(t.get("total") or 0) for t in tables},
        "truncated": sorted(str(t["table"]) for t in tables if t.get("truncated")),
    }


def describe(seed: dict[str, Any] | None) -> str:
    """One line for the migration report."""
    if not seed:
        return "The source's seed data was not captured."
    if seed.get("status") != "captured":
        return f"The source's seed data was not captured: {seed.get('reason')}."
    filled = sorted((n, c) for n, c in (seed.get("row_counts") or {}).items() if c)
    rows = ", ".join(f"`{n}` {c}" for n, c in filled) or "no rows"
    line = (
        f"The source's seed data was captured as `{seed['snapshot_id']}`: {seed['tables']} "
        f"tables, {seed['rows']} rows ({rows})."
    )
    if seed.get("truncated"):
        line += " Read only in part: " + ", ".join(f"`{n}`" for n in seed["truncated"]) + "."
    return line
