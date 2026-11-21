"""Job queue and worker against real PostgreSQL (05 §4.9/§5.1, 08 §A7, roadmap E1.6)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from aifp.core.db import create_sessionmaker, tenant_transaction
from aifp.jobs import queue
from aifp.jobs.queue import Job
from aifp.jobs.worker import (
    JobContext,
    MaintenanceTask,
    PermanentJobError,
    TransientInfraError,
    Worker,
    WorkerConfig,
)
from tests.integration.conftest import owner_sql

ORG = UUID("00000000-0000-7000-8000-00000000a001")


@pytest.fixture
async def sessions(
    db_urls: tuple[str, str], system_url: str
) -> AsyncIterator[tuple[async_sessionmaker[AsyncSession], async_sessionmaker[AsyncSession]]]:
    await owner_sql(
        db_urls[1],
        "INSERT INTO organizations (id, name, slug) VALUES (:o, 'Jobs', 'jobs')",
        {"o": ORG},
    )
    app_engine = create_async_engine(db_urls[0])
    system_engine = create_async_engine(system_url)
    try:
        yield create_sessionmaker(app_engine), create_sessionmaker(system_engine)
    finally:
        await app_engine.dispose()
        await system_engine.dispose()


async def _enqueue(
    app: async_sessionmaker[AsyncSession], job_type: str = "test_job", **kwargs: object
) -> bool:
    async with app() as session, tenant_transaction(session, user_id=None, org_id=ORG):
        return await queue.enqueue(
            session,
            job_type=job_type,
            payload={"n": 1},
            organization_id=ORG,
            **kwargs,  # type: ignore[arg-type]
        )


async def _claim(
    system: async_sessionmaker[AsyncSession], worker: str = "w1", lease_s: int = 60
) -> list[Job]:
    async with system() as session, session.begin():
        return await queue.claim(
            session, worker_id=worker, job_types=["test_job"], limit=5, lease_s=lease_s
        )


async def _status(db_urls: tuple[str, str]) -> list[tuple[object, ...]]:
    return await owner_sql(db_urls[1], "SELECT status, attempts, lost_count FROM jobs ORDER BY id")


async def test_enqueue_claim_heartbeat_complete(sessions, db_urls) -> None:  # type: ignore[no-untyped-def]
    app, system = sessions
    assert await _enqueue(app, dedupe_key="k1")
    assert not await _enqueue(app, dedupe_key="k1")  # active duplicate is ignored
    jobs = await _claim(system)
    assert [j.job_type for j in jobs] == ["test_job"]
    assert await _claim(system, worker="w2") == []  # SKIP LOCKED / already running
    async with system() as session, session.begin():
        assert await queue.heartbeat(session, job_id=jobs[0].id, worker_id="w1", lease_s=60)
        assert not await queue.heartbeat(
            session, job_id=jobs[0].id, worker_id="intruder", lease_s=60
        )
        assert await queue.complete(session, job_id=jobs[0].id, worker_id="w1")
    assert await _status(db_urls) == [("succeeded", 1, 0)]
    assert await _enqueue(app, dedupe_key="k1")  # finished jobs no longer block the key


async def test_failure_retries_then_dead_letters(sessions, db_urls) -> None:  # type: ignore[no-untyped-def]
    app, system = sessions
    await _enqueue(app, max_attempts=2)
    job = (await _claim(system))[0]
    async with system() as session, session.begin():
        assert (
            await queue.fail(session, job=job, worker_id="w1", error={"code": "boom"}) == "queued"
        )
    # Backoff for attempt 1 is 5 s +/- 50%; measured against the same UPDATE's timestamp.
    backoff = await owner_sql(
        db_urls[1], "SELECT EXTRACT(EPOCH FROM run_after - updated_at)::float FROM jobs"
    )
    assert 2.4 <= backoff[0][0] <= 7.6
    await owner_sql(db_urls[1], "UPDATE jobs SET run_after = now() + interval '1 hour'")
    assert await _claim(system) == []  # not claimable before run_after
    await owner_sql(db_urls[1], "UPDATE jobs SET run_after = now()")
    job = (await _claim(system))[0]
    assert job.attempts == 2
    async with system() as session, session.begin():
        assert await queue.fail(session, job=job, worker_id="w1", error={"code": "boom"}) == "dead"
    assert await _status(db_urls) == [("dead", 2, 0)]


async def test_expired_lease_is_reaped(sessions, db_urls) -> None:  # type: ignore[no-untyped-def]
    app, system = sessions
    await _enqueue(app)
    await _claim(system, lease_s=60)
    await owner_sql(db_urls[1], "UPDATE jobs SET lease_expires_at = now() - interval '1 second'")
    async with system() as session, session.begin():
        assert await queue.reap_expired(session) == 1
    assert await _status(db_urls) == [("queued", 1, 1)]
    error = await owner_sql(db_urls[1], "SELECT last_error->>'code' FROM jobs")
    assert error == [("lease_expired",)]


async def test_worker_runs_registered_handlers_only(sessions, db_urls) -> None:  # type: ignore[no-untyped-def]
    app, system = sessions
    seen: list[dict[str, object]] = []

    async def ok(job: Job, _ctx: JobContext) -> None:
        seen.append(job.payload)

    async def broken(_job: Job, _ctx: JobContext) -> None:
        raise PermanentJobError("bad payload")

    await _enqueue(app, "test_job")
    await _enqueue(app, "broken_job")
    await _enqueue(app, "ingest_document")  # no handler in P1: must stay queued
    worker = Worker(
        handlers={"test_job": ok, "broken_job": broken},
        system_sessions=system,
        context=JobContext(app_sessions=app),
        config=WorkerConfig(concurrency=4, lease_s=60, heartbeat_s=10),
        worker_id="test-worker",
    )
    assert await worker.run_once() == 2
    assert seen == [{"n": 1}]
    rows = await owner_sql(db_urls[1], "SELECT job_type, status FROM jobs ORDER BY id")
    assert rows == [
        ("test_job", "succeeded"),
        ("broken_job", "dead"),
        ("ingest_document", "queued"),
    ]


async def test_worker_loop_stops_gracefully(sessions) -> None:  # type: ignore[no-untyped-def]
    app, system = sessions
    worker = Worker(
        handlers={},
        system_sessions=system,
        context=JobContext(app_sessions=app),
        config=WorkerConfig(concurrency=1, lease_s=60, heartbeat_s=10, poll_interval_s=0.05),
    )
    task = asyncio.create_task(worker.run())
    await asyncio.sleep(0.3)
    worker.stop()
    await asyncio.wait_for(task, timeout=60)  # first iteration runs DB maintenance
    assert worker.processed == 0


async def test_worker_runs_maintenance_tasks_once_per_interval(sessions) -> None:  # type: ignore[no-untyped-def]
    """Higher layers plug periodic system tasks in (e.g. the budget reaper, 07 §7.4)."""
    app, system = sessions
    runs: list[str] = []

    async def task(session: Any) -> int:
        runs.append("ran")
        return 1

    worker = Worker(
        handlers={},
        system_sessions=system,
        context=JobContext(app_sessions=app),
        config=WorkerConfig(concurrency=1, lease_s=60, heartbeat_s=10, poll_interval_s=0.05),
        maintenance=(MaintenanceTask("probe", 0x41494650_00FF, 3600.0, task),),
    )
    loop = asyncio.create_task(worker.run())
    await asyncio.sleep(0.4)
    worker.stop()
    await asyncio.wait_for(loop, timeout=60)
    assert runs == ["ran"]  # many loop iterations, one run within the interval


async def test_tenant_role_cannot_claim_or_maintain(sessions, db_urls) -> None:  # type: ignore[no-untyped-def]
    app, _system = sessions
    await _enqueue(app)
    async with app() as session, tenant_transaction(session, user_id=None, org_id=ORG):
        # No UPDATE policy for tenants: the claim matches nothing.
        claimed = await queue.claim(
            session, worker_id="x", job_types=["test_job"], limit=5, lease_s=60
        )
        assert claimed == []
    async with app() as session:
        with pytest.raises(DBAPIError, match="permission denied"):
            async with session.begin():
                await session.execute(text("SELECT aifp_ensure_run_event_partitions(3)"))


async def test_partition_maintenance_is_idempotent(sessions, db_urls) -> None:  # type: ignore[no-untyped-def]
    _app, system = sessions
    # run_events (0004) and agent_messages (0009) share the monthly maintenance.
    listing = (
        "SELECT c.relname, c.relrowsecurity AND c.relforcerowsecurity FROM pg_inherits i "
        "JOIN pg_class c ON c.oid = i.inhrelid "
        "WHERE i.inhparent IN ('run_events'::regclass, 'agent_messages'::regclass)"
    )
    tables = 2
    before = len(await owner_sql(db_urls[1], listing))
    assert before >= 3 * tables  # each migration creates the current month + 2
    async with system() as session, session.begin():
        assert await queue.ensure_event_partitions(session, months_ahead=2) == 0
        expected_new = max(0, 5 * tables - before)
        assert await queue.ensure_event_partitions(session, months_ahead=4) == expected_new
        assert await queue.ensure_event_partitions(session, months_ahead=4) == 0  # idempotent
        assert await queue.try_lock(session, 12345)
    partitions = await owner_sql(db_urls[1], listing)
    assert len(partitions) == max(5 * tables, before)
    assert all(secured for _name, secured in partitions)


async def test_express_jobs_have_their_own_slots_and_a_wake_up(sessions, db_urls) -> None:  # type: ignore[no-untyped-def]
    """A job a person waits on (the api's file reads) is not held up by a long job in every
    ordinary slot, nor by the poll interval: a ``job_wakeup`` notification starts it."""
    from aifp.events.broker import EventBroker, asyncpg_dsn
    from aifp.main_worker import relay_wakeups

    app, system = sessions
    release = asyncio.Event()
    started = asyncio.Event()
    quick_done = asyncio.Event()

    async def slow(_job: Job, _ctx: JobContext) -> None:
        started.set()
        await release.wait()

    async def quick(_job: Job, _ctx: JobContext) -> None:
        quick_done.set()

    worker = Worker(
        handlers={"slow_job": slow, "quick_job": quick},
        system_sessions=system,
        context=JobContext(app_sessions=app),
        # One ordinary slot, and a poll so slow that only a wake-up explains a prompt start.
        config=WorkerConfig(
            concurrency=1,
            lease_s=60,
            heartbeat_s=10,
            poll_interval_s=30,
            express_types=frozenset({"quick_job"}),
            express_slots=1,
        ),
    )
    broker = EventBroker(asyncpg_dsn(db_urls[0]), channel=queue.JOB_WAKEUP_CHANNEL)
    await broker.start()
    relay = asyncio.create_task(relay_wakeups(broker, worker))
    await _enqueue(app, "slow_job")
    await _enqueue(app, "slow_job", dedupe_key="second")
    loop = asyncio.create_task(worker.run())
    try:
        await asyncio.wait_for(started.wait(), timeout=60)
        for _ in range(100):  # the listener connects in the background
            if broker.connected:
                break
            await asyncio.sleep(0.05)
        assert broker.connected
        await asyncio.sleep(0.2)  # the worker is now waiting for its next poll
        async with app() as session, tenant_transaction(session, user_id=None, org_id=ORG):
            await queue.enqueue(
                session, job_type="quick_job", payload={}, organization_id=ORG, priority=90
            )
            await queue.notify_workers(session)
        await asyncio.wait_for(quick_done.wait(), timeout=5)
        rows = await owner_sql(db_urls[1], "SELECT job_type, status FROM jobs ORDER BY id")
        # The quick job ran beside the slow one; the second slow job still waits for the slot.
        assert rows[:2] == [("slow_job", "running"), ("slow_job", "queued")]
        assert rows[2][0] == "quick_job"
    finally:
        release.set()
        worker.stop()
        await asyncio.wait_for(loop, timeout=60)
        relay.cancel()
        await broker.stop()


OTHER = UUID("00000000-0000-7000-8000-00000000b002")


async def test_claims_are_fair_across_organizations(sessions, db_urls) -> None:  # type: ignore[no-untyped-def]
    """E10.1 (P10 slice 1): an organization that queued many jobs first does not hold back
    another's; priority still comes first, and running task attempts count against their
    organization."""
    app, system = sessions
    await owner_sql(
        db_urls[1],
        "INSERT INTO organizations (id, name, slug) VALUES (:o, 'Other', 'other')",
        {"o": OTHER},
    )

    async def enqueue(org: UUID, n: int, job_type: str = "test_job", priority: int = 50) -> None:
        for i in range(n):
            async with app() as session, tenant_transaction(session, user_id=None, org_id=org):
                await queue.enqueue(session, job_type=job_type, payload={"i": i},
                                    organization_id=org, priority=priority)  # fmt: skip

    async def claim(limit: int, job_types: list[str]) -> list[UUID | None]:
        async with system() as session, session.begin():
            jobs = await queue.claim(
                session, worker_id="w", job_types=job_types, limit=limit, lease_s=60
            )
        return [j.organization_id for j in jobs]

    await enqueue(ORG, 6)  # first, and many
    await enqueue(OTHER, 2)
    first = await claim(4, ["test_job"])
    assert sorted(first, key=str) == sorted([ORG, ORG, OTHER, OTHER], key=str)
    assert await claim(4, ["test_job"]) == [ORG] * 4  # the rest are the first organization's

    # Priority comes before turns.
    await owner_sql(db_urls[1], "UPDATE jobs SET status = 'succeeded'")
    await enqueue(ORG, 3)
    await enqueue(OTHER, 1, priority=90)
    assert (await claim(1, ["test_job"])) == [OTHER]

    # Running task attempts count: an organization with three running goes after one with none.
    await owner_sql(db_urls[1], "UPDATE jobs SET status = 'succeeded'")
    await enqueue(ORG, 3, job_type="task_execute")
    assert len(await claim(3, ["task_execute"])) == 3  # now running
    await enqueue(ORG, 2)
    await enqueue(OTHER, 2)
    assert await claim(2, ["test_job"]) == [OTHER, OTHER]


async def test_infrastructure_trouble_defers_a_job_without_counting_deliveries(  # type: ignore[no-untyped-def]
    sessions, db_urls
) -> None:
    """P8 resilience: a handler that hits infrastructure trouble (a busy or restarted sandbox
    host) is deferred with a growing wait and never uses up its deliveries; only an hour of
    trouble in a row makes the job dead, with a reason that says so."""
    app, system = sessions
    calls = 0

    async def busy(_job: Job, _ctx: JobContext) -> None:
        nonlocal calls
        calls += 1
        raise TransientInfraError("the sandbox host is at capacity")

    await _enqueue(app, max_attempts=2)
    worker = Worker(
        handlers={"test_job": busy},
        system_sessions=system,
        context=JobContext(app_sessions=app),
        config=WorkerConfig(concurrency=1, lease_s=60, heartbeat_s=10, infra_give_up_s=3600),
    )
    waits: list[float] = []
    for _ in range(4):  # twice the job's max_attempts: still queued, nothing counted
        await owner_sql(db_urls[1], "UPDATE jobs SET run_after = now()")
        assert await worker.run_once() == 1
        [(status, attempts, wait, error)] = await owner_sql(
            db_urls[1],
            "SELECT status, attempts, EXTRACT(EPOCH FROM run_after - updated_at)::float, "
            "last_error FROM jobs",
        )
        assert (status, attempts) == ("queued", 0)
        assert error["code"] == "infra_retry"
        assert error["message"] == "the sandbox host is at capacity"
        waits.append(wait)
    assert calls == 4
    assert error["infra_retries"] == 4
    # 30 s, 60 s, 2 min, 4 min (+/-25%), never the five-second retry of a failing handler.
    for wait, base in zip(waits, (30, 60, 120, 240), strict=True):
        assert base * 0.74 <= wait <= base * 1.26
    since = error["infra_since"]

    # A real failure in between starts the count again, and counts the delivery.
    async def broken(_job: Job, _ctx: JobContext) -> None:
        raise RuntimeError("a bug")

    worker.handlers["test_job"] = broken
    await owner_sql(db_urls[1], "UPDATE jobs SET run_after = now()")
    await worker.run_once()
    assert await _status(db_urls) == [("queued", 1, 0)]
    worker.handlers["test_job"] = busy
    await owner_sql(db_urls[1], "UPDATE jobs SET run_after = now()")
    await worker.run_once()
    [(error,)] = await owner_sql(db_urls[1], "SELECT last_error FROM jobs")
    assert (error["infra_retries"], error["infra_since"] != since) == (1, True)

    # An hour of trouble in a row: dead, and the reason names it.
    await owner_sql(
        db_urls[1],
        "UPDATE jobs SET run_after = now(), last_error = jsonb_set(last_error, '{infra_since}', "
        "to_jsonb(CAST(now() - interval '61 minutes' AS text)))",
    )
    await worker.run_once()
    [(status, error)] = await owner_sql(db_urls[1], "SELECT status, last_error FROM jobs")
    assert status == "dead"
    assert error["code"] == "infra_timeout"
    described = queue.DeadJob(1, error).describe()
    assert "infrastructure trouble" in described
    assert "the sandbox host is at capacity" in described
