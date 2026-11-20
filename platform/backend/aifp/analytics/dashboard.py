"""The organization dashboard's numbers (13 §2.4): one read model over rows that already exist.

Only projects the caller can see contribute: every project for owners and admins, otherwise the
organization-visible ones and those the caller is a member of. Nothing is estimated or
synthesised; a rate with nothing behind it is ``None``.

- ``agents.running``: attempts in status ``running`` right now.
- ``executions.failed``: attempts that ended ``failed`` in the window.
- ``success_rate``: completed runs / finished runs (completed + failed + budget_exhausted) that
  finished in the window.
- ``build_success_rate``: ``compile`` and ``build`` gate results that passed / those that passed
  or failed, in the window.
- ``test_pass_rate``: passed tests / total tests over the window's test runs.
- ``tokens`` and ``cost``: the usage ledger; ``None`` for callers without ``org:view_costs``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.iam.grants import scope_for
from aifp.iam.policy import OrgPermission, OrgRole, org_can
from aifp.iam.service import membership_role, require_org

WINDOWS = {"7d": 7, "30d": 30, "90d": 90}
ACTIVE = (
    "analyzing", "planning", "architecture_ready", "developing", "integrating", "testing",
    "debugging", "reviewing",
)  # fmt: skip
ACTIVITY_TYPES = (
    "run.created",
    "run.status_changed",
    "run.plan_ready",
    "approval.requested",
    "question.asked",
    "project.checkpoint_created",
    "document.uploaded",
    "export.status_changed",
)
RECENT_ACTIVITY = 12
RECENT_PROJECTS = 6
SUCCESS_DEFINITION = "completed runs / finished runs (completed+failed+budget_exhausted)"
BUILD_DEFINITION = "compile and build gates passed / those that passed or failed"
TEST_DEFINITION = "tests passed / tests run"


@dataclass(frozen=True, slots=True)
class Rate:
    value: float | None
    definition: str
    window: str
    sample: int


@dataclass(frozen=True, slots=True)
class Dashboard:
    window: str
    projects: dict[str, int]
    agents_running: int
    executions_failed: int
    success_rate: Rate
    build_success_rate: Rate
    test_pass_rate: Rate
    tokens: dict[str, int] | None
    cost: dict[str, Decimal | None] | None
    recent_activity: list[dict[str, Any]]
    recent_projects: list[dict[str, Any]]


def _rate(passed: int, total: int, definition: str, window: str) -> Rate:
    return Rate(round(passed / total, 4) if total else None, definition, window, total)


def _words(value: Any) -> str:
    return str(value or "").replace("_", " ")


def summarize(event_type: str, payload: dict[str, Any]) -> str:
    """One line for an activity row, from the event's own fields."""
    run = f"run #{payload['run_no']}" if payload.get("run_no") is not None else "run"
    if event_type == "run.created":
        return f"{_words(payload.get('kind')).capitalize() or 'A'} {run} started"
    if event_type == "run.status_changed":
        return f"{run.capitalize()} is {_words(payload.get('to')) or 'updated'}"
    if event_type == "run.plan_ready":
        tasks = payload.get("tasks")
        return f"Plan ready for {run}" + (f": {tasks} tasks" if tasks is not None else "")
    if event_type == "approval.requested":
        return f"Approval needed: {payload.get('title') or _words(payload.get('kind'))}"
    if event_type == "question.asked":
        return "An agent asked a question"
    if event_type == "project.checkpoint_created":
        number = payload.get("version_no")
        return f"Checkpoint v{number} created" if number is not None else "Checkpoint created"
    if event_type == "document.uploaded":
        return f"Document uploaded: {payload.get('filename') or 'file'}"
    if event_type == "export.status_changed":
        return f"Export {_words(payload.get('kind')) or 'job'} is {_words(payload.get('to'))}"
    return _words(event_type.replace(".", " ")).capitalize()


async def visible_projects(
    session: AsyncSession, *, user_id: UUID, org_id: UUID
) -> tuple[OrgRole, list[dict[str, Any]]]:
    """The caller's organization role and the projects they can see, most active first: every
    project for owners and admins, otherwise the organization-visible ones and their own."""
    _, role = await require_org(session, user_id, org_id, OrgPermission.VIEW)
    seeing = role
    if scope_for(session, user_id) is not None:
        # Project visibility derives from the uncapped membership (13 §1.3).
        seeing = await membership_role(session, user_id, org_id) or role
    sees_all = seeing in {OrgRole.OWNER, OrgRole.ADMIN}
    visible = [
        dict(r._mapping)
        for r in await session.execute(
            text(
                "SELECT p.id, p.name, p.mode, p.status, p.last_activity_at FROM projects p "
                "WHERE p.organization_id = :o AND p.deleted_at IS NULL AND (:all "
                "OR p.visibility = 'organization' OR EXISTS (SELECT 1 FROM project_members m "
                "WHERE m.project_id = p.id AND m.user_id = :u)) "
                "ORDER BY p.last_activity_at DESC, p.id DESC"
            ),
            {"o": org_id, "u": user_id, "all": sees_all},
        )
    ]
    return role, visible


async def org_dashboard(
    session: AsyncSession, *, user_id: UUID, org_id: UUID, window: str = "30d"
) -> Dashboard:
    role, visible = await visible_projects(session, user_id=user_id, org_id=org_id)
    costs = org_can(role, OrgPermission.VIEW_COSTS)
    now = datetime.now(UTC)
    since = now - timedelta(days=WINDOWS[window])
    month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    ids = [p["id"] for p in visible]
    statuses = [p["status"] for p in visible]
    projects = {
        "total": len(visible),
        "active": sum(1 for s in statuses if s in ACTIVE),
        "completed": statuses.count("completed"),
        "failed": statuses.count("failed"),
        "paused": statuses.count("paused"),
    }
    params = {"ids": ids, "since": since}

    async def one(sql: str, extra: dict[str, Any] | None = None) -> Any:
        return (await session.execute(text(sql), {**params, **(extra or {})})).one()

    attempts = await one(
        "SELECT count(*) FILTER (WHERE status = 'running') AS running, "
        "count(*) FILTER (WHERE status = 'failed' AND completed_at >= :since) AS failed "
        "FROM agent_executions WHERE project_id = ANY(CAST(:ids AS uuid[]))"
    )
    runs = await one(
        "SELECT count(*) FILTER (WHERE status = 'completed') AS completed, count(*) AS finished "
        "FROM execution_runs WHERE project_id = ANY(CAST(:ids AS uuid[])) "
        "AND status IN ('completed', 'failed', 'budget_exhausted') AND completed_at >= :since"
    )
    builds = await one(
        "SELECT count(*) FILTER (WHERE status = 'pass') AS passed, count(*) AS total "
        "FROM quality_gate_results WHERE project_id = ANY(CAST(:ids AS uuid[])) "
        "AND gate_type IN ('compile', 'build') AND status IN ('pass', 'fail') "
        "AND created_at >= :since"
    )
    tests = await one(
        "SELECT COALESCE(sum(tests_passed), 0) AS passed, COALESCE(sum(tests_total), 0) AS total "
        "FROM test_runs WHERE project_id = ANY(CAST(:ids AS uuid[])) "
        "AND tests_total IS NOT NULL AND tests_passed IS NOT NULL AND created_at >= :since"
    )

    tokens: dict[str, int] | None = None
    cost: dict[str, Decimal | None] | None = None
    if costs:
        used = await one(
            "SELECT COALESCE(sum(input_tokens), 0) AS input, "
            "COALESCE(sum(output_tokens), 0) AS output, "
            "COALESCE(sum(cache_read_input_tokens), 0) AS cache_read, "
            "COALESCE(sum(cost_usd), 0) AS usd FROM model_usage WHERE organization_id = :o "
            "AND project_id = ANY(CAST(:ids AS uuid[])) AND created_at >= :since",
            {"o": org_id},
        )
        month_usd = await session.scalar(
            text(
                "SELECT COALESCE(sum(cost_usd), 0) FROM model_usage WHERE organization_id = :o "
                "AND project_id = ANY(CAST(:ids AS uuid[])) AND created_at >= :month"
            ),
            {"o": org_id, "ids": ids, "month": month},
        )
        limit = await session.scalar(
            text(
                "SELECT limit_usd FROM budgets WHERE organization_id = :o "
                "AND scope_type = 'organization' ORDER BY period_start DESC NULLS LAST LIMIT 1"
            ),
            {"o": org_id},
        )
        tokens = {
            "input": int(used.input),
            "output": int(used.output),
            "cache_read": int(used.cache_read),
        }
        cost = {
            "window_usd": Decimal(used.usd),
            "month_to_date_usd": Decimal(month_usd or 0),
            "org_budget_limit_usd": limit,
        }

    names = {p["id"]: p["name"] for p in visible}
    events = await session.execute(
        text(
            "SELECT id, project_id, type, payload, created_at FROM run_events "
            "WHERE project_id = ANY(CAST(:ids AS uuid[])) AND type = ANY(CAST(:types AS text[])) "
            "AND created_at >= :since ORDER BY id DESC LIMIT :n"
        ),
        {**params, "types": list(ACTIVITY_TYPES), "n": RECENT_ACTIVITY},
    )
    recent_activity = [
        {
            "id": e.id,
            "type": e.type,
            "project": {"id": e.project_id, "name": names.get(e.project_id, "")},
            "summary": summarize(e.type, e.payload),
            "created_at": e.created_at,
        }
        for e in events
    ]
    return Dashboard(
        window=window,
        projects=projects,
        agents_running=int(attempts.running),
        executions_failed=int(attempts.failed),
        success_rate=_rate(int(runs.completed), int(runs.finished), SUCCESS_DEFINITION, window),
        build_success_rate=_rate(int(builds.passed), int(builds.total), BUILD_DEFINITION, window),
        test_pass_rate=_rate(int(tests.passed), int(tests.total), TEST_DEFINITION, window),
        tokens=tokens,
        cost=cost,
        recent_activity=recent_activity,
        recent_projects=visible[:RECENT_PROJECTS],
    )
