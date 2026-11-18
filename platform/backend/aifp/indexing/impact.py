"""The impact of a plan on existing code (15 §17, FR-MOD-04): what the tasks' owned paths reach in
the project's code index, computed before anyone approves the plan, without a model.

- **Existing files** the tasks may change: indexed files their globs cover, by the rule leases
  follow (:func:`aifp.workspace.paths.glob_matches`). A task can only write what it owns, so this
  is the most the run may change. Globs that cover no existing file are **new places**: where
  the run adds files.
- **Dependents**: files that import a changed file (the index's ``imports`` edges). A change can
  break them.
- **Tests**: the test files among the changed files, their dependents and the files importing
  those (a test usually imports the application, which imports the changed module).
- **Database**: a task that writes migrations, or a glob that covers migration files.
- **Sensitive code**: changed files whose path names authentication, permissions, payments or
  secrets.
- **Risk**: low, medium or high from those factors, each one stated.

The index is the one of ``main``, the code a run starts from (the newest of any ref without
it); its commit is reported, and an index still being built makes the impact a lower bound.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.workspace.paths import glob_matches

MAX_LISTED = 100
MAX_FILES = 50_000
MIGRATION_TASK_TYPES = frozenset({"implement_db_migration", "design_database"})
_SENSITIVE = re.compile(
    r"(^|[/_.-])(auth|authn|authz|login|logout|passwords?|permissions?|security|secrets?|"
    r"payments?|billing|oauth|jwt|crypto)([/_.-]|$)",
    re.IGNORECASE,
)
_MIGRATION = re.compile(r"(^|/)(migrations|alembic)/|\.sql$", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class IndexedFile:
    path: str
    is_test: bool


def compute(
    files: Sequence[IndexedFile],
    imports: Sequence[tuple[str, str]],
    tasks: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """The impact of ``tasks`` (each with ``key``, ``task_type``, ``owned_paths``) on an index's
    ``files`` and ``imports`` edges (importer, imported)."""
    by_path = {f.path: f for f in files}
    existing: set[str] = set()
    new_places: list[str] = []
    by_task: list[dict[str, Any]] = []
    database = False
    for task in tasks:
        globs = [str(g) for g in task.get("owned_paths") or []]
        hit: set[str] = set()
        added: list[str] = []
        for glob in globs:
            matched = {path for path in by_path if glob_matches(glob, path)}
            if matched:
                hit |= matched
            else:
                added.append(glob)
                if glob not in new_places:
                    new_places.append(glob)
        existing |= hit
        if task.get("task_type") in MIGRATION_TASK_TYPES or any(
            _MIGRATION.search(g) for g in globs
        ):
            database = True
        if hit or added:
            by_task.append({"task": task.get("key"), "existing": len(hit), "new": added})
    dependents = {src for src, dst in imports if dst in existing and src not in existing}
    # A test reaches the changed code through what it imports: two hops cover a test that
    # imports the application, which imports the changed module.
    second = {src for src, dst in imports if dst in dependents}
    tests = sorted(p for p in existing | dependents | second if (f := by_path.get(p)) and f.is_test)
    sensitive = sorted(p for p in existing if _SENSITIVE.search(p))
    factors: list[str] = []
    if len(existing) > 10:
        factors.append(f"changes {len(existing)} existing files")
    if len(dependents) > 15:
        factors.append(f"{len(dependents)} other files import the changed ones")
    if database:
        factors.append("changes the database migrations")
    if sensitive:
        factors.append("touches authentication, permission or payment code")
    if existing and not tests:
        factors.append("no test covers the changed files")
    level = "high" if len(factors) >= 3 else "medium" if factors else "low"
    return {
        "existing_total": len(existing),
        "existing": sorted(existing)[:MAX_LISTED],
        "new_places": new_places[:MAX_LISTED],
        "dependents_total": len(dependents),
        "dependents": sorted(dependents)[:MAX_LISTED],
        "tests_total": len(tests),
        "tests": tests[:MAX_LISTED],
        "database": database,
        "sensitive": sensitive[:MAX_LISTED],
        "risk": {"level": level, "factors": factors},
        "by_task": by_task,
    }


async def plan_impact(
    session: AsyncSession, project_id: UUID, tasks: Sequence[Mapping[str, Any]]
) -> dict[str, Any]:
    """The impact of a plan's ``tasks`` on the project's code, read from its code index in the
    caller's transaction. ``available`` is false when the code has no index yet."""
    index = (
        await session.execute(
            text(
                "SELECT id, head_commit_sha, status FROM codebase_indexes WHERE project_id = :p "
                "ORDER BY (ref_name = 'main') DESC, (status = 'ready') DESC, updated_at DESC "
                "LIMIT 1"
            ),
            {"p": project_id},
        )
    ).one_or_none()
    if index is None:
        return {"available": False, "reason": "the project's code is not indexed yet"}
    files = [
        IndexedFile(row.path, bool(row.is_test))
        for row in await session.execute(
            text(
                "SELECT path, is_test FROM code_files WHERE index_id = :i AND NOT is_vendored "
                "AND NOT is_generated ORDER BY path LIMIT :n"
            ),
            {"i": index.id, "n": MAX_FILES},
        )
    ]
    imports = [
        (str(src), str(dst))
        for src, dst in await session.execute(
            text(
                "SELECT s.path, d.path FROM code_edges e "
                "JOIN code_files s ON s.id = e.src_file_id "
                "JOIN code_files d ON d.id = e.dst_file_id "
                "WHERE e.index_id = :i AND e.kind = 'imports'"
            ),
            {"i": index.id},
        )
    ]
    return {
        "available": True,
        "index_commit": index.head_commit_sha,
        "index_ready": index.status == "ready",
        **compute(files, imports, tasks),
    }
