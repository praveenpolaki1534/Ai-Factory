"""The nightly golden build: a small fixed project built end to end every night, so a broken
platform or starter kit is found by the platform and never first by a client.

- **What.** A dedicated project ("Golden build", ``settings.golden``) in the organization named by
  ``AIFP_GOLDEN_BUILD_ORGANIZATION``, on the platform's default stack (FastAPI, React,
  PostgreSQL), so it starts from the ``fastapi-react`` starter kit. Each night a ``build`` run
  (trigger ``system``) builds :data:`SPEC`: three features, sign-in, a tasks list with create and
  edit, and a simple board. Its plan is approved without a person (``options.skip_plan_approval``;
  the project's own ``require_plan_approval: false`` wins over an organization that requires
  approval, as the golden build has nobody to wait for). The readiness loop scores the delivery
  but starts no fix rounds (``settings.readiness.auto: false``): the build is measured as the kit
  and platform deliver it.
- **When.** The worker's maintenance (:func:`schedule`, every few minutes on one worker) queues
  :data:`GOLDEN_JOB` once the local hour reaches ``AIFP_GOLDEN_BUILD_HOUR`` (and for up to
  :data:`CATCH_UP_HOURS` after it, for a worker that was down), once per day, and while a golden
  run is in progress, to record how it ended. ``python -m aifp.manage golden-build`` starts one
  now, whatever the hour.
- **Outcome.** The job records each finished run in ``settings.golden.runs`` (newest last, the
  last :data:`MAX_HISTORY`): ``passed`` with the readiness score of the delivered version
  (:mod:`aifp.scorecard`, computed once per commit), or ``failed`` with the reason, a
  ``golden.failed`` event on the project and an error log line ``golden_build.failed``. A night
  that cannot start (a run still going on, no budget) is ``skipped``, with a warning.

The state lives in the project's settings (JSON): no table of its own.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.core.db import tenant_transaction
from aifp.core.errors import ProblemError
from aifp.core.ids import uuid7
from aifp.core.logging import get_logger
from aifp.core.objectstore import ObjectStore
from aifp.core.settings import Settings
from aifp.events import service as events
from aifp.iam import audit
from aifp.iam.audit import RequestMeta
from aifp.jobs import queue
from aifp.jobs.queue import Job
from aifp.jobs.worker import Handler, JobContext, MaintenanceTask, PermanentJobError
from aifp.orchestrator import budgets
from aifp.orchestrator.service import create_run
from aifp.orchestrator.states import TERMINAL_RUN
from aifp.projects.models import Project
from aifp.scorecard import service as scorecards
from aifp.workspace.service import WorkspaceError, WorkspaceService

log = get_logger(__name__)

GOLDEN_JOB = "golden_build"
SETTINGS_KEY = "golden"  # marks the golden project and holds its history
PROJECT_NAME = "Golden build"
PROJECT_SLUG = "golden-build"
DESCRIPTION = (
    "The platform's nightly golden build: a small fixed application built end to end every night "
    "from the fastapi-react starter kit, to prove the platform and the kit still work."
)
TECH_STACK: dict[str, Any] = {
    "backend": {"language": "python", "framework": "fastapi"},
    "frontend": {"language": "typescript", "framework": "react"},
    "database": {"engine": "postgresql"},
}
SPEC = """Build "Golden Tasks", a small team task tracker. Three features, nothing more:

1. Sign-in: people sign in with their email and password and sign out; every other screen needs
   a signed-in person.
2. Tasks list: a table of tasks (title, description, status To do / In progress / Done, due
   date). A person creates a task in a form and edits it from the list; the title is required.
3. Board: a simple board with one column per status showing the tasks' cards; moving a task to
   another column changes its status.

Keep it small and production-shaped: no extra features, no external services."""
MAX_HISTORY = 30
CATCH_UP_HOURS = 3  # a worker down at the hour still starts the night's build this long after
SCHEDULE_INTERVAL_S = 300.0
SCHEDULE_LOCK_KEY = 0x41494650_000D  # its own: 0008 is sandbox_orphans (P10 slice 18)
_PROJECT_LOCK = 0x4746  # 'GF': pg_advisory_xact_lock(class, hashtext(org)) for the creation
SETTLED = frozenset({"passed", "failed", "skipped"})
_META = RequestMeta()


def due(golden: Mapping[str, Any], now: datetime, hour: int) -> str | None:
    """The local day (ISO date) a nightly build is due for at ``now``, or None: the local hour is
    ``hour`` or up to :data:`CATCH_UP_HOURS` after it, and none started that day yet."""
    local = now.astimezone()
    if not hour <= local.hour < hour + CATCH_UP_HOURS:
        return None
    day = local.date().isoformat()
    return None if golden.get("last_day") == day else day


def pending(golden: Mapping[str, Any]) -> bool:
    """Whether a golden run was started and its outcome is not recorded yet."""
    return any(_runs(golden, "running"))


def _runs(golden: Mapping[str, Any], status: str | None = None) -> list[dict[str, Any]]:
    runs = golden.get("runs")
    entries = [r for r in runs if isinstance(r, dict)] if isinstance(runs, list) else []
    return [r for r in entries if status is None or r.get("status") == status]


def _now() -> str:
    return datetime.now(UTC).isoformat()


# --- scheduling (the worker's maintenance, system session) ---------------------------------------


async def organization_id(session: AsyncSession, value: str) -> UUID | None:
    """The organization a setting names, by id or slug; None when there is no such live one."""
    try:
        wanted: UUID | None = UUID(value.strip())
    except ValueError:
        wanted = None
    found: UUID | None = await session.scalar(
        text(
            "SELECT id FROM organizations WHERE deleted_at IS NULL AND "
            "(id = CAST(:id AS uuid) OR (CAST(:id AS uuid) IS NULL AND lower(slug) = :slug))"
        ),
        {"id": wanted, "slug": value.strip().lower()},
    )
    return found


async def _golden_of(session: AsyncSession, org_id: UUID) -> tuple[UUID, dict[str, Any]] | None:
    row = (
        await session.execute(
            text(
                "SELECT id, settings -> 'golden' AS golden FROM projects "
                "WHERE organization_id = :o AND deleted_at IS NULL "
                "AND settings -> 'golden' IS NOT NULL ORDER BY created_at LIMIT 1"
            ),
            {"o": org_id},
        )
    ).one_or_none()
    if row is None:
        return None
    return row.id, dict(row.golden) if isinstance(row.golden, dict) else {}


async def schedule(
    session: AsyncSession, settings: Settings, *, now: datetime | None = None
) -> int:
    """Queue the golden job when the night's build is due or a golden run's outcome is still to
    be recorded. Runs in the maintenance's system session, so the organization is filtered
    explicitly. Returns 1 when a job was queued."""
    if not settings.golden_build_enabled:
        return 0
    if not settings.golden_build_organization:
        log.warning("golden_build.no_organization", setting="AIFP_GOLDEN_BUILD_ORGANIZATION")
        return 0
    org_id = await organization_id(session, settings.golden_build_organization)
    if org_id is None:
        log.warning("golden_build.unknown_organization", value=settings.golden_build_organization)
        return 0
    found = await _golden_of(session, org_id)
    golden = found[1] if found is not None else {}
    day = due(golden, now or datetime.now(UTC), settings.golden_build_hour)
    if day is None and not pending(golden):
        return 0
    queued = await queue.enqueue(
        session,
        job_type=GOLDEN_JOB,
        payload={"day": day},
        organization_id=org_id,
        queue="default",
        dedupe_key=f"golden:{org_id}",
        priority=30,
        max_attempts=3,
    )
    return int(queued)


def schedule_task(settings: Settings) -> MaintenanceTask:
    """The worker's periodic check (:func:`schedule`)."""

    async def run(session: AsyncSession) -> int:
        return await schedule(session, settings)

    return MaintenanceTask(
        name="golden_build",
        lock_key=SCHEDULE_LOCK_KEY,
        interval_s=SCHEDULE_INTERVAL_S,
        run=run,
        routine=True,
    )


# --- the job ------------------------------------------------------------------------------------


async def ensure_project(sessions: async_sessionmaker[AsyncSession], org_id: UUID) -> UUID:
    """The organization's golden project, created the first time (idempotent: one per
    organization, created under an advisory lock so two callers never make two)."""
    async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org_id):
        await session.execute(
            text("SELECT pg_advisory_xact_lock(:c, hashtext(:o))"),
            {"c": _PROJECT_LOCK, "o": str(org_id)},
        )
        found = await _golden_of(session, org_id)
        if found is not None:
            return found[0]
        taken = await session.scalar(
            text(
                "SELECT 1 FROM projects WHERE organization_id = :o AND slug = :s "
                "AND deleted_at IS NULL"
            ),
            {"o": org_id, "s": PROJECT_SLUG},
        )
        project = Project(
            id=uuid7(),
            organization_id=org_id,
            name=PROJECT_NAME,
            slug=f"{PROJECT_SLUG}-{uuid7().hex[-6:]}" if taken else PROJECT_SLUG,
            description=DESCRIPTION,
            mode="build",
            tech_stack=TECH_STACK,
            visibility="organization",
            settings={
                SETTINGS_KEY: {"runs": [], "created_at": _now()},
                # Scored, never fixed: the build is measured as the platform and kit deliver it.
                "readiness": {"auto": False},
                # Nobody approves at night; the project's own rule wins over the organization's.
                "require_plan_approval": False,
                "starter_kit": True,
            },
            created_by=None,
        )
        session.add(project)
        await session.flush()
        await audit.record(
            session,
            action="project.create",
            meta=_META,
            actor_id="aifp.golden",
            actor_type="system",
            organization_id=org_id,
            project_id=project.id,
            target_type="project",
            target_id=project.id,
            details={"name": PROJECT_NAME, "mode": "build", "golden": True},
        )
        log.info("golden_build.project_created", organization_id=str(org_id), project=project.id)
        return project.id


async def _save(session: AsyncSession, project_id: UUID, golden: dict[str, Any]) -> None:
    golden["runs"] = _runs(golden)[-MAX_HISTORY:]
    golden["updated_at"] = _now()
    await session.execute(
        text(
            "UPDATE projects SET settings = jsonb_set(settings, CAST(:path AS text[]), "
            "CAST(:golden AS jsonb)) WHERE id = :p"
        ),
        {"p": project_id, "path": [SETTINGS_KEY], "golden": _json(golden)},
    )


def _json(value: Any) -> str:
    return json.dumps(value, default=str)


async def _locked(session: AsyncSession, project_id: UUID) -> dict[str, Any]:
    golden = await session.scalar(
        text("SELECT settings -> 'golden' FROM projects WHERE id = :p FOR UPDATE"),
        {"p": project_id},
    )
    return dict(golden) if isinstance(golden, dict) else {"runs": []}


async def record_outcomes(
    sessions: async_sessionmaker[AsyncSession],
    org_id: UUID,
    project_id: UUID,
    *,
    store: ObjectStore | None,
    workspace: WorkspaceService | None,
) -> list[dict[str, Any]]:
    """Record how the golden runs that ended since the last look ended. Returns the entries it
    settled."""
    async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org_id):
        golden = await _locked(session, project_id)
        running = {str(r.get("run_id")) for r in _runs(golden, "running")}
        if not running:
            return []
        rows = (
            await session.execute(
                text(
                    "SELECT r.id, r.run_no, r.status, r.failure_reason, r.cancel_reason, r.error, "
                    "v.commit_sha FROM execution_runs r "
                    "LEFT JOIN project_versions v ON v.id = r.checkpoint_end_id "
                    "WHERE r.project_id = :p AND r.id = ANY(CAST(:ids AS uuid[]))"
                ),
                {"p": project_id, "ids": sorted(running)},
            )
        ).all()
    ended = {str(r.id): r for r in rows if r.status in {s.value for s in TERMINAL_RUN}}
    if not ended:
        return []
    scores: dict[str, tuple[float | None, str | None]] = {}
    for run_id, row in ended.items():
        if row.status != "completed":
            continue
        commit = str(row.commit_sha).strip() if row.commit_sha else None
        if commit is None:
            scores[run_id] = (None, "the run delivered no version to score")
        elif store is None or workspace is None:
            scores[run_id] = (None, "this process cannot read the code to score it")
        else:
            try:
                card = await scorecards.compute(workspace, store, org_id, project_id, commit)
                scores[run_id] = (float(card.get("overall") or 0.0), None)
            except WorkspaceError as exc:
                scores[run_id] = (None, f"the version could not be scored: {exc}")
    settled: list[dict[str, Any]] = []
    async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org_id):
        golden = await _locked(session, project_id)
        for entry in _runs(golden, "running"):
            if str(entry.get("run_id")) not in ended:
                continue  # still going on, or recorded by an earlier delivery of this job
            row = ended[str(entry.get("run_id"))]
            entry.update(run_status=row.status, finished_at=_now())
            if row.status == "completed":
                score, why = scores.get(str(row.id), (None, None))
                entry.update(status="passed", readiness_score=score, score_note=why)
                golden["last_passed"] = {"run_no": row.run_no, "score": score, "at": _now()}
                log.info("golden_build.passed", run_no=row.run_no, readiness_score=score)
            else:
                reason = _failure(row)
                entry.update(status="failed", reason=reason)
                golden["last_failed"] = {"run_no": row.run_no, "reason": reason, "at": _now()}
                log.error(
                    "golden_build.failed",
                    organization_id=str(org_id),
                    project_id=str(project_id),
                    run_no=row.run_no,
                    status=row.status,
                    reason=reason,
                )
            await events.emit(
                session,
                organization_id=org_id,
                project_id=project_id,
                run_id=row.id,
                type=f"golden.{entry['status']}",
                data={k: v for k, v in entry.items() if k != "run_id"} | {"run_id": str(row.id)},
            )
            settled.append(dict(entry))
        await _save(session, project_id, golden)
    return settled


def _failure(row: Any) -> str:
    """Why a golden run did not complete, in one line."""
    error = row.error if isinstance(row.error, dict) else {}
    detail = error.get("message") or "; ".join(str(p) for p in (error.get("problems") or [])[:3])
    parts = [str(row.status)]
    if row.failure_reason:
        parts.append(str(row.failure_reason))
    if row.cancel_reason:
        parts.append(str(row.cancel_reason))
    if detail:
        parts.append(str(detail))
    return ": ".join(parts)[:500]


async def start(
    sessions: async_sessionmaker[AsyncSession],
    org_id: UUID,
    project_id: UUID,
    *,
    day: str,
    force: bool = False,
) -> dict[str, Any] | None:
    """Start the night's golden build (once per ``day`` unless ``force``). Returns the entry it
    recorded (``running``, or ``skipped`` with the reason), or None when the day had one."""
    async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org_id):
        golden = await _locked(session, project_id)
        if golden.get("last_day") == day and not force:
            return None
        entry: dict[str, Any] = {"day": day, "started_at": _now()}
        try:
            await budgets.require_room(
                session, organization_id=org_id, project_id=project_id, approval_path=True
            )
            run = await create_run(
                session,
                organization_id=org_id,
                project_id=project_id,
                kind="build",
                params={
                    "prompt": SPEC,
                    "options": {"skip_plan_approval": True},
                    "golden": {"day": day},
                },
                trigger="system",
            )
        except ProblemError as exc:
            reason = str(exc.problem.detail or exc.problem.title or exc)[:500]
            entry.update(status="skipped", reason=reason)
            log.warning("golden_build.skipped", organization_id=str(org_id), reason=reason)
            await events.emit(
                session,
                organization_id=org_id,
                project_id=project_id,
                type="golden.skipped",
                data=dict(entry),
            )
        else:
            entry.update(status="running", run_id=str(run.id), run_no=run.run_no)
            log.info("golden_build.started", organization_id=str(org_id), run_no=run.run_no)
            await events.emit(
                session,
                organization_id=org_id,
                project_id=project_id,
                run_id=run.id,
                type="golden.started",
                data=dict(entry),
            )
        golden["last_day"] = day
        golden["runs"] = [*_runs(golden), entry]
        await _save(session, project_id, golden)
        return entry


async def nightly(
    sessions: async_sessionmaker[AsyncSession],
    org_id: UUID,
    *,
    day: str | None,
    store: ObjectStore | None,
    workspace: WorkspaceService | None,
    force: bool = False,
) -> dict[str, Any]:
    """One step: the golden project made when missing, finished runs recorded, then the day's
    build started when ``day`` is given. Returns ``{project_id, settled, started}``."""
    project_id = await ensure_project(sessions, org_id)
    settled = await record_outcomes(sessions, org_id, project_id, store=store, workspace=workspace)
    started = None
    if day is not None:
        started = await start(sessions, org_id, project_id, day=day, force=force)
    return {"project_id": str(project_id), "settled": settled, "started": started}


async def golden_build(job: Job, ctx: JobContext) -> None:
    if job.organization_id is None:
        msg = "golden_build jobs are organization-scoped"
        raise PermanentJobError(msg)
    day = job.payload.get("day")
    await nightly(
        ctx.app_sessions,
        job.organization_id,
        day=str(day) if day else None,
        store=ctx.services.get("object_store"),
        workspace=ctx.services.get("workspace"),
    )


def today() -> str:
    """The worker's local date, as the golden history names days."""
    return datetime.now(UTC).astimezone().date().isoformat()


HANDLERS: dict[str, Handler] = {GOLDEN_JOB: golden_build}
