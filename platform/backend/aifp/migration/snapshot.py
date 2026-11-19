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

import hashlib
import json
from typing import Any

ARTIFACT_KIND = "other"  # no dedicated artifact type yet (05 task_artifacts.type)
ARTIFACT_NAME = "source-snapshot.json"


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
