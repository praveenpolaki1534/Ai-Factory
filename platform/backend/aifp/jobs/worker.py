"""Worker runtime: claim loop, leases, retries and periodic maintenance (03 §5, 08 §A7, 05 §6).

The worker only claims job types it has handlers for. A job type whose handler arrives in a later
phase (e.g. ``ingest_document`` extraction in P4) therefore stays ``queued`` instead of being
picked up and faked.

**Stopping** (:meth:`Worker.stop`, wired to SIGINT/SIGTERM/SIGBREAK by the entrypoint) moves
through :class:`Phase`: ``running`` → ``draining`` (nothing new is claimed; running jobs may finish
within ``shutdown_grace_s``, their leases still renewed) → ``handing_back`` (the rest are
cancelled: handlers close their sandboxes in their ``finally`` blocks, an agent attempt keeps its
worktree for a continuation, and each job goes back to the queue at once with its delivery not
counted, :func:`aifp.jobs.queue.release`) → ``stopped``. A second signal skips the wait. Jobs
whose handler has not ended ``hand_back_s`` after the cancellation are released from here, so
another worker never waits for the lease reaper. Maintenance tasks marked ``at_stop`` (closing
the sandboxes the cancelled handlers could not) run once more on the way out.

**Lanes** (:class:`Lane`): job types with slots of their own, so that long or numerous jobs of
one kind cannot starve another. ``concurrency`` counts only the jobs of no lane: agent attempts
(``task_execute``), checkpoint gates (``gate_run``) and the rest. The worker's entrypoint gives
the run orchestrators (``run_orchestrate``, one per active run, mostly waiting for a wake-up)
a lane sized for many runs, the short jobs that unblock a run or a person (planning, triage,
scope, classification, indexing) a lane of their own, and the file reads a person waits on the
express lane. Three orchestrators and five gate jobs once filled all eight slots of a worker
for ten minutes while agent attempts waited.

Without the graceful path (a process killed on Windows) the reaper re-queues the jobs when their
leases expire, and the next worker's maintenance closes their sandboxes
(:func:`aifp.sandbox.service.close_orphans`): every sandbox a job opens records the job and the
worker (:data:`CURRENT_JOB`), so a sandbox whose job no longer runs under that worker is known to
be orphaned while a live job's never is.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import os
import socket
import time
import traceback
from collections.abc import Awaitable, Callable, Iterator
from contextvars import ContextVar
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.core.logging import get_logger, redact_text
from aifp.jobs import queue
from aifp.jobs.queue import Job

log = get_logger(__name__)

REAP_LOCK_KEY = 0x41494650_0001  # 'AIFP' + task id, for pg advisory locks
PARTITION_LOCK_KEY = 0x41494650_0002
STOP_MAINTENANCE_S = 60.0  # the ``at_stop`` maintenance on the way out, at most


@dataclass(frozen=True, slots=True)
class JobOwner:
    """The job a coroutine runs for and the worker running it."""

    job_id: int
    worker_id: str


# Set around each handler: what the handler opens (a sandbox) records its owner, so that another
# worker can tell an orphan (its job is no longer running under that worker) from a live one.
CURRENT_JOB: ContextVar[JobOwner | None] = ContextVar("aifp_current_job", default=None)


class Phase(StrEnum):
    RUNNING = "running"
    DRAINING = "draining"
    HANDING_BACK = "handing_back"
    STOPPED = "stopped"


LOOP_BACKOFF_CAP_S = 30.0  # the longest wait between tries while the database is away


class PermanentJobError(Exception):
    """Raise from a handler to fail the job without retrying (bad payload, missing row, …)."""


class TransientInfraError(Exception):
    """Infrastructure trouble, not the job's fault: a sandbox backend that is unreachable, at
    capacity or lost a sandbox (:class:`aifp.sandbox.client.SandboxUnavailableError` is one).
    Raised out of a handler, the job goes back to the queue with a growing wait (30 s to
    5 minutes) and its delivery is not counted (:func:`aifp.jobs.queue.defer`); only
    ``WorkerConfig.infra_give_up_s`` of it in a row (an hour) make the job ``dead``."""


@dataclass(frozen=True, slots=True)
class JobContext:
    """What a handler receives besides the job.

    ``app_sessions`` is the RLS-enforced ``aifp_app`` pool: handlers do their work in tenant
    transactions. ``system_sessions`` (``aifp_system``, BYPASSRLS) is for the few reviewed paths
    that need it, such as reading sealed columns to unseal (05 §2); such queries always filter by
    the job's organization explicitly.
    """

    app_sessions: async_sessionmaker[AsyncSession]
    services: dict[str, Any] = field(default_factory=dict)
    system_sessions: async_sessionmaker[AsyncSession] | None = None


Handler = Callable[[Job, JobContext], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class MaintenanceTask:
    """A periodic system-session task from a higher layer (e.g. the budget reaper, 07 §7.4).

    It runs every ``interval_s`` on one worker at a time (``lock_key`` is a PG advisory lock) and
    returns how many rows it changed, for the log. ``at_stop`` runs it once more after a stopping
    worker handed its jobs back.
    """

    name: str
    lock_key: int
    interval_s: float
    run: Callable[[AsyncSession], Awaitable[int]]
    routine: bool = False  # changes are expected every run: log them at info, not warning
    at_stop: bool = False


@dataclass(frozen=True, slots=True)
class Lane:
    """Job types with ``slots`` of their own: they never take one of ``concurrency``'s, and
    other jobs never take theirs. A job type belongs to the first lane that names it."""

    name: str
    job_types: frozenset[str]
    slots: int


DEFAULT_LANE = ""  # the jobs of no lane, counted against ``concurrency``


@dataclass
class WorkerConfig:
    concurrency: int
    lease_s: int
    heartbeat_s: int
    poll_interval_s: float = 1.0
    reap_interval_s: float = 60.0
    partition_interval_s: float = 6 * 3600.0
    # Stopping: running jobs may finish for this long (AIFP_WORKER_DRAIN_TIMEOUT_S), then are
    # cancelled; a handler gets ``hand_back_s`` to clean up before its job is released anyway.
    shutdown_grace_s: float = 120.0
    hand_back_s: float = 30.0
    heartbeat_file: Path | None = None
    # Job types a person is waiting on get slots of their own, so long jobs cannot starve
    # them: ``concurrency`` counts every other job, ``express_slots`` only these.
    express_types: frozenset[str] = frozenset()
    express_slots: int = 0
    lanes: tuple[Lane, ...] = ()  # further lanes (the orchestrators', the control jobs')
    # Infrastructure trouble (TransientInfraError) defers a job without counting the delivery,
    # for at most this long in a row (AIFP_INFRA_GIVE_UP_S); then the job is dead.
    infra_give_up_s: float = 3600.0


def default_worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


class Worker:
    def __init__(
        self,
        *,
        handlers: dict[str, Handler],
        system_sessions: async_sessionmaker[AsyncSession],
        context: JobContext,
        config: WorkerConfig,
        worker_id: str | None = None,
        maintenance: tuple[MaintenanceTask, ...] = (),
    ) -> None:
        self.handlers = handlers
        self.maintenance = maintenance
        self._last_maintenance: dict[str, float] = {}
        self.system_sessions = system_sessions
        self.context = context
        self.config = config
        self.worker_id = worker_id or default_worker_id()
        self._stopping = asyncio.Event()
        self._force = asyncio.Event()  # a second stop: hand back without waiting
        self._wake = asyncio.Event()
        self._running: dict[int, asyncio.Task[None]] = {}
        self._lane_of: dict[int, str] = {}  # running job -> its lane
        self._last_reap = 0.0
        self._last_partitions = 0.0
        self.processed = 0
        self.phase = Phase.RUNNING
        self.handed_back: list[int] = []  # jobs this worker gave back while stopping

    def stop(self) -> None:
        """Stop claiming and drain (the first call); hand back at once (any later call)."""
        if self._stopping.is_set():
            if not self._force.is_set():
                log.warning("worker.stop_now", worker_id=self.worker_id, running=len(self._running))
            self._force.set()
        else:
            log.info(
                "worker.draining",
                worker_id=self.worker_id,
                running=len(self._running),
                drain_timeout_s=self.config.shutdown_grace_s,
            )
            if self.phase is Phase.RUNNING:
                self.phase = Phase.DRAINING
        self._stopping.set()
        self._wake.set()

    def wake(self) -> None:
        """Look at the queue now instead of at the next poll (a ``job_wakeup`` notification)."""
        self._wake.set()

    def lanes(self) -> tuple[Lane, ...]:
        """The configured lanes, the express one first."""
        config = self.config
        express = (
            (Lane("express", config.express_types, config.express_slots),)
            if config.express_types and config.express_slots > 0
            else ()
        )
        return (*express, *(lane for lane in config.lanes if lane.slots > 0))

    def _busy(self, lane: str) -> int:
        return sum(1 for name in self._lane_of.values() if name == lane)

    def _lanes(self) -> list[tuple[list[str], int, str]]:
        """What may be claimed now: (job types, free slots, lane) per lane; the default lane
        (``concurrency``) last."""
        found: list[tuple[list[str], int, str]] = []
        taken: set[str] = set()
        for lane in self.lanes():
            types = sorted(t for t in self.handlers if t in lane.job_types and t not in taken)
            taken.update(types)
            if types:
                found.append((types, lane.slots - self._busy(lane.name), lane.name))
        ordinary = sorted(t for t in self.handlers if t not in taken)
        free = self.config.concurrency - self._busy(DEFAULT_LANE)
        return [*found, (ordinary, free, DEFAULT_LANE)]

    async def run(self) -> None:
        log.info(
            "worker.started",
            worker_id=self.worker_id,
            job_types=sorted(self.handlers),
            concurrency=self.config.concurrency,
            lanes={lane.name: lane.slots for lane in self.lanes()},
        )
        failures = 0
        try:
            while not self._stopping.is_set():
                self._touch_heartbeat_file()
                try:
                    claimed = await self._turn()
                except Exception as exc:  # the database went away: keep going
                    # A restarted or unreachable database must not end the process (E8.4):
                    # wait, longer each time up to LOOP_BACKOFF_CAP_S, and try again.
                    failures += 1
                    delay = min(self.config.poll_interval_s * 2**failures, LOOP_BACKOFF_CAP_S)
                    log.warning(
                        "worker.loop_failed",
                        error_type=type(exc).__name__,
                        error=redact_text(str(exc))[:300],
                        retry_in_s=delay,
                    )
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(self._stopping.wait(), delay)
                    continue
                if failures:
                    log.info("worker.loop_recovered", after_failures=failures)
                    failures = 0
                if not claimed and not self._stopping.is_set():
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(self._wake.wait(), self.config.poll_interval_s)
        finally:
            await self._drain()
            await self._stop_maintenance()
            self.phase = Phase.STOPPED
            log.info(
                "worker.stopped",
                worker_id=self.worker_id,
                processed=self.processed,
                handed_back=len(self.handed_back),
            )

    def _start(self, job: Job, lane: str | bool = DEFAULT_LANE) -> None:
        task = asyncio.create_task(self._execute(job), name=f"job-{job.id}")
        self._running[job.id] = task
        # (True/False: the express lane or not, as callers before lanes said.)
        name = lane if isinstance(lane, str) else ("express" if lane else DEFAULT_LANE)
        self._lane_of[job.id] = name
        task.add_done_callback(functools.partial(self._forget, job.id))

    async def _turn(self) -> int:
        """One look at the queue: periodic work, then claim what fits. Returns jobs claimed."""
        await self._periodic()
        self._wake.clear()  # a notification from here on is seen by the wait in run()
        claimed = 0
        for job_types, free, lane in self._lanes():
            if self._stopping.is_set():
                break  # a signal while maintenance ran: claim nothing more
            for job in await self._claim(free, job_types) if free > 0 and job_types else []:
                self._start(job, lane)
                claimed += 1
        return claimed

    def _forget(self, job_id: int, _task: asyncio.Task[None]) -> None:
        self._running.pop(job_id, None)
        self._lane_of.pop(job_id, None)

    async def run_once(self) -> int:
        """Claim and execute one batch synchronously (tests and tooling). Returns jobs run."""
        jobs = await self._claim(self.config.concurrency, sorted(self.handlers))
        await asyncio.gather(*(self._execute(job) for job in jobs))
        return len(jobs)

    async def _claim(self, limit: int, job_types: list[str]) -> list[Job]:
        async with self.system_sessions() as session, session.begin():
            return await queue.claim(
                session,
                worker_id=self.worker_id,
                job_types=job_types,
                limit=limit,
                lease_s=self.config.lease_s,
            )

    async def _release(self, job: Job | int, bound: Any) -> None:
        job_id = job if isinstance(job, int) else job.id
        async with self.system_sessions() as session, session.begin():
            await queue.release(session, job_id=job_id, worker_id=self.worker_id)
        if job_id not in self.handed_back:
            self.handed_back.append(job_id)
        bound.info("job.released")

    async def _execute(self, job: Job) -> None:
        handler = self.handlers[job.job_type]
        beat = asyncio.create_task(self._heartbeat_loop(job))
        started = time.perf_counter()
        bound = log.bind(job_id=job.id, job_type=job.job_type, attempt=job.attempts)
        owner = CURRENT_JOB.set(JobOwner(job.id, self.worker_id))
        try:
            await handler(job, self.context)
        except asyncio.CancelledError:
            beat.cancel()
            with self._unrecorded(bound, "release"):
                await self._release(job, bound)
            raise
        except TransientInfraError as exc:
            beat.cancel()
            current = asyncio.current_task()
            if self.phase is Phase.HANDING_BACK and current is not None and current.cancelling():
                await self._release(job, bound)
                return
            error = {
                "type": type(exc).__name__,
                "message": redact_text(str(exc))[:500],
            }
            with self._unrecorded(bound, "defer"):
                async with self.system_sessions() as session, session.begin():
                    deferred = await queue.defer(
                        session,
                        job=job,
                        worker_id=self.worker_id,
                        error=error,
                        give_up_s=self.config.infra_give_up_s,
                    )
                bound.warning(
                    "job.deferred_infra",
                    outcome=deferred.status,
                    retry_in_s=round(deferred.delay_s, 1),
                    infra_retries=deferred.retries,
                    error_type=type(exc).__name__,
                    error=redact_text(str(exc))[:300],
                )
        except Exception as exc:
            beat.cancel()
            current = asyncio.current_task()
            if self.phase is Phase.HANDING_BACK and current is not None and current.cancelling():
                # Cancelled for the hand-back, but the handler turned the cancellation into an
                # error on its way out: the job did not fail, the worker stopped under it.
                await self._release(job, bound)
                return
            retryable = not isinstance(exc, PermanentJobError)
            # jobs.last_error is visible to the tenant (policy tenant_read): redact like logs.
            error = {
                "code": "handler_error",
                "type": type(exc).__name__,
                "message": redact_text(str(exc))[:500],
                "trace": redact_text(traceback.format_exc(limit=5))[-2000:],
            }
            with self._unrecorded(bound, "fail"):
                async with self.system_sessions() as session, session.begin():
                    outcome = await queue.fail(
                        session, job=job, worker_id=self.worker_id, error=error, retryable=retryable
                    )
                bound.warning("job.failed", outcome=outcome, error_type=type(exc).__name__)
        else:
            beat.cancel()
            with self._unrecorded(bound, "complete"):
                async with self.system_sessions() as session, session.begin():
                    still_owned = await queue.complete(
                        session, job_id=job.id, worker_id=self.worker_id
                    )
                bound.info(
                    "job.succeeded" if still_owned else "job.completed_after_lease_loss",
                    duration_ms=round((time.perf_counter() - started) * 1000, 1),
                )
        finally:
            CURRENT_JOB.reset(owner)
            self.processed += 1

    @staticmethod
    @contextlib.contextmanager
    def _unrecorded(bound: Any, step: str) -> Iterator[None]:
        """Recording a job's outcome failed (the database went away): the job stays
        ``running`` and the reaper delivers it again once its lease expires; the handlers are
        idempotent for that (08 §A14)."""
        try:
            yield
        except Exception as exc:
            bound.warning(
                "job.outcome_unrecorded",
                step=step,
                error_type=type(exc).__name__,
                error=redact_text(str(exc))[:300],
            )

    async def _heartbeat_loop(self, job: Job) -> None:
        while True:
            await asyncio.sleep(self.config.heartbeat_s)
            try:
                async with self.system_sessions() as session, session.begin():
                    owned = await queue.heartbeat(
                        session,
                        job_id=job.id,
                        worker_id=self.worker_id,
                        lease_s=self.config.lease_s,
                    )
            except Exception as exc:  # one lost beat must not end the others
                log.warning(
                    "job.heartbeat_failed",
                    job_id=job.id,
                    error_type=type(exc).__name__,
                    error=redact_text(str(exc))[:300],
                )
                continue
            if not owned:
                log.warning("job.lease_lost", job_id=job.id, job_type=job.job_type)
                return

    async def _periodic(self) -> None:
        now = time.monotonic()
        if now - self._last_reap >= self.config.reap_interval_s:
            self._last_reap = now
            async with self.system_sessions() as session, session.begin():
                if await queue.try_lock(session, REAP_LOCK_KEY):
                    reaped = await queue.reap_expired(session)
                    if reaped:
                        log.warning("jobs.reaped", count=reaped)
        for task in self.maintenance:
            # Each task runs on the first pass (a starting worker closes what a stopped one left
            # open at once), then every interval. The monotonic clock starts near zero on a
            # fresh host, so "never ran" is not "ran at 0".
            last = self._last_maintenance.get(task.name)
            if last is not None and now - last < task.interval_s:
                continue
            self._last_maintenance[task.name] = now
            await self._maintain(task)
        if now - self._last_partitions >= self.config.partition_interval_s:
            self._last_partitions = now
            async with self.system_sessions() as session, session.begin():
                if await queue.try_lock(session, PARTITION_LOCK_KEY):
                    created = await queue.ensure_event_partitions(session)
                    if created:
                        log.info("run_events.partitions_created", count=created)

    async def _maintain(self, task: MaintenanceTask) -> None:
        async with self.system_sessions() as session, session.begin():
            if await queue.try_lock(session, task.lock_key):
                changed = await task.run(session)
                if changed:
                    emit = log.info if task.routine else log.warning
                    emit("maintenance.changed", task=task.name, count=changed)

    async def _drain(self) -> None:
        """Let running jobs finish within the drain timeout (or until a second stop), then hand
        the rest back: cancel them, give their handlers ``hand_back_s`` to clean up, and release
        from here the jobs whose handlers did not end in that time."""
        if not self._running:
            return
        tasks = list(self._running.values())
        finished = asyncio.ensure_future(asyncio.wait(tasks, timeout=self.config.shutdown_grace_s))
        forced = asyncio.ensure_future(self._force.wait())
        try:
            await asyncio.wait({finished, forced}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for waiter in (finished, forced):
                waiter.cancel()
            await asyncio.gather(finished, forced, return_exceptions=True)
        pending = {job_id: task for job_id, task in self._running.items() if not task.done()}
        if not pending:
            return
        self.phase = Phase.HANDING_BACK
        log.warning(
            "worker.handing_back",
            worker_id=self.worker_id,
            jobs=sorted(pending),
            forced=self._force.is_set(),
        )
        for task in pending.values():
            task.cancel()  # handlers close their sandboxes; _execute releases the job
        _done, stuck = await asyncio.wait(pending.values(), timeout=self.config.hand_back_s)
        for job_id, task in pending.items():
            if task in stuck:
                # The handler is still cleaning up: give the job back now, another worker
                # takes it; whatever it leaves open is closed as an orphan.
                with contextlib.suppress(Exception):
                    await self._release(job_id, log.bind(job_id=job_id, stuck=True))

    async def _stop_maintenance(self) -> None:
        """The ``at_stop`` maintenance once more (closing what the cancelled handlers left open),
        bounded, never failing the shutdown."""
        for task in self.maintenance:
            if not task.at_stop:
                continue
            try:
                await asyncio.wait_for(self._maintain(task), STOP_MAINTENANCE_S)
            except Exception as exc:  # the worker is stopping either way
                log.warning("maintenance.at_stop_failed", task=task.name, error=type(exc).__name__)

    def _touch_heartbeat_file(self) -> None:
        if self.config.heartbeat_file is not None:
            with contextlib.suppress(OSError):
                self.config.heartbeat_file.write_text(str(time.time()), encoding="utf-8")


def heartbeat_age_s(path: Path) -> float | None:
    try:
        return time.time() - float(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
