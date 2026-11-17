"""Requirement coverage and ``impl_status`` (08 §B4, 05 §5.5).

``impl_status`` is never taken from what an agent says. :func:`compute` derives it from
evidence, for each in-scope requirement (functional requirements and acceptance criteria that
are ``draft`` or ``confirmed`` and not ``wont``):

- **tasks:** completed tasks of the run linked ``implemented_by`` (:func:`link_task` adds the
  link when a task that names the requirement completes);
- **tests:** the latest result, at the validated commit, of every test whose marker names the
  requirement (``test_results.requirement_keys``, 08 §B4);
- a linked task that is ``blocked`` → ``blocked``; one waiting for a person →
  ``needs_human_input``; otherwise tasks and tests that all passed → ``implemented``; tasks
  only → ``partial``; neither → ``not_implemented``.

The result is written to ``impl_status`` and ``impl_evidence`` (commit, tests, tasks), tests
become ``verified_by`` links, and the ``requirements_coverage`` gate status follows: ``fail``
when a ``must`` is not implemented, ``warn`` when a ``should`` is not implemented or a
``could`` is not started, ``pass`` otherwise. With no in-scope requirement there is nothing to
judge (the gate reports ``not_run``).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.requirements import service

GateStatus = Literal["pass", "warn", "fail", "not_run"]
IN_SCOPE_KINDS = ("functional", "acceptance_criterion")


@dataclass(frozen=True, slots=True)
class Row:
    requirement_id: UUID
    req_key: str
    title: str
    priority: str
    impl_status: str
    tasks: tuple[str, ...]
    tests_linked: int
    tests_passed: int


@dataclass(frozen=True, slots=True)
class Coverage:
    status: GateStatus
    rows: tuple[Row, ...] = ()
    blockers: list[dict[str, Any]] = field(default_factory=list)

    @property
    def totals(self) -> dict[str, int]:
        counts = {"requirements": len(self.rows)}
        for name in ("implemented", "partial", "not_implemented", "blocked", "needs_human_input"):
            counts[name] = sum(1 for r in self.rows if r.impl_status == name)
        return counts


async def link_task(
    session: AsyncSession,
    *,
    organization_id: UUID,
    project_id: UUID,
    task_id: UUID,
    requirement_keys: list[str] | tuple[str, ...],
    agent_execution_id: UUID | None = None,
) -> int:
    """Link a completed task to the requirements it names; unknown keys are ignored."""
    if not requirement_keys:
        return 0
    rows = await session.execute(
        text(
            "SELECT id FROM project_requirements WHERE project_id = :p "
            "AND req_key = ANY(CAST(:keys AS text[]))"
        ),
        {"p": project_id, "keys": list(requirement_keys)},
    )
    linked = 0
    for (requirement_id,) in rows:
        await service.add_link(
            session,
            organization_id=organization_id,
            project_id=project_id,
            requirement_id=requirement_id,
            relation="implemented_by",
            target_kind="task",
            target_id=task_id,
            created_by="system",
            agent_execution_id=agent_execution_id,
        )
        linked += 1
    return linked


def _status(task_states: list[tuple[str, str | None]], linked: int, passed: int) -> str:
    if any(status == "blocked" for status, _ in task_states):
        return "blocked"
    if any(status == "waiting" and reason == "human_input" for status, reason in task_states):
        return "needs_human_input"
    done = any(status == "completed" for status, _ in task_states)
    if done and linked and passed == linked:
        return "implemented"
    return "partial" if done else "not_implemented"


def gate_status(rows: tuple[Row, ...] | list[Row]) -> GateStatus:
    if not rows:
        return "not_run"
    if any(r.priority == "must" and r.impl_status != "implemented" for r in rows):
        return "fail"
    if any(r.priority == "should" and r.impl_status != "implemented" for r in rows) or any(
        r.priority == "could" and r.impl_status == "not_implemented" for r in rows
    ):
        return "warn"
    return "pass"


async def compute(
    session: AsyncSession,
    *,
    organization_id: UUID,
    project_id: UUID,
    run_id: UUID,
    commit_sha: str,
) -> Coverage:
    # A run building release n of the approved product scope answers for releases 1..n only;
    # requirements from elsewhere (no release) belong to every run.
    release = await session.scalar(
        text("SELECT (params ->> 'release')::int FROM execution_runs WHERE id = :r"),
        {"r": run_id},
    )
    requirements = (
        await session.execute(
            text(
                "SELECT id, req_key, title, priority FROM project_requirements "
                "WHERE project_id = :p AND kind = ANY(CAST(:kinds AS text[])) "
                "AND req_status IN ('confirmed', 'draft') AND priority <> 'wont' "
                "AND (release_no IS NULL OR release_no <= COALESCE(:release, 9)) ORDER BY req_key"
            ),
            {"p": project_id, "kinds": list(IN_SCOPE_KINDS), "release": release},
        )
    ).all()
    if not requirements:
        return Coverage("not_run")
    tasks: dict[UUID, list[tuple[str, str, str | None]]] = {}
    for requirement_id, key, status, reason in await session.execute(
        text(
            "SELECT l.requirement_id, t.task_key, t.status, t.wait_reason FROM requirement_links l "
            "JOIN execution_tasks t ON t.id = l.target_id "
            "WHERE l.project_id = :p AND l.relation = 'implemented_by' AND l.target_kind = 'task' "
            "AND t.run_id = :r"
        ),
        {"p": project_id, "r": run_id},
    ):
        tasks.setdefault(requirement_id, []).append((key, status, reason))
    # The latest result of each test at the validated commit, with its requirement keys.
    tests: dict[str, list[tuple[str, str]]] = {}
    for test_id, status, keys in await session.execute(
        text(
            "SELECT DISTINCT ON (tr.test_id) tr.test_id, tr.status, tr.requirement_keys "
            "FROM test_results tr JOIN test_runs r ON r.id = tr.test_run_id "
            "WHERE tr.project_id = :p AND r.commit_sha = :sha "
            "AND cardinality(tr.requirement_keys) > 0 "
            "ORDER BY tr.test_id, r.completed_at DESC NULLS LAST, tr.id DESC"
        ),
        {"p": project_id, "sha": commit_sha},
    ):
        for key in keys:
            tests.setdefault(key, []).append((test_id, status))
    now = datetime.now(UTC).isoformat()
    rows: list[Row] = []
    for requirement_id, key, title, priority in requirements:
        linked_tasks = tasks.get(requirement_id, [])
        linked_tests = tests.get(key, [])
        passed = sum(1 for _, status in linked_tests if status == "passed")
        status = _status([(s, w) for _, s, w in linked_tasks], len(linked_tests), passed)
        done_tasks = sorted(k for k, s, _ in linked_tasks if s == "completed")
        evidence = {
            "commit_sha": commit_sha,
            "run_id": str(run_id),
            "tasks": done_tasks,
            "test_ids": sorted(t for t, _ in linked_tests),
            "tests_passed": passed,
            "computed_at": now,
        }
        await session.execute(
            text(
                "UPDATE project_requirements SET impl_status = :s, "
                "impl_evidence = CAST(:e AS jsonb) WHERE id = :id"
            ),
            {"s": status, "e": json.dumps(evidence), "id": requirement_id},
        )
        for test_id, _ in linked_tests:
            await service.add_link(
                session,
                organization_id=organization_id,
                project_id=project_id,
                requirement_id=requirement_id,
                relation="verified_by",
                target_kind="test",
                target_ref=test_id[:1000],
                created_by="system",
            )
        rows.append(
            Row(
                requirement_id,
                key,
                title,
                priority,
                status,
                tuple(done_tasks),
                len(linked_tests),
                passed,
            )
        )
    verdict = gate_status(rows)
    blockers = [
        {
            "id": f"req-{r.req_key}",
            "severity": "error" if r.priority == "must" else "warning",
            "summary": (
                f"{r.req_key} ({r.priority}) is {r.impl_status}: {r.title[:120]} "
                f"[tasks: {len(r.tasks)}, tests passed: {r.tests_passed}/{r.tests_linked}]"
            ),
            "req_key": r.req_key,
        }
        for r in rows
        if r.impl_status != "implemented" and r.priority in {"must", "should"}
    ][:50]
    return Coverage(verdict, tuple(rows), blockers)
