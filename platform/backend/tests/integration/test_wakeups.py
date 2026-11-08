"""Orchestrator wake-ups (08 §A6.3): a run's ``run_wakeup`` notification ends the wait between
ticks at once; the poll stays as the fallback. Against the real PostgreSQL LISTEN/NOTIFY."""

from __future__ import annotations

import asyncio
import time

from aifp.core.db import tenant_transaction
from aifp.core.ids import uuid7
from aifp.events.broker import EventBroker, asyncpg_dsn
from aifp.jobs.queue import Job
from aifp.jobs.worker import JobContext
from aifp.orchestrator import service
from aifp.orchestrator.jobs import run_orchestrate
from aifp.orchestrator.service import ORCHESTRATE_JOB, WAKEUP_CHANNEL
from tests.integration.test_agent_runtime import (  # noqa: F401 - fixtures
    World,
    plan,
    task,
    workspace,
    world,
)
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures used by `world`
    app_sessions,
    system_sessions,
)


async def connected(broker: EventBroker) -> None:
    for _ in range(200):
        if broker.connected:
            return
        await asyncio.sleep(0.05)
    msg = "the listener did not connect"
    raise AssertionError(msg)


async def test_a_wakeup_ticks_the_run_without_waiting_for_the_poll(
    world: World,  # noqa: F811
    db_urls: tuple[str, str],
) -> None:
    w = world
    await plan(w, task("api", owned_paths=["app/api.py"]))  # running, with a task in flight
    broker = EventBroker(asyncpg_dsn(db_urls[0]), channel=WAKEUP_CHANNEL)
    await broker.start()
    try:
        await connected(broker)
        ctx = JobContext(
            app_sessions=w.sessions,
            services={"wakeups": broker, "orchestrator_poll_s": 60.0, "orchestrator_max_ticks": 2},
        )
        job = Job(1, w.org, "orchestrator", ORCHESTRATE_JOB, {"run_id": str(w.run_id)}, 1, 5, 0)
        loop = asyncio.create_task(run_orchestrate(job, ctx))
        await asyncio.sleep(1.0)
        assert not loop.done()  # one tick, then waiting: the poll alone would take 60 s

        async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.org):
            await service.wake(s, uuid7())  # another run's wake-up
        await asyncio.sleep(1.0)
        assert not loop.done()

        started = time.monotonic()
        async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.org):
            await service.wake(s, w.run_id)  # delivered when this transaction commits
        await asyncio.wait_for(loop, timeout=10)  # the second tick ends the bounded loop
        assert time.monotonic() - started < 10
        assert broker.subscriber_count == 0  # the loop unsubscribed
    finally:
        await broker.stop()
