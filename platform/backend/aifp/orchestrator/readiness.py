"""Production readiness before delivery (04 §10.8): after a build, the platform scores the new
version and fixes what holds it back, without asking anyone, until it meets the target.

- **When.** A ``build``, ``modernize`` or ``migrate`` run that completes with a new version
  (``checkpoint_end_id``) queues :data:`READINESS_JOB`; so does the end of a fix run this loop
  started. A person's own change (a ``feature`` run from the change chat) is scored by the
  Delivery page but starts no fixes. A maintainer or editor can also start the loop for the
  current version (:func:`start`), for a project built before it existed.
- **Scoring.** The job computes the scorecard of the version's commit (:mod:`aifp.scorecard`)
  and keeps it where the Delivery page reads it.
- **Fixing.** Below the target (project ``settings.readiness.target``, default
  :data:`DEFAULT_TARGET`) the job starts a ``feature`` run (trigger ``system``) whose request is
  the scorecard's findings, failures first and the heaviest first
  (:func:`aifp.scorecard.fixes.fix_request`). Its plan is approved without a person
  (``options.skip_plan_approval``) unless the project or organization settings require plan
  approval explicitly: that rule always wins. ``params.readiness`` holds the round, the target
  and the score the round starts from. The findings are the round's impact analysis: its plan
  starts fixing (:data:`aifp.agents.planner.READINESS_RULES`, no V10).
- **Stopping.** ``met``: the score reached the target. ``exhausted``: ``max_rounds`` rounds ran
  (default :data:`DEFAULT_ROUNDS`). ``stalled``: a round raised the score by less than
  :data:`MIN_GAIN`. ``failed``: fix rounds failed :data:`MAX_FAILED_ROUNDS` times (a failed round
  leaves the version as it was and is tried again from it), or the version could not be read.
  ``budget``: a budget is used up. ``busy``: another run was going on. ``off``:
  ``settings.readiness.auto`` is false (the version is still scored).
- **State.** The loop's state (target, rounds with each round's run, version and score, status)
  is a JSON document in the object store next to the scorecards; the scorecard API serves it.
"""

from __future__ import annotations

import json
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.db import tenant_transaction
from aifp.core.errors import ProblemCode, ProblemError, conflict
from aifp.core.objectstore import ObjectStore, project_key
from aifp.events import service as events
from aifp.iam.policy import ProjectPermission
from aifp.jobs import queue
from aifp.jobs.queue import Job
from aifp.jobs.worker import Handler, JobContext, PermanentJobError
from aifp.orchestrator import budgets
from aifp.orchestrator.models import ExecutionRun
from aifp.orchestrator.service import create_run
from aifp.orchestrator.states import NON_TERMINAL_RUN
from aifp.projects.service import ProjectAccess, require
from aifp.scorecard import fixes
from aifp.scorecard import service as scorecards
from aifp.workspace.service import WorkspaceError, WorkspaceService

log = structlog.get_logger(__name__)

READINESS_JOB = "readiness_review"
DEFAULT_TARGET = 8.5
# A build that checked its own work (aifp.scorecard.selfcheck) rarely needs a round: one, as a
# fallback, unless a project asks for more (settings.readiness.max_rounds).
DEFAULT_ROUNDS = 1
MAX_ROUNDS_CAP = 5
MIN_GAIN = 0.2
# Fix rounds that may fail (each tried again from the same version) before the loop stops.
MAX_FAILED_ROUNDS = 2
# Runs whose completion is a delivery: their version is scored and fixed up to the target.
LOOP_KINDS = frozenset({"build", "modernize", "migrate"})
MAX_STATE_BYTES = 256 * 1024
# Statuses after which nothing more happens until the next delivery or a manual start.
SETTLED = frozenset({"met", "exhausted", "stalled", "failed", "budget", "busy", "off"})


@dataclass(frozen=True, slots=True)
class Settings:
    auto: bool = True
    target: float = DEFAULT_TARGET
    max_rounds: int = DEFAULT_ROUNDS


def settings_of(project_settings: dict[str, Any] | None) -> Settings:
    """``settings.readiness`` of a project, every value checked; defaults where unset."""
    raw = (project_settings or {}).get("readiness")
    if not isinstance(raw, dict):
        return Settings()
    auto = raw.get("auto")
    return Settings(
        auto=auto if isinstance(auto, bool) else True,
        target=_target(raw.get("target")),
        max_rounds=_rounds(raw.get("max_rounds")),
    )


def _target(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or not 0 < value <= 10:
        return DEFAULT_TARGET
    return float(value)


def _rounds(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return DEFAULT_ROUNDS
    # Each round is a run that spends: never more than the cap, whatever the settings say.
    return min(value, MAX_ROUNDS_CAP)


def state_key(org_id: UUID, project_id: UUID) -> str:
    return project_key(org_id, project_id, "readiness", "state.json")


async def load_state(store: ObjectStore, org_id: UUID, project_id: UUID) -> dict[str, Any] | None:
    key = state_key(org_id, project_id)
    if not await store.exists(key):
        return None
    try:
        data = json.loads(await store.read_head(key, MAX_STATE_BYTES))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


async def _save_state(
    store: ObjectStore, org_id: UUID, project_id: UUID, state: dict[str, Any]
) -> None:
    state["updated_at"] = datetime.now(UTC).isoformat()
    with tempfile.TemporaryDirectory(prefix="aifp-readiness-") as tmp:
        path = Path(tmp) / "state.json"
        path.write_text(json.dumps(state), encoding="utf-8")
        await store.put_file(state_key(org_id, project_id), path, content_type="application/json")


async def after_run(session: AsyncSession, run: ExecutionRun) -> None:
    """Called as a run ends (in its transaction): queue the review of a delivered version, or
    of a fix round that ended either way."""
    fix_round = isinstance((run.params or {}).get("readiness"), dict)
    delivered = run.status == "completed" and run.checkpoint_end_id is not None
    if not (fix_round or (delivered and run.kind in LOOP_KINDS)):
        return
    await queue.enqueue(
        session,
        job_type=READINESS_JOB,
        payload={"run_id": str(run.id)},
        organization_id=run.organization_id,
        queue="default",
        dedupe_key=f"readiness:{run.id}",
        priority=45,
        max_attempts=3,
    )


async def start(session: AsyncSession, access: ProjectAccess, *, user_id: UUID) -> None:
    """Start the loop for the project's current version (a person asked): score it and fix it
    up to the target. Refused while a run is going on or without a version."""
    require(access, ProjectPermission.START_RUN)
    project = access.project
    version = await session.scalar(
        text("SELECT current_version_id FROM projects WHERE id = :p"), {"p": project.id}
    )
    if version is None:
        raise conflict(
            "The project has no validated version to score yet; build it first",
            ProblemCode.INVALID_STATE_TRANSITION,
        )
    active = await session.scalar(
        text(
            "SELECT run_no FROM execution_runs WHERE project_id = :p "
            "AND status = ANY(CAST(:s AS text[])) LIMIT 1"
        ),
        {"p": project.id, "s": [s.value for s in NON_TERMINAL_RUN]},
    )
    if active is not None:
        raise conflict(
            f"Run {active} is still going on; raise the readiness when it ends",
            ProblemCode.RUN_ALREADY_ACTIVE,
        )
    await queue.enqueue(
        session,
        job_type=READINESS_JOB,
        payload={"project_id": str(project.id), "requested_by": str(user_id)},
        organization_id=project.organization_id,
        queue="default",
        dedupe_key=f"readiness:start:{project.id}",
        priority=60,
        max_attempts=3,
    )
    await queue.notify_workers(session)


@dataclass(slots=True)
class _Inputs:
    project_id: UUID
    settings: Settings
    run: ExecutionRun | None
    version_id: UUID | None
    commit: str | None
    version_no: int | None
    requested_by: UUID | None


async def _inputs(session: AsyncSession, payload: dict[str, Any]) -> _Inputs | None:
    run: ExecutionRun | None = None
    if "run_id" in payload:
        run = await session.get(ExecutionRun, UUID(str(payload["run_id"])))
        if run is None:
            return None
        project_id = run.project_id
    else:
        project_id = UUID(str(payload["project_id"]))
    project = (
        await session.execute(
            text("SELECT settings, current_version_id FROM projects WHERE id = :p"),
            {"p": project_id},
        )
    ).one_or_none()
    if project is None:
        return None
    # A fix round that failed left the version as it was: the current one is what was delivered.
    version_id = (
        run.checkpoint_end_id
        if run is not None and run.status == "completed" and run.checkpoint_end_id is not None
        else project.current_version_id
    )
    commit: str | None = None
    version_no: int | None = None
    if version_id is not None:
        row = (
            await session.execute(
                text("SELECT commit_sha, version_no FROM project_versions WHERE id = :v"),
                {"v": version_id},
            )
        ).one_or_none()
        if row is not None:
            commit, version_no = str(row.commit_sha).strip(), row.version_no
    requested = payload.get("requested_by")
    return _Inputs(
        project_id=project_id,
        settings=settings_of(project.settings),
        run=run,
        version_id=version_id,
        commit=commit,
        version_no=version_no,
        requested_by=UUID(str(requested))
        if requested
        else (run.requested_by if run is not None else None),
    )


def _new_state(inputs: _Inputs, origin: str) -> dict[str, Any]:
    run = inputs.run
    return {
        "target": inputs.settings.target,
        "max_rounds": inputs.settings.max_rounds,
        "origin": origin,
        "origin_run_id": str(run.id) if run is not None else None,
        "origin_run_no": run.run_no if run is not None else None,
        "requested_by": str(inputs.requested_by) if inputs.requested_by else None,
        "started_at": datetime.now(UTC).isoformat(),
        "status": "scoring",
        "reason": None,
        "round": 0,
        "fix_run_id": None,
        "fix_run_no": None,
        "rounds": [],
    }


def decide(
    state: dict[str, Any],
    score: float,
    settings: Settings,
    has_findings: bool,
    *,
    retry: bool = False,
) -> str:
    """What the loop does after a round is scored: a settled status, or ``fix``. ``retry``: the
    last round failed and left the version as it was, so it is not judged on its gain."""
    if score >= float(state["target"]):
        return "met"
    if not settings.auto and state.get("origin") != "manual":
        return "off"
    if not has_findings or int(state["round"]) >= int(state["max_rounds"]):
        return "exhausted"
    rounds = state.get("rounds") or []
    if not retry and len(rounds) >= 2 and score < float(rounds[-2]["score"]) + MIN_GAIN:
        return "stalled"
    return "fix"


async def review(ctx: JobContext, org_id: UUID, payload: dict[str, Any]) -> dict[str, Any] | None:
    """One step of the loop; returns the state it saved (None when the job had nothing to do)."""
    store: ObjectStore = ctx.services["object_store"]
    workspace: WorkspaceService = ctx.services["workspace"]
    async with (
        ctx.app_sessions() as session,
        tenant_transaction(session, user_id=None, org_id=org_id),
    ):
        inputs = await _inputs(session, payload)
    if inputs is None:
        return None
    project_id = inputs.project_id
    run = inputs.run
    state = await load_state(store, org_id, project_id)
    job_id = payload.get("job_id")
    if state is not None and job_id is not None and state.get("job_id") == job_id:
        return None  # an earlier delivery of this job already took this step
    fix_round = run is not None and isinstance((run.params or {}).get("readiness"), dict)
    retry = False
    if fix_round:
        assert run is not None
        if state is None or state.get("fix_run_id") != str(run.id):
            return None  # a round of a loop that a newer delivery replaced
        state["fix_run_id"] = None
        if run.status != "completed":
            # The version stays as it was. One failed round is tried again from it (a fresh
            # plan); a second failure, or the last round failing, ends the loop.
            failures = int(state.get("failures") or 0) + 1
            state["failures"] = failures
            ended = f"Fix run #{run.run_no} ended {run.status}; the version stays as it was"
            if failures >= MAX_FAILED_ROUNDS or int(state["round"]) >= int(state["max_rounds"]):
                state.update(status="failed", reason=ended)
                await _save(ctx, org_id, project_id, state)
                return state
            state["reason"] = f"{ended}; trying again"
            retry = True
    else:
        state = _new_state(inputs, "manual" if run is None else "run")
    state["job_id"] = job_id
    if inputs.commit is None:
        state.update(status="failed", reason="The version could not be found")
        await _save(ctx, org_id, project_id, state)
        return state
    try:
        card = await scorecards.compute(workspace, store, org_id, project_id, inputs.commit)
    except WorkspaceError as exc:
        state.update(status="failed", reason=f"The version could not be read: {exc}")
        await _save(ctx, org_id, project_id, state)
        return state
    score = float(card.get("overall") or 0.0)
    if not retry:  # a failed round left no new version to score
        state["rounds"].append(
            {
                "round": int(state["round"]),
                "run_id": str(run.id) if run is not None else None,
                "run_no": run.run_no if run is not None else None,
                "version_no": inputs.version_no,
                "commit": inputs.commit,
                "score": score,
                "counts": card.get("counts") or {},
                "scored_at": datetime.now(UTC).isoformat(),
            }
        )
    action = decide(state, score, inputs.settings, bool(fixes.findings(card)), retry=retry)
    if action != "fix":
        state.update(status=action, reason=_reason(action, state, score))
        await _save(ctx, org_id, project_id, state)
        return state
    round_no = int(state["round"]) + 1
    request, named = fixes.fix_request(
        card, target=float(state["target"]), round_no=round_no, max_rounds=int(state["max_rounds"])
    )
    params: dict[str, Any] = {
        "prompt": request,
        "constraints": list(fixes.CONSTRAINTS),
        "regression": {"suites": ["unit"]},
        "base_version_id": str(inputs.version_id),
        "options": {"skip_plan_approval": True},
        "readiness": {
            "round": round_no,
            "target": float(state["target"]),
            "from_score": score,
            "commit": inputs.commit,
            "findings": named,
        },
    }
    try:
        async with (
            ctx.app_sessions() as session,
            tenant_transaction(session, user_id=None, org_id=org_id),
        ):
            await budgets.require_room(
                session, organization_id=org_id, project_id=project_id, approval_path=True
            )
            fix = await create_run(
                session,
                organization_id=org_id,
                project_id=project_id,
                kind="feature",
                params=params,
                requested_by=inputs.requested_by,
                trigger="system",
            )
            fix.parent_run_id = run.id if run is not None else None
            fix_id, fix_no = fix.id, fix.run_no
    except ProblemError as exc:
        busy = exc.problem.code == ProblemCode.RUN_ALREADY_ACTIVE
        status = "busy" if busy else "budget"
        state.update(status=status, reason=_reason(status, state, score, str(exc.problem.detail)))
        await _save(ctx, org_id, project_id, state)
        return state
    state.update(
        status="fixing",
        reason=state.get("reason") if retry else None,
        round=round_no,
        fix_run_id=str(fix_id),
        fix_run_no=fix_no,
    )
    await _save(ctx, org_id, project_id, state)
    log.info(
        "readiness.fixing",
        project_id=str(project_id),
        round=round_no,
        score=score,
        target=state["target"],
        run_no=fix_no,
        findings=named,
    )
    return state


def _reason(status: str, state: dict[str, Any], score: float, detail: str = "") -> str:
    target = state["target"]
    rounds = int(state["round"])
    if status == "met":
        return f"{score} meets the target of {target}"
    if status == "off":
        return f"{score} is under the target of {target}; automatic fixes are off for this project"
    if status == "exhausted":
        return (
            f"{score} after {rounds} fix round{'s' if rounds != 1 else ''}; the target is {target}"
            if rounds
            else f"{score}: no finding the agents could fix; the target is {target}"
        )
    if status == "stalled":
        return f"Round {rounds} did not raise the score enough ({score}); the target is {target}"
    if status == "busy":
        return f"{score}: another run was going on, so no fixes were started ({detail})"
    if status == "budget":
        return f"{score}: no fixes were started because a budget is used up ({detail})"
    return detail


async def _save(ctx: JobContext, org_id: UUID, project_id: UUID, state: dict[str, Any]) -> None:
    await _save_state(ctx.services["object_store"], org_id, project_id, state)
    # The pages follow project events: the Delivery page reads the scorecard again.
    async with (
        ctx.app_sessions() as session,
        tenant_transaction(session, user_id=None, org_id=org_id),
    ):
        await events.emit(
            session,
            organization_id=org_id,
            project_id=project_id,
            type="project.updated",
            data={
                "readiness": {
                    "status": state.get("status"),
                    "round": state.get("round"),
                    "target": state.get("target"),
                    "score": (state.get("rounds") or [{}])[-1].get("score"),
                }
            },
        )


async def readiness_review(job: Job, ctx: JobContext) -> None:
    if job.organization_id is None:
        msg = f"{READINESS_JOB} jobs are organization-scoped"
        raise PermanentJobError(msg)
    if "object_store" not in ctx.services or "workspace" not in ctx.services:
        msg = "this worker has no object store or workspace"
        raise PermanentJobError(msg)
    await review(ctx, job.organization_id, {**job.payload, "job_id": job.id})


HANDLERS: dict[str, Handler] = {READINESS_JOB: readiness_review}
