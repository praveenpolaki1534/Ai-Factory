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
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from uuid import UUID

from aifp.core.db import tenant_transaction
from aifp.core.logging import get_logger
from aifp.core.settings import get_settings
from aifp.events.broker import EventBroker
from aifp.jobs.queue import Job
from aifp.jobs.worker import Handler, JobContext, PermanentJobError
from aifp.orchestrator.service import ORCHESTRATE_JOB
from aifp.orchestrator.tick import Limits, tick

log = get_logger(__name__)
DEFAULT_POLL_S = 2.0
MIN_INTERVAL_S = 0.05  # notifications in a burst are handled by one tick


def _limits() -> Limits:
    """The running-task limits from the settings (08 §A6.2)."""
    settings = get_settings()
    return Limits(
        running_per_project=settings.run_max_parallel_tasks,
        running_per_org=settings.org_max_parallel_tasks,
    )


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
            async with (
                ctx.app_sessions() as session,
                tenant_transaction(session, user_id=None, org_id=job.organization_id),
            ):
                result = await tick(session, run_id, limits=_limits())
            ticks += 1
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
