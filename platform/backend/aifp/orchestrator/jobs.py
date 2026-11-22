"""Worker handlers for orchestration (08 §A6.1).

``run_orchestrate``: one job per active run; its holder is that run's orchestrator. It ticks the
run (one short transaction per tick) until the run is terminal or suspended. A resume or cancel
enqueues it again (deduplicated per run). Ticks are idempotent, so a job re-claimed after a lost
lease simply continues (08 §A14).

Between ticks it waits for the run's wake-up (08 §A6.3): ``service.wake`` NOTIFYs ``run_wakeup``
with the run id when a task's outcome, an approval, an answer, a cancel or a pause commits, and
the worker's listener (``services["wakeups"]``) sets the run's event, so the next tick follows at
once. ``orchestrator_poll_s`` (2 s) stays as the fallback: it drives the tick's timers (retry
backoff, cancel grace, expiries) and covers a listener that is disconnected or missing.

Before each tick it asks ``services["sandbox_health"]``
(:class:`aifp.sandbox.health.SandboxHealth`) whether new task attempts should wait for the
sandboxes; the reason goes to the tick as its dispatch hold. It also caps the run's new
attempts by what the sandbox host can still take (:func:`host_limit`): its task slots (its
capacity less the sandboxes kept for checkpoint gates and previews) less its live sandboxes,
and its capacity less the attempts running on it in every organization
(:meth:`SandboxHealth.room`). A full host holds dispatch with "waiting for sandbox capacity".
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from uuid import UUID

from sqlalchemy import text

from aifp.core.db import tenant_transaction
from aifp.core.logging import get_logger
from aifp.core.settings import get_settings
from aifp.events.broker import EventBroker
from aifp.jobs.queue import Job
from aifp.jobs.worker import Handler, JobContext, PermanentJobError
from aifp.orchestrator.service import ORCHESTRATE_JOB
from aifp.orchestrator.tick import Limits, tick
from aifp.sandbox.health import NO_CAPACITY, SandboxHealth

log = get_logger(__name__)
DEFAULT_POLL_S = 2.0
MIN_INTERVAL_S = 0.05  # notifications in a burst are handled by one tick


def _limits(free_on_host: int | None = None) -> Limits:
    """The running-task limits from the settings (08 §A6.2), and the host's (P8)."""
    settings = get_settings()
    return Limits(
        running_per_project=settings.run_max_parallel_tasks,
        running_per_org=settings.org_max_parallel_tasks,
        free_on_host=free_on_host,
    )


_RUNNING = text("SELECT count(*) FROM execution_tasks WHERE status = 'running'")


async def host_limit(ctx: JobContext) -> int | None:
    """The task attempts the sandbox host can still take, across every organization
    (:meth:`SandboxHealth.room`: its live sandboxes against its task slots, and the attempts
    running in all organizations against its capacity, counted with the system role at most
    every two seconds per worker); None without a known host capacity. Never fails the tick."""
    health = ctx.services.get("sandbox_health")
    if not isinstance(health, SandboxHealth) or ctx.system_sessions is None:
        return None
    sessions = ctx.system_sessions

    async def count() -> int:
        async with sessions() as session, session.begin():
            return int(await session.scalar(_RUNNING) or 0)

    try:
        return await health.room(count)
    except Exception as exc:  # a capacity check must not stop the orchestrator
        log.warning("orchestrator.host_limit_failed", error=type(exc).__name__)
        return None


async def _hold(ctx: JobContext, organization_id: UUID) -> str | None:
    """Why new task attempts should wait for the sandboxes now; never fails the tick."""
    health = ctx.services.get("sandbox_health")
    if not isinstance(health, SandboxHealth):
        return None
    try:
        return await health.hold(organization_id)
    except Exception as exc:  # a health check must not stop the orchestrator
        log.warning("orchestrator.hold_check_failed", error=type(exc).__name__)
        return None


async def run_orchestrate(job: Job, ctx: JobContext) -> None:
    if job.organization_id is None:
        msg = "run_orchestrate jobs are organization-scoped"
        raise PermanentJobError(msg)
    try:
        run_id = UUID(str(job.payload["run_id"]))
    except (KeyError, ValueError) as exc:
        msg = "payload field 'run_id' is missing or not a UUID"
        raise PermanentJobError(msg) from exc
    poll_s = float(ctx.services.get("orchestrator_poll_s", DEFAULT_POLL_S))
    max_ticks = ctx.services.get("orchestrator_max_ticks")  # tests bound the loop
    bound = log.bind(job_id=job.id, run_id=str(run_id))
    wakeups = ctx.services.get("wakeups")
    listening = wakeups.subscribe(str(run_id)) if isinstance(wakeups, EventBroker) else None
    with listening if listening is not None else contextlib.nullcontext() as woken:
        ticks = 0
        while True:
            started = time.monotonic()
            if woken is not None:
                woken.clear()  # a wake-up during this tick means: tick again
            hold = await _hold(ctx, job.organization_id)
            free = await host_limit(ctx)
            if hold is None and free is not None and free <= 0:
                hold = NO_CAPACITY  # the host's task slots are all taken
            async with (
                ctx.app_sessions() as session,
                tenant_transaction(session, user_id=None, org_id=job.organization_id),
            ):
                result = await tick(session, run_id, limits=_limits(free), hold=hold)
            ticks += 1
            health = ctx.services.get("sandbox_health")
            if isinstance(health, SandboxHealth):
                health.started(len(result.dispatched))
            if result.dispatched:
                bound.info("orchestrator.dispatched", count=len(result.dispatched))
            if not result.active:
                bound.info("orchestrator.idle", status=result.status, ticks=ticks)
                return
            if max_ticks is not None and ticks >= int(max_ticks):
                return
            if woken is None:
                await asyncio.sleep(poll_s)
                continue
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(woken.wait(), timeout=poll_s)
            rest = MIN_INTERVAL_S - (time.monotonic() - started)
            if rest > 0:
                await asyncio.sleep(rest)


HANDLERS: dict[str, Handler] = {ORCHESTRATE_JOB: run_orchestrate}
