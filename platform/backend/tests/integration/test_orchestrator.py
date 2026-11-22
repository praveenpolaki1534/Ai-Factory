"""Orchestrator against PostgreSQL (08 §A2-A11, 05 §4.4, 13 §2.10-2.11): run lifecycle, retries
and stagnation, propagation and manual retry, cancel, pause/resume, wall clock, concurrency
limits, the run_orchestrate job and the API.

Time is virtual: every tick gets an explicit ``now``.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any, TypeVar
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from aifp.core.db import create_sessionmaker, tenant_transaction
from aifp.core.errors import ProblemError
from aifp.jobs.worker import JobContext, Worker, WorkerConfig
from aifp.orchestrator import jobs, replan, service
from aifp.orchestrator.models import ExecutionRun, ExecutionTask, FileLease
from aifp.orchestrator.plan import validate
from aifp.orchestrator.replan import TriageReport
from aifp.orchestrator.service import AttemptOutcome
from aifp.orchestrator.tick import Limits, TickResult, tick
from tests.integration.conftest import ApiUser, Users, add_org_member, owner_sql

X = TypeVar("X")
# Anchored to the real clock: the worker test ticks at wall-clock time, so a fixed date would
# eventually exceed the run's wall-clock limit and cancel the run.
T0 = datetime.now(UTC).replace(microsecond=0)
SHA = "0123456789abcdef0123456789abcdef01234567"


@pytest.fixture
async def sessions(db_urls: tuple[str, str]) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(db_urls[0], pool_size=5)
    try:
        yield create_sessionmaker(engine)
    finally:
        await engine.dispose()


@pytest.fixture
async def system_sessions(system_url: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(system_url, pool_size=2)
    try:
        yield create_sessionmaker(engine)
    finally:
        await engine.dispose()


class Ctx:
    def __init__(self, sessions: async_sessionmaker[AsyncSession], user: ApiUser, project: UUID):
        self.sessions, self.user, self.project = sessions, user, project
        self.org = user.org_id

    async def tx(self, fn: Callable[[AsyncSession], Awaitable[X]]) -> X:
        async with self.sessions() as s, tenant_transaction(s, user_id=None, org_id=self.org):
            return await fn(s)

    async def run(self, **kw: Any) -> ExecutionRun:
        async def create(s: AsyncSession) -> ExecutionRun:
            return await service.create_run(
                s, organization_id=self.org, project_id=self.project, kind="build", **kw
            )

        return await self.tx(create)

    async def plan(self, run_id: UUID, graph: dict[str, Any]) -> None:
        async def insert(s: AsyncSession) -> None:
            run = await service.get_run(s, self.project, run_id, lock=True)
            await service.insert_plan(s, run, validate(graph))

        await self.tx(insert)

    async def tick(self, run_id: UUID, now: datetime) -> TickResult:
        return await self.tx(lambda s: tick(s, run_id, now=now))

    async def tasks(self, run_id: UUID) -> dict[str, ExecutionTask]:
        async def load(s: AsyncSession) -> dict[str, ExecutionTask]:
            rows = await s.scalars(select(ExecutionTask).where(ExecutionTask.run_id == run_id))
            return {t.task_key: t for t in rows}

        return await self.tx(load)

    async def outcome(self, run_id: UUID, key: str, outcome: AttemptOutcome, now: datetime) -> None:
        async def apply(s: AsyncSession) -> None:
            task = await s.scalar(
                select(ExecutionTask)
                .where(ExecutionTask.run_id == run_id, ExecutionTask.task_key == key)
                .with_for_update()
            )
            assert task is not None
            await service.record_outcome(s, task, outcome, now=now)

        await self.tx(apply)

    async def statuses(self, run_id: UUID) -> dict[str, str]:
        return {k: t.status for k, t in (await self.tasks(run_id)).items()}

    async def get_run(self, run_id: UUID) -> ExecutionRun:
        return await self.tx(lambda s: service.get_run(s, self.project, run_id))


async def setup(
    users: Users, sessions: async_sessionmaker[AsyncSession], email: str, name: str = "Shop"
) -> Ctx:
    user = await users.register(email, "Orchestra Co")
    return await project_ctx(user, sessions, name)


async def project_ctx(user: ApiUser, sessions: async_sessionmaker[AsyncSession], name: str) -> Ctx:
    response = await user.post("/api/v1/projects", json={"name": name, "mode": "build"})
    assert response.status_code == 201, response.text
    return Ctx(sessions, user, UUID(response.json()["id"]))


def task(key: str, **overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "key": key,
        "role": "backend_dev",
        "task_type": "implement_backend",
        "title": key,
        "spec": f"Do {key}.",
        "requirements": [],
        "owned_paths": [f"app/{key}/**"],
        "depends_on": [],
        "gates": ["unit_tests"],
        "priority": 50,
    }
    values.update(overrides)
    return values


def graph(*tasks: dict[str, Any]) -> dict[str, Any]:
    return {"schema_version": 1, "tasks": list(tasks), "checkpoints": []}


DONE = AttemptOutcome("completed", merged_commit=SHA)


# --- lifecycle --------------------------------------------------------------------------------


async def test_run_lifecycle_dispatches_by_dependencies_and_completes(
    users: Users, sessions: async_sessionmaker[AsyncSession], db_urls: tuple[str, str]
) -> None:
    ctx = await setup(users, sessions, "life@orch.test")
    owner = db_urls[1]
    run = await ctx.run(idempotency_key="k-1")
    assert (run.run_no, run.status, run.git_branch) == (1, "queued", "aif/run/1")
    again = await ctx.run(idempotency_key="k-1")
    assert again.id == run.id
    with pytest.raises(ProblemError) as busy:
        await ctx.run()
    assert busy.value.problem.code == "run_already_active"
    [job] = await owner_sql(owner, "SELECT job_type, queue, dedupe_key FROM jobs")
    assert tuple(job) == ("run_orchestrate", "orchestrator", str(run.id))

    result = await ctx.tick(run.id, T0)
    assert (result.status, result.active) == ("running", True)
    [proj] = await owner_sql(owner, "SELECT status FROM projects WHERE id = :p", {"p": ctx.project})
    assert proj[0] == "planning"

    await ctx.plan(
        run.id,
        graph(
            task(
                "scaffold",
                role="integrator",
                task_type="scaffold",
                owned_paths=["app/main.py"],
                estimate={"complexity": "s"},
            ),
            task("items", depends_on=["scaffold"]),
            task("users", depends_on=["scaffold"]),
            task(
                "tests",
                role="testing",
                task_type="generate_tests",
                owned_paths=["tests/**"],
                depends_on=["items", "users"],
            ),
            task("legacy", owned_paths=["legacy/**"], condition={"on_mode": ["modernize"]}),
        ),
    )
    first = await ctx.tick(run.id, T0 + timedelta(seconds=1))
    assert len(first.dispatched) == 1
    assert await ctx.statuses(run.id) == {
        "scaffold": "running",
        "items": "pending",
        "users": "pending",
        "tests": "pending",
        "legacy": "skipped",
    }
    jobs_rows = await owner_sql(
        owner,
        "SELECT dedupe_key, queue, payload->>'attempt_no' FROM jobs "
        "WHERE job_type = 'task_execute'",
    )
    scaffold = (await ctx.tasks(run.id))["scaffold"]
    assert [tuple(r) for r in jobs_rows] == [(f"{scaffold.id}:1:0", "agents", "1")]
    leases = await owner_sql(owner, "SELECT path_glob, released_at FROM file_leases")
    assert [tuple(r) for r in leases] == [("app/main.py", None)]

    await ctx.outcome(run.id, "scaffold", DONE, T0 + timedelta(seconds=2))
    second = await ctx.tick(run.id, T0 + timedelta(seconds=3))
    assert len(second.dispatched) == 2  # items and users in parallel: disjoint paths
    for key in ("items", "users"):
        await ctx.outcome(run.id, key, DONE, T0 + timedelta(seconds=4))
    await ctx.tick(run.id, T0 + timedelta(seconds=5))
    assert (await ctx.statuses(run.id))["tests"] == "running"
    await ctx.outcome(run.id, "tests", DONE, T0 + timedelta(seconds=6))
    final = await ctx.tick(run.id, T0 + timedelta(seconds=7))
    assert (final.status, final.active) == ("completed", False)

    done = await ctx.get_run(run.id)
    assert done.summary["tasks"]["by_status"] == {"completed": 4, "skipped": 1}
    assert done.phase is None
    [proj] = await owner_sql(owner, "SELECT status FROM projects WHERE id = :p", {"p": ctx.project})
    assert proj[0] == "completed"
    types = {r[0] for r in await owner_sql(owner, "SELECT type FROM run_events")}
    assert {
        "run.created",
        "run.status_changed",
        "run.plan_ready",
        "run.phase_changed",
        "task.created",
        "task.status_changed",
    } <= types
    open_leases = await owner_sql(
        owner, "SELECT count(*) FROM file_leases WHERE released_at IS NULL"
    )
    assert open_leases[0][0] == 0


async def test_retries_infra_backoff_stagnation_and_manual_retry(
    users: Users, sessions: async_sessionmaker[AsyncSession]
) -> None:
    ctx = await setup(users, sessions, "retry@orch.test")
    run = await ctx.run()
    await ctx.tick(run.id, T0)
    await ctx.plan(
        run.id,
        graph(
            task("api"),
            task("client", depends_on=["api"]),
            task("docs", owned_paths=["docs/**"], role="documentation", task_type="generate_docs"),
        ),
    )
    await ctx.tick(run.id, T0)
    failure = AttemptOutcome(
        "failed", error_class="tool_error", error={"message": "boom"}, fingerprint="f1"
    )
    await ctx.outcome(run.id, "api", failure, T0 + timedelta(seconds=1))
    api = (await ctx.tasks(run.id))["api"]
    assert api.status == "retrying"
    assert api.retry_at is not None
    assert (
        timedelta(seconds=10) <= api.retry_at - (T0 + timedelta(seconds=1)) <= timedelta(seconds=12)
    )

    await ctx.tick(run.id, T0 + timedelta(seconds=5))
    assert (await ctx.statuses(run.id))["api"] == "retrying"
    await ctx.tick(run.id, T0 + timedelta(seconds=13))
    api = (await ctx.tasks(run.id))["api"]
    assert (api.status, api.attempt_count) == ("running", 2)

    # An infrastructure failure does not consume the attempt.
    await ctx.outcome(
        run.id,
        "api",
        AttemptOutcome("infra", error_class="worker_lost"),
        T0 + timedelta(seconds=14),
    )
    api = (await ctx.tasks(run.id))["api"]
    assert (api.status, api.attempt_count, api.infra_retry_count) == ("retrying", 1, 1)
    # The infrastructure wait starts at 30 s (+/-25%), and the streak is kept.
    assert api.retry_at is not None
    wait = api.retry_at - (T0 + timedelta(seconds=14))
    assert timedelta(seconds=22.4) <= wait <= timedelta(seconds=37.6)
    assert api.last_error is not None
    assert (api.last_error["infra_retries"], api.last_error["retry_in_s"]) == (
        1,
        round(wait.total_seconds()),
    )
    await ctx.tick(run.id, T0 + timedelta(seconds=21))
    assert (await ctx.statuses(run.id))["api"] == "retrying"
    await ctx.tick(run.id, T0 + timedelta(seconds=52))
    api = (await ctx.tasks(run.id))["api"]
    assert (api.status, api.attempt_count) == ("running", 2)

    # The same fingerprint twice in a row: stagnation, no third paid attempt.
    await ctx.outcome(run.id, "api", failure, T0 + timedelta(seconds=62))
    await ctx.tick(run.id, T0 + timedelta(seconds=63))
    tasks = await ctx.tasks(run.id)
    assert (tasks["api"].status, tasks["api"].blocked_reason) == ("blocked", "stagnation")
    assert (tasks["client"].status, tasks["client"].blocked_reason) == (
        "blocked",
        "dependency_blocked:api",
    )
    assert tasks["docs"].status == "running"  # unrelated work continues

    async def reopen(s: AsyncSession) -> None:
        # Retrying the task that only waits on the failed one retries the failed one.
        current = await service.get_task(s, ctx.project, tasks["client"].id)
        await service.retry_task(s, current, note="Use the shared validator.")

    await ctx.tx(reopen)
    tasks = await ctx.tasks(run.id)
    assert (tasks["api"].status, tasks["client"].status) == ("ready", "pending")
    assert tasks["api"].spec["retry_note"] == "Use the shared validator."
    await ctx.tick(run.id, T0 + timedelta(seconds=64))
    assert (await ctx.tasks(run.id))["api"].attempt_count == 3
    for key in ("api", "docs"):
        await ctx.outcome(run.id, key, DONE, T0 + timedelta(seconds=65))
    await ctx.tick(run.id, T0 + timedelta(seconds=66))
    await ctx.outcome(run.id, "client", DONE, T0 + timedelta(seconds=67))
    assert (await ctx.tick(run.id, T0 + timedelta(seconds=68))).status == "completed"


async def test_failed_mandatory_task_fails_the_run(
    users: Users, sessions: async_sessionmaker[AsyncSession]
) -> None:
    ctx = await setup(users, sessions, "fail@orch.test")
    run = await ctx.run()
    await ctx.tick(run.id, T0)
    await ctx.plan(run.id, graph(task("api"), task("client", depends_on=["api"])))
    await ctx.tick(run.id, T0)
    fatal = AttemptOutcome("failed", error_class="output_invalid", retryable=False)
    await ctx.outcome(run.id, "api", fatal, T0)
    result = await ctx.tick(run.id, T0 + timedelta(seconds=1))
    assert result.status == "running"  # the stuck run is triaged first (04 §10.1)
    assert (await ctx.get_run(run.id)).summary["triage"]["pending"]["cause"] == "blocked_run"

    async def no_replan(s: AsyncSession) -> None:
        answer = TriageReport(decision="no_replan", summary="Nothing to change.")
        assert await replan.settle(s, run.id, 1, answer) == "no_replan"

    await ctx.tx(no_replan)
    result = await ctx.tick(run.id, T0 + timedelta(seconds=2))
    assert result.status == "failed"
    assert (await ctx.get_run(run.id)).failure_reason == "all_blocked"
    api = (await ctx.tasks(run.id))["api"]

    async def reopen(s: AsyncSession) -> None:
        await service.retry_task(s, await service.get_task(s, ctx.project, api.id))

    with pytest.raises(ProblemError):  # a terminal run cannot be retried into
        await ctx.tx(reopen)


# --- cancel, pause, wall clock ------------------------------------------------------------------


async def test_cancel_waits_for_running_attempts_then_forces(
    users: Users, sessions: async_sessionmaker[AsyncSession], db_urls: tuple[str, str]
) -> None:
    ctx = await setup(users, sessions, "cancel@orch.test")
    run = await ctx.run()
    await ctx.tick(run.id, T0)
    await ctx.plan(run.id, graph(task("one"), task("two", depends_on=["one"])))
    await ctx.tick(run.id, T0)

    async def cancel(s: AsyncSession) -> None:
        current = await service.get_run(s, ctx.project, run.id, lock=True)
        await service.request_cancel(s, current, "changed my mind")

    await ctx.tx(cancel)
    requested = (await ctx.get_run(run.id)).cancel_requested_at
    assert requested is not None
    soon = await ctx.tick(run.id, requested + timedelta(seconds=5))
    assert soon.active
    assert await ctx.statuses(run.id) == {"one": "running", "two": "cancelled"}
    later = await ctx.tick(run.id, requested + timedelta(seconds=31))
    assert (later.status, later.active) == ("cancelled", False)
    assert await ctx.statuses(run.id) == {"one": "cancelled", "two": "cancelled"}
    [proj] = await owner_sql(
        db_urls[1], "SELECT status FROM projects WHERE id = :p", {"p": ctx.project}
    )
    assert proj[0] == "created"
    open_leases = await owner_sql(
        db_urls[1], "SELECT count(*) FROM file_leases WHERE released_at IS NULL"
    )
    assert open_leases[0][0] == 0
    # The project accepts a new run now.
    assert (await ctx.run()).run_no == 2


async def test_soft_pause_drains_then_resume_and_pause_now(
    users: Users, sessions: async_sessionmaker[AsyncSession], db_urls: tuple[str, str]
) -> None:
    ctx = await setup(users, sessions, "pause@orch.test")
    run = await ctx.run()
    await ctx.tick(run.id, T0)
    await ctx.plan(run.id, graph(task("one"), task("two", depends_on=["one"])))
    await ctx.tick(run.id, T0)

    async def pause(s: AsyncSession, now_mode: bool = False) -> None:
        current = await service.get_run(s, ctx.project, run.id, lock=True)
        await service.request_pause(s, current, now_mode=now_mode)

    await ctx.tx(pause)
    still = await ctx.tick(run.id, T0 + timedelta(seconds=1))
    assert (still.status, still.active) == ("running", True)  # waits for the running attempt
    await ctx.outcome(run.id, "one", DONE, T0 + timedelta(seconds=2))
    paused = await ctx.tick(run.id, T0 + timedelta(seconds=3))
    assert (paused.status, paused.active) == ("paused", False)
    assert (await ctx.statuses(run.id))["two"] == "pending"  # nothing dispatched while pausing
    [proj] = await owner_sql(
        db_urls[1],
        "SELECT status, paused_from_status FROM projects WHERE id = :p",
        {"p": ctx.project},
    )
    assert tuple(proj) == ("paused", "developing")

    async def resume(s: AsyncSession) -> None:
        await service.resume(s, await service.get_run(s, ctx.project, run.id, lock=True))

    await ctx.tx(resume)
    await ctx.tick(run.id, T0 + timedelta(seconds=4))
    assert (await ctx.statuses(run.id))["two"] == "running"

    await ctx.tx(lambda s: pause(s, now_mode=True))
    now_paused = await ctx.tick(run.id, T0 + timedelta(seconds=5))
    assert now_paused.status == "paused"
    two = (await ctx.tasks(run.id))["two"]
    assert (two.status, two.attempt_count) == ("ready", 0)  # the interrupted attempt is not counted


async def test_wall_clock_fails_the_run(
    users: Users, sessions: async_sessionmaker[AsyncSession], db_urls: tuple[str, str]
) -> None:
    ctx = await setup(users, sessions, "clock@orch.test")
    run = await ctx.run()
    await owner_sql(
        db_urls[1], "UPDATE execution_runs SET wall_clock_limit_s = 60 WHERE id = :r", {"r": run.id}
    )
    await ctx.tick(run.id, T0)
    await ctx.plan(run.id, graph(task("slow")))
    await ctx.tick(run.id, T0 + timedelta(seconds=1))
    grace = await ctx.tick(run.id, T0 + timedelta(seconds=61))
    assert grace.active
    over = await ctx.tick(run.id, T0 + timedelta(seconds=92))
    assert over.status == "failed"
    assert (await ctx.get_run(run.id)).failure_reason == "wall_clock_exceeded"


async def test_project_and_org_concurrency_limits(
    users: Users, sessions: async_sessionmaker[AsyncSession]
) -> None:
    first = await setup(users, sessions, "limits@orch.test", "One")
    second = await project_ctx(first.user, sessions, "Two")
    third = await project_ctx(first.user, sessions, "Three")
    six = graph(*(task(f"t{i}", owned_paths=[f"m{i}/**"]) for i in range(6)))
    dispatched = []
    for ctx in (first, second, third):
        run = await ctx.run()
        await ctx.tick(run.id, T0)
        await ctx.plan(run.id, six)
        dispatched.append(len((await ctx.tick(run.id, T0)).dispatched))
    assert dispatched == [4, 4, 0]  # 4 per project, 8 per organization


# --- job and API --------------------------------------------------------------------------------


async def test_run_orchestrate_job_ticks_until_the_run_is_idle(
    users: Users,
    sessions: async_sessionmaker[AsyncSession],
    system_sessions: async_sessionmaker[AsyncSession],
) -> None:
    ctx = await setup(users, sessions, "job@orch.test")
    run = await ctx.run()
    await ctx.tick(run.id, T0)
    await ctx.plan(run.id, graph(task("only", owned_paths=[])))
    worker = Worker(
        handlers=jobs.HANDLERS,
        system_sessions=system_sessions,
        context=JobContext(
            app_sessions=sessions,
            services={"orchestrator_poll_s": 0.01, "orchestrator_max_ticks": 3},
        ),
        config=WorkerConfig(concurrency=1, lease_s=60, heartbeat_s=15),
    )
    assert await worker.run_once() == 1
    assert (await ctx.statuses(run.id))["only"] == "running"
    await ctx.outcome(run.id, "only", AttemptOutcome("completed"), T0)

    async def cancel_noop(s: AsyncSession) -> FileLease | None:
        return await s.scalar(select(FileLease))

    assert await ctx.tx(cancel_noop) is None  # a task without owned paths takes no lease
    # Completing re-arms nothing: a resume or cancel would enqueue the job again.
    async with sessions() as s, tenant_transaction(s, user_id=None, org_id=ctx.org):
        assert (await tick(s, run.id)).status == "completed"


async def test_runs_and_tasks_api(
    users: Users, sessions: async_sessionmaker[AsyncSession], db_urls: tuple[str, str]
) -> None:
    ctx = await setup(users, sessions, "api@orch.test")
    run = await ctx.run()
    await ctx.tick(run.id, T0)
    await ctx.plan(run.id, graph(task("api-a", priority=80), task("api-b", depends_on=["api-a"])))
    await ctx.tick(run.id, T0)
    user, base = ctx.user, f"/api/v1/projects/{ctx.project}"

    listed = (await user.get(f"{base}/runs")).json()
    assert [(r["run_no"], r["status"]) for r in listed["items"]] == [(1, "running")]
    detail = (await user.get(f"{base}/runs/{run.id}")).json()
    assert detail["summary"]["tasks"]["total"] == 2
    plan = (await user.get(f"{base}/runs/{run.id}/plan")).json()
    assert [n["key"] for n in plan["nodes"]] == ["api-a", "api-b"]
    assert plan["edges"][0]["kind"] == "hard"
    assert set(plan["edges"][0]) == {"from", "to", "kind"}
    assert plan["checkpoints"][0]["name"] == "final"
    tasks = (await user.get(f"{base}/tasks")).json()
    assert tasks["run_id"] == str(run.id)
    assert [t["key"] for t in tasks["items"]] == ["api-a", "api-b"]
    running = (await user.get(f"{base}/tasks", params={"status": "running"})).json()["items"]
    one = (await user.get(f"{base}/tasks/{running[0]['id']}")).json()
    assert (one["key"], one["attempt_count"], one["attempts"]) == ("api-a", 1, [])
    b = next(t for t in tasks["items"] if t["key"] == "api-b")
    b_detail = (await user.get(f"{base}/tasks/{b['id']}")).json()
    assert b_detail["depends_on"] == [running[0]["id"]]

    retry = await user.post(f"{base}/tasks/{b['id']}/retry", json={})
    assert retry.status_code == 409
    assert retry.json()["type"].endswith("invalid_state_transition")

    viewer = await users.register("viewer@orch.test", "Elsewhere")
    await add_org_member(db_urls[1], ctx.org, viewer.id, "member")
    grant = await user.put(f"{base}/members/{viewer.id}", json={"role": "viewer"})
    assert grant.status_code in {200, 201}, grant.text
    assert (await viewer.get(f"{base}/runs/{run.id}")).status_code == 200
    assert (await viewer.post(f"{base}/runs/{run.id}/cancel", json={})).status_code == 403
    outsider = await users.register("outsider@orch.test", "Other")
    assert (await outsider.get(f"{base}/runs/{run.id}")).status_code == 404

    pause = await user.post(f"{base}/runs/{run.id}/pause", json={"mode": "soft"})
    assert pause.status_code == 202
    assert pause.json()["pause_mode"] == "soft"
    assert (await user.post(f"{base}/runs/{run.id}/resume", json={})).status_code == 409
    cancel = await user.post(f"{base}/runs/{run.id}/cancel", json={"reason": "demo over"})
    assert cancel.status_code == 202
    assert cancel.json()["cancel_reason"] == "demo over"


async def test_a_failed_run_continues_with_its_plan_and_completed_tasks(
    users: Users, sessions: async_sessionmaker[AsyncSession], db_urls: tuple[str, str]
) -> None:
    """A run that ran out of wall clock keeps what it built: continuing reopens its unfinished
    tasks, leaves the completed ones alone and starts the clock again."""
    ctx = await setup(users, sessions, "continue@orch.test")
    run = await ctx.run()
    await owner_sql(
        db_urls[1], "UPDATE execution_runs SET wall_clock_limit_s = 60 WHERE id = :r", {"r": run.id}
    )
    await ctx.tick(run.id, T0)
    await ctx.plan(run.id, graph(task("one"), task("two", depends_on=["one"]), task("three")))
    await ctx.tick(run.id, T0 + timedelta(seconds=1))
    await ctx.outcome(run.id, "one", DONE, T0 + timedelta(seconds=2))
    await ctx.outcome(
        run.id, "three", AttemptOutcome("failed", error_class="tool_error", retryable=False), T0
    )
    await ctx.tick(run.id, T0 + timedelta(seconds=61))
    over = await ctx.tick(run.id, T0 + timedelta(seconds=92))
    assert over.status == "failed"
    before = await ctx.statuses(run.id)
    assert (before["one"], before["two"]) == ("completed", "cancelled")
    assert before["three"] in {"failed", "cancelled"}

    later = T0 + timedelta(hours=10)

    async def carry_on(s: AsyncSession) -> ExecutionRun:
        return await service.continue_run(
            s, await service.get_run(s, ctx.project, run.id, lock=True), now=later
        )

    continued = await ctx.tx(carry_on)
    assert (continued.status, continued.failure_reason, continued.completed_at) == (
        "running", None, None,
    )  # fmt: skip
    assert continued.summary["continued"] == 1
    assert await ctx.statuses(run.id) == {"one": "completed", "two": "pending", "three": "pending"}
    with pytest.raises(ProblemError) as busy:
        await ctx.run()  # the continued run is the project's active run again
    assert busy.value.problem.code == "run_already_active"

    ticked = await ctx.tick(run.id, later + timedelta(seconds=1))
    assert ticked.status == "running"  # the wall clock counts from the continuation
    after = await ctx.tasks(run.id)
    assert (after["one"].status, after["two"].status, after["three"].status) == (
        "completed", "running", "running",
    )  # fmt: skip
    assert after["three"].max_attempts > after["three"].attempt_count - 1

    with pytest.raises(ProblemError) as active:
        await ctx.tx(carry_on)  # only a finished run can be continued
    assert active.value.problem.code == "invalid_state_transition"


async def test_time_spent_suspended_does_not_count_towards_the_wall_clock(
    users: Users, sessions: async_sessionmaker[AsyncSession], db_urls: tuple[str, str]
) -> None:
    ctx = await setup(users, sessions, "suspended@orch.test")
    run = await ctx.run()
    await owner_sql(
        db_urls[1], "UPDATE execution_runs SET wall_clock_limit_s = 60 WHERE id = :r", {"r": run.id}
    )
    await ctx.tick(run.id, T0)
    await ctx.plan(run.id, graph(task("slow")))
    await ctx.tick(run.id, T0 + timedelta(seconds=1))

    async def pause(s: AsyncSession) -> None:
        current = await service.get_run(s, ctx.project, run.id, lock=True)
        await service.request_pause(s, current, now_mode=True)

    await ctx.tx(pause)
    paused = await ctx.tick(run.id, T0 + timedelta(seconds=10))
    assert paused.status == "paused"
    morning = T0 + timedelta(hours=9)  # paused overnight, far past the limit

    async def resume(s: AsyncSession) -> None:
        current = await service.get_run(s, ctx.project, run.id, lock=True)
        await service.resume(s, current, now=morning)

    await ctx.tx(resume)
    assert (await ctx.tick(run.id, morning + timedelta(seconds=30))).status == "running"
    await ctx.tick(run.id, morning + timedelta(seconds=55))  # 10 s before + 55 s after > 60 s
    over = await ctx.tick(run.id, morning + timedelta(seconds=90))
    assert over.status == "failed"
    assert (await ctx.get_run(run.id)).failure_reason == "wall_clock_exceeded"


async def test_a_dispatch_hold_keeps_ready_tasks_ready_and_says_why(
    users: Users, sessions: async_sessionmaker[AsyncSession], db_urls: tuple[str, str]
) -> None:
    """P8 resilience: while the sandboxes cannot take more work, nothing new starts (an attempt
    would only burn on infrastructure errors); the run stays running and shows why."""
    ctx = await setup(users, sessions, "hold@orch.test")
    run = await ctx.run()
    await ctx.tick(run.id, T0)
    await ctx.plan(run.id, graph(task("api"), task("docs", owned_paths=["docs/**"])))
    held = await ctx.tx(lambda s: tick(s, run.id, now=T0, hold="waiting for sandbox capacity"))
    assert (held.status, held.active, held.dispatched) == ("running", True, ())
    assert await ctx.statuses(run.id) == {"api": "ready", "docs": "ready"}
    summary = (await ctx.get_run(run.id)).summary
    assert summary["dispatch_hold"] == {
        "reason": "waiting for sandbox capacity",
        "since": T0.isoformat(),
    }
    # Still held a minute later: the same reason keeps its first time, no new event.
    later = T0 + timedelta(minutes=1)
    await ctx.tx(lambda s: tick(s, run.id, now=later, hold="waiting for sandbox capacity"))
    assert (await ctx.get_run(run.id)).summary["dispatch_hold"]["since"] == T0.isoformat()

    resumed = await ctx.tick(run.id, T0 + timedelta(minutes=2))
    assert len(resumed.dispatched) == 2
    assert "dispatch_hold" not in (await ctx.get_run(run.id)).summary
    events = await owner_sql(
        db_urls[1],
        "SELECT type FROM run_events WHERE run_id = :r AND type LIKE 'run.dispatch_%' ORDER BY id",
        {"r": run.id},
    )
    assert [e[0] for e in events] == ["run.dispatch_held", "run.dispatch_resumed"]


async def test_new_attempts_are_capped_by_the_sandbox_hosts_free_slots(
    users: Users, sessions: async_sessionmaker[AsyncSession]
) -> None:
    """P8: the attempts' sandboxes alone filled the host and every checkpoint gate got a 429;
    an attempt starts only while the host has room left for it (its capacity less the
    sandboxes kept for gates and previews, less every organization's running attempts)."""
    ctx = await setup(users, sessions, "host@orch.test")
    run = await ctx.run()
    await ctx.tick(run.id, T0)
    await ctx.plan(run.id, graph(*(task(f"t{i}", owned_paths=[f"m{i}/**"]) for i in range(4))))
    one = await ctx.tx(lambda s: tick(s, run.id, now=T0, limits=Limits(free_on_host=1)))
    assert len(one.dispatched) == 1
    none = await ctx.tx(lambda s: tick(s, run.id, now=T0, limits=Limits(free_on_host=0)))
    assert none.dispatched == ()
    rest = await ctx.tick(run.id, T0 + timedelta(seconds=1))  # no host limit known
    assert len(rest.dispatched) == 3


async def test_runs_of_an_organization_share_its_slots_fairly(
    users: Users, sessions: async_sessionmaker[AsyncSession]
) -> None:
    """P8: the first run to tick took every slot of the organization, and took each freed one
    back, while the runs started after it waited. The slots are shared max-min fair."""
    big = await setup(users, sessions, "fair@orch.test", "Big")
    small = await project_ctx(big.user, sessions, "Small")
    limits = Limits(running_per_project=4, running_per_org=6)
    six = graph(*(task(f"t{i}", owned_paths=[f"m{i}/**"]) for i in range(6)))
    runs = []
    for ctx in (big, small):
        run = await ctx.run()
        await ctx.tick(run.id, T0)
        await ctx.plan(run.id, six)
        # Held: the tasks become ready, nothing starts yet.
        await ctx.tx(lambda s, r=run.id: tick(s, r, now=T0, hold="held"))  # type: ignore[misc]
        runs.append(run)
    first = await big.tx(lambda s: tick(s, runs[0].id, now=T0, limits=limits))
    # Its fair share: the other run wants slots too (its tasks are ready).
    assert len(first.dispatched) == 3
    second = await small.tx(lambda s: tick(s, runs[1].id, now=T0, limits=limits))
    assert len(second.dispatched) == 3
    # A task of the big run ends: the slot goes to its own next task only while it is not
    # above its share; the shares are equal here, so it takes it back.
    done = next(k for k, v in (await big.statuses(runs[0].id)).items() if v == "running")
    await big.outcome(runs[0].id, done, DONE, T0 + timedelta(seconds=1))
    again = await big.tx(
        lambda s: tick(s, runs[0].id, now=T0 + timedelta(seconds=2), limits=limits)
    )
    assert len(again.dispatched) == 1
    # The small run cannot exceed its share while the big one wants as many.
    more = await small.tx(
        lambda s: tick(s, runs[1].id, now=T0 + timedelta(seconds=2), limits=limits)
    )
    assert more.dispatched == ()


async def test_time_nothing_could_tick_does_not_count_towards_the_wall_clock(
    users: Users, sessions: async_sessionmaker[AsyncSession], db_urls: tuple[str, str]
) -> None:
    """P10 slice 20: the host slept for 22 hours in the middle of a build (the 10-build load
    test lost every run to the wall clock that way). A tick after a stretch with no tick at all
    moves the wall clock's start past it; the clock still runs on the time the run had."""
    ctx = await setup(users, sessions, "outage@orch.test")
    run = await ctx.run()
    await owner_sql(
        db_urls[1], "UPDATE execution_runs SET wall_clock_limit_s = 3600 WHERE id = :r",
        {"r": run.id},
    )  # fmt: skip
    await ctx.tick(run.id, T0)
    await ctx.plan(run.id, graph(task("slow")))
    await ctx.tick(run.id, T0 + timedelta(seconds=1))
    await ctx.tick(run.id, T0 + timedelta(minutes=5))  # 5 minutes of the hour used
    started = (await ctx.get_run(run.id)).started_at
    assert started is not None

    woke = T0 + timedelta(minutes=5, hours=22)  # nothing ticked for 22 hours
    after = await ctx.tick(run.id, woke)
    assert (after.status, after.active) == ("running", True)
    moved = (await ctx.get_run(run.id)).started_at
    assert moved is not None
    assert moved - started == timedelta(hours=22)
    [paused] = await owner_sql(
        db_urls[1],
        "SELECT payload FROM run_events WHERE run_id = :r AND type = 'run.clock_paused'",
        {"r": run.id},
    )
    assert paused.payload["gap_s"] == 22 * 3600

    # Ticking as usual, the remaining 55 minutes run out as before.
    at = woke
    status = after.status
    while status == "running" and at < woke + timedelta(hours=2):
        at += timedelta(minutes=5)
        status = (await ctx.tick(run.id, at)).status
    assert status == "failed"
    assert woke + timedelta(minutes=55) <= at <= woke + timedelta(minutes=65)
    assert (await ctx.get_run(run.id)).failure_reason == "wall_clock_exceeded"
