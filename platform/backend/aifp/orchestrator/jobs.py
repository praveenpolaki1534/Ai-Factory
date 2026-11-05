"""Worker handlers for orchestration (08 §A6.1).

``run_orchestrate``: one job per active run; its holder is that run's orchestrator. It ticks the
run (one short transaction per tick) every ``orchestrator_poll_s`` (2 s) until the run is
terminal or suspended. A resume or cancel enqueues it again (deduplicated per run). Ticks are
idempotent, so a job re-claimed after a lost lease simply continues (08 §A14).

``task_execute`` arrives with the agent runtime (E3.3); until then dispatched attempts stay queued.
LISTEN-based wake-ups (``run_wakeup``) replace part of the polling in a later slice.
"""

from __future__ import annotations

import asyncio
from uuid import UUID

from aifp.core.db import tenant_transaction
from aifp.core.logging import get_logger
from aifp.jobs.queue import Job
from aifp.jobs.worker import Handler, JobContext, PermanentJobError
from aifp.orchestrator.service import ORCHESTRATE_JOB
from aifp.orchestrator.tick import tick

log = get_logger(__name__)
DEFAULT_POLL_S = 2.0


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
    ticks = 0
    while True:
        async with (
            ctx.app_sessions() as session,
            tenant_transaction(session, user_id=None, org_id=job.organization_id),
        ):
            result = await tick(session, run_id)
        ticks += 1
        if result.dispatched:
            bound.info("orchestrator.dispatched", count=len(result.dispatched))
        if not result.active:
            bound.info("orchestrator.idle", status=result.status, ticks=ticks)
            return
        if max_ticks is not None and ticks >= int(max_ticks):
            return
        await asyncio.sleep(poll_s)


HANDLERS: dict[str, Handler] = {ORCHESTRATE_JOB: run_orchestrate}
