"""What a request does to the data: the golden case's ``db_effects`` (15 §5.8 step 3; P6 slice 12).

A write made as the seeded user (``signed_in``, :func:`aifp.migration.golden.seeded`) is recorded
with the rows it changed in the application's own tables (the AppModel entities'), and the
target must change them the same way: a target that answers 201 without saving, or saves other
values, differs. Both sides read their tables the same way, before the first such write and after
each one: the source through the sandbox-runner's snapshot (:mod:`aifp.migration.snapshot`), the
target in the replay script with its own SQLAlchemy. The worker compares two consecutive readings
with :func:`diff`, the same function for both sides, so they are compared like for like:

- per table, the rows added (normalised as an answer's body is: integer ids and foreign keys
  ``<any:integer>``, timestamps ``<any:string>``, sorted), the number of rows removed, and the
  rows changed with their primary key and the new values of the columns that changed;
- ``created_at`` and ``updated_at`` are left out: frameworks fill them differently, and they say
  nothing about what the request did (``deleted_at``, a soft delete, is kept);
- a table nothing happened to is not listed, so a read has no effects (``{}``).
"""

from __future__ import annotations

import json
from typing import Any

from aifp.migration import recording

IGNORED = frozenset({"created_at", "updated_at"})


def reading(tables: list[dict[str, Any]], wanted: list[str]) -> dict[str, dict[str, Any]]:
    """A reading of ``wanted`` tables from the runner's snapshot (``{table, key, rows}``)."""
    keep = set(wanted)
    return {
        str(t["table"]): {"key": list(t.get("key") or []), "rows": list(t.get("rows") or [])}
        for t in tables
        if str(t["table"]) in keep
    }


def _plain(row: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in row.items() if k not in IGNORED}


def _key(row: dict[str, Any], key: list[str]) -> str:
    return json.dumps(
        [row.get(k) for k in key] if key else _plain(row), sort_keys=True, default=str
    )


def diff(
    before: dict[str, dict[str, Any]], after: dict[str, dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    """The effects between two readings (see the module docstring)."""
    effects: dict[str, dict[str, Any]] = {}
    for table in sorted(set(before) | set(after)):
        key = list((after.get(table) or before.get(table) or {}).get("key") or [])
        old = {_key(r, key): r for r in (before.get(table) or {}).get("rows") or []}
        new = {_key(r, key): r for r in (after.get(table) or {}).get("rows") or []}
        added = sorted(
            (recording.normalize(_plain(new[k])) for k in new if k not in old),
            key=lambda r: json.dumps(r, sort_keys=True, default=str),
        )
        removed = sum(1 for k in old if k not in new)
        changed = []
        for k in sorted(set(old) & set(new)):
            was, now = _plain(old[k]), _plain(new[k])
            columns = {
                c: now.get(c) for c in sorted(set(was) | set(now)) if was.get(c) != now.get(c)
            }
            if columns:
                changed.append({"key": json.loads(k), "columns": recording.normalize(columns)})
        if added or removed or changed:
            effects[table] = {"added": added, "removed": removed, "changed": changed}
    return effects
