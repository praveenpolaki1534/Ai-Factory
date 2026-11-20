"""Workers restart without losing work (P8): a stopping worker hands its unfinished jobs back to
the queue at once, without counting the delivery, and closes the sandboxes they opened; a
starting worker's maintenance closes the sandboxes a stopped one left open, through the runner,
but never one a live job, a running task or a recent gate owns. Real PostgreSQL; the
sandbox-runner is a recording fake behind the real client (signed requests over httpx)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from aifp.core.db import create_sessionmaker, tenant_transaction
from aifp.jobs import queue
from aifp.jobs.queue import Job
from aifp.jobs.worker import CURRENT_JOB, JobContext, JobOwner, Phase, Worker, WorkerConfig
from aifp.main_worker import sandbox_orphans_task
from aifp.sandbox.runner import RunnerSandbox
from aifp.sandbox.service import SandboxRef, SandboxService, close_orphans
from tests.integration.conftest import owner_sql
from tests.integration.test_agent_runtime import (  # noqa: F401 - fixtures
    World,
    plan,
    task,
    workspace,
    world,
)
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures
    app_sessions,
    system_sessions,
)

SECRET = "s" * 40


class FakeRunner:
    """The runner's API, as far as sandboxes and commands go; records what was made and
    destroyed."""

    def __init__(self) -> None:
        self.created: list[str] = []
        self.destroyed: list[str] = []
        self.down = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            return httpx.Response(503, json={"code": "down"})
        path = request.url.path
        body: Any = json.loads(request.content) if request.content else {}
        if request.method == "POST" and path == "/v1/sandboxes":
            self.created.append(body["sandbox_id"])
            return httpx.Response(201, json={"sandbox_id": body["sandbox_id"], "status": "ready"})
        if request.method == "DELETE" and path.startswith("/v1/sandboxes/"):
            self.destroyed.append(path.rsplit("/", 1)[1])
            return httpx.Response(200, json={"status": "destroyed"})
        if request.method == "POST" and path.endswith("/exec"):
            return httpx.Response(202, json={"exec_id": body["exec_id"], "status": "running"})
        if request.method == "GET" and "/exec/" in path:
            return httpx.Response(
                200, json={"status": "exited", "exit_code": 0, "stdout": "ok", "duration_ms": 3}
            )
        return httpx.Response(404, json={"code": "not_found"})


def client(root: Path, runner: FakeRunner) -> RunnerSandbox:
    return RunnerSandbox(
        "http://runner.test",
        key_id="worker",
        secret=SECRET,
        workspace_root=root,
        transport=httpx.MockTransport(runner),
    )


@pytest.fixture
async def worker_sessions(system_url: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """The worker's own system pool: claims, heartbeats, releases and maintenance at once."""
    engine = create_async_engine(system_url, pool_size=5, max_overflow=0)
    try:
        yield create_sessionmaker(engine)
    finally:
        await engine.dispose()


async def enqueue(w: World, job_type: str) -> int:
    async with w.sessions() as session, tenant_transaction(session, user_id=None, org_id=w.org):
        job_id = await queue.enqueue_or_active(
            session,
            job_type=job_type,
            payload={},
            organization_id=w.org,
            dedupe_key=f"{job_type}-{uuid4().hex}",
        )
    assert job_id is not None
    return job_id


async def record(w: World, sandbox_id: UUID) -> dict[str, Any]:
    [row] = await owner_sql(
        w.owner_url,
        "SELECT status, labels, last_error, destroyed_at IS NOT NULL FROM sandbox_environments "
        "WHERE id = :id",
        {"id": sandbox_id},
    )

    def as_json(value: Any) -> Any:
        return json.loads(value) if isinstance(value, str) else value

    return {"status": row[0], "labels": as_json(row[1]), "last_error": as_json(row[2]),
            "destroyed": row[3]}  # fmt: skip


async def test_a_stopping_worker_hands_back_its_job_and_closes_its_sandbox(
    world: World,  # noqa: F811
    worker_sessions: async_sessionmaker[AsyncSession],
    tmp_path: Path,
) -> None:
    w = world
    runner = FakeRunner()
    sandbox_client = client(tmp_path, runner)
    sandboxes = SandboxService(w.sessions, sandbox_client)
    workdir = tmp_path / str(w.org) / str(w.project) / "worktrees" / "t-a1"
    workdir.mkdir(parents=True)
    started = asyncio.Event()
    opened: list[SandboxRef] = []

    async def slow(job: Job, ctx: JobContext) -> None:
        # Opens a sandbox and works until the worker stops it. Its handler never closes the
        # sandbox (as if its cleanup could not run): the worker's stop maintenance must.
        ref = await sandboxes.open(
            organization_id=w.org, project_id=w.project, workdir=workdir, kind="gate",
            run_id=w.run_id,
        )  # fmt: skip
        opened.append(ref)
        await sandboxes.exec(ref, ["python", "-V"], origin="gate", gate_type="build",
                             gate_scope="checkpoint")  # fmt: skip
        started.set()
        await asyncio.sleep(3600)

    async def quick(job: Job, ctx: JobContext) -> None:
        await started.wait()
        await asyncio.sleep(0.2)  # finishes within the drain

    slow_id, quick_id = await enqueue(w, "slow_job"), await enqueue(w, "quick_job")
    worker = Worker(
        handlers={"slow_job": slow, "quick_job": quick},
        system_sessions=worker_sessions,
        context=JobContext(app_sessions=w.sessions),
        config=WorkerConfig(
            concurrency=2,
            lease_s=60,
            heartbeat_s=20,
            poll_interval_s=0.05,
            shutdown_grace_s=1.0,
            hand_back_s=5.0,
        ),
        worker_id="host-a:100",
        maintenance=(sandbox_orphans_task(sandbox_client),),
    )
    running = asyncio.create_task(worker.run())
    await asyncio.wait_for(started.wait(), 60)
    [ref] = opened
    noted = await record(w, ref.id)
    assert noted["status"] == "ready"
    assert noted["labels"] == {"job_id": slow_id, "worker": "host-a:100",
                               "runner_sandboxes": runner.created}  # fmt: skip

    worker.stop()  # SIGTERM / Ctrl+C
    await asyncio.wait_for(running, 60)
    assert worker.phase is Phase.STOPPED
    assert worker.handed_back == [slow_id]

    rows = await owner_sql(
        w.owner_url,
        "SELECT id, status, attempts, lost_count, locked_by, run_after <= now() FROM jobs "
        "WHERE id = ANY(:ids) ORDER BY id",
        {"ids": [slow_id, quick_id]},
    )
    # The quick job finished within the drain; the slow one is back in the queue at once, its
    # delivery not counted and nothing lost.
    assert [tuple(r) for r in rows] == [
        (slow_id, "queued", 0, 0, None, True),
        (quick_id, "succeeded", 1, 0, None, True),
    ]
    closed = await record(w, ref.id)
    assert (closed["status"], closed["destroyed"]) == ("destroyed", True)
    assert closed["last_error"] == {"code": "orphan_closed", "reason": "job_not_running"}
    assert runner.destroyed == runner.created  # the container went with it

    # Another worker takes the job at once: no lease to wait out.
    async with worker_sessions() as session, session.begin():
        [taken] = await queue.claim(
            session, worker_id="host-b:200", job_types=["slow_job"], limit=1, lease_s=60
        )
    assert (taken.id, taken.attempts) == (slow_id, 1)
    await sandbox_client.aclose()


async def test_orphans_are_closed_and_live_sandboxes_never(
    world: World,  # noqa: F811
    system_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
    tmp_path: Path,
) -> None:
    w = world
    await plan(
        w, task("running", owned_paths=["app/a/**"]), task("failed", owned_paths=["app/b/**"])
    )
    running, failed = await w.task("running"), await w.task("failed")
    for item, status in ((running, "running"), (failed, "failed")):
        await owner_sql(w.owner_url, "UPDATE execution_tasks SET status = :s WHERE id = :id",
                        {"s": status, "id": item.id})  # fmt: skip

    async def job(status: str, locked_by: str | None) -> int:
        [(job_id,)] = await owner_sql(
            w.owner_url,
            "INSERT INTO jobs (organization_id, job_type, payload, status, attempts, locked_by) "
            "VALUES (:o, 'task_execute', CAST('{}' AS jsonb), :s, 1, :w) RETURNING id",
            {"o": w.org, "s": status, "w": locked_by},
        )
        return int(job_id)

    sandboxes = SandboxService(w.sessions, client(tmp_path, FakeRunner()))

    async def open_(kind: str, owner: JobOwner | None = None, *, task_id: UUID | None = None,
                    runner_ids: tuple[str, ...] = ()) -> UUID:  # fmt: skip
        token = CURRENT_JOB.set(owner)
        try:
            ref = await sandboxes.open(organization_id=w.org, project_id=w.project,
                                       workdir=tmp_path, kind=kind, run_id=w.run_id,
                                       task_id=task_id)  # fmt: skip
        finally:
            CURRENT_JOB.reset(token)
        if runner_ids:
            await owner_sql(
                w.owner_url,
                "UPDATE sandbox_environments SET labels = labels || jsonb_build_object("
                "'runner_sandboxes', CAST(:ids AS jsonb)) WHERE id = :id",
                {"id": ref.id, "ids": json.dumps(list(runner_ids))},
            )
        return ref.id

    shared, gone, other = str(uuid4()), str(uuid4()), str(uuid4())
    live_job = await job("running", "host-live:1")
    live = await open_("task", JobOwner(live_job, "host-live:1"), task_id=failed.id,
                       runner_ids=(shared,))  # fmt: skip
    handed = await open_("task", JobOwner(await job("queued", None), "host-dead:9"),
                         task_id=running.id, runner_ids=(gone, shared))  # fmt: skip
    taken = await open_("gate", JobOwner(await job("running", "host-other:2"), "host-dead:9"),
                        runner_ids=(other,))  # fmt: skip
    task_running = await open_("task", task_id=running.id)
    task_failed = await open_("task", task_id=failed.id)
    old_gate, new_gate = await open_("gate"), await open_("gate")
    old_preview = await open_("preview")
    for sandbox_id in (old_gate, old_preview):
        await owner_sql(w.owner_url, "UPDATE sandbox_environments SET created_at = now() - "
                        "interval '2 hours' WHERE id = :id", {"id": sandbox_id})  # fmt: skip
    # A command that was running when its worker stopped.
    await owner_sql(
        w.owner_url,
        "INSERT INTO sandbox_execs (id, organization_id, project_id, sandbox_id, origin, argv, "
        "timeout_s) VALUES (:id, :o, :p, :s, 'agent_tool', ARRAY['pytest'], 60)",
        {"id": uuid4(), "o": w.org, "p": w.project, "s": handed},
    )

    runner = FakeRunner()
    runner.down = True
    async with system_sessions() as session, session.begin():
        # Oldest first: the old gate had no container noted and closes; an unreachable runner
        # then ends the pass, the rest is tried again later.
        assert await close_orphans(session, client(tmp_path, runner)) == 1
    assert (await record(w, old_gate))["status"] == "destroyed"
    assert (await record(w, handed))["status"] == "ready"
    runner.down = False
    async with system_sessions() as session, session.begin():
        assert await close_orphans(session, client(tmp_path, runner)) == 3

    states = {name: await record(w, sandbox_id) for name, sandbox_id in {
        "live": live, "handed": handed, "taken": taken, "task_running": task_running,
        "task_failed": task_failed, "old_gate": old_gate, "new_gate": new_gate,
        "old_preview": old_preview,
    }.items()}  # fmt: skip
    reasons = {n: (s["last_error"] or {}).get("reason") for n, s in states.items()
               if s["status"] == "destroyed"}  # fmt: skip
    assert reasons == {
        "handed": "job_not_running",  # its job went back to the queue
        "taken": "job_not_running",  # another worker runs its job now
        "task_failed": "task_not_running",
        "old_gate": "gate_too_old",
    }
    # Live: a running job's (even of a task that is no longer running), a running task's, a
    # recent gate's; and never a preview's.
    for name in ("live", "task_running", "new_gate", "old_preview"):
        assert states[name]["status"] == "ready", name
    # The orphans' containers went, but not one a live record still names.
    assert sorted(runner.destroyed) == sorted([gone, other])
    [(status,)] = await owner_sql(
        w.owner_url, "SELECT status FROM sandbox_execs WHERE sandbox_id = :s", {"s": handed}
    )
    assert status == "lost"
    async with system_sessions() as session, session.begin():
        assert await close_orphans(session, client(tmp_path, runner)) == 0  # nothing left
