"""Worker runtime: claim loop, leases, retries and periodic maintenance (03 §5, 08 §A7, 05 §6).

The worker only claims job types it has handlers for. A job type whose handler arrives in a later
phase (e.g. ``ingest_document`` extraction in P4) therefore stays ``queued`` instead of being
picked up and faked.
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
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.core.logging import get_logger, redact_text
from aifp.jobs import queue
from aifp.jobs.queue import Job

log = get_logger(__name__)

REAP_LOCK_KEY = 0x41494650_0001  # 'AIFP' + task id, for pg advisory locks
PARTITION_LOCK_KEY = 0x41494650_0002
LOOP_BACKOFF_CAP_S = 30.0  # the longest wait between tries while the database is away


class PermanentJobError(Exception):
    """Raise from a handler to fail the job without retrying (bad payload, missing row, …)."""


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
    returns how many rows it changed, for the log.
    """

    name: str
    lock_key: int
    interval_s: float
    run: Callable[[AsyncSession], Awaitable[int]]
    routine: bool = False  # changes are expected every run: log them at info, not warning


@dataclass
class WorkerConfig:
    concurrency: int
    lease_s: int
    heartbeat_s: int
    poll_interval_s: float = 1.0
    reap_interval_s: float = 60.0
    partition_interval_s: float = 6 * 3600.0
    shutdown_grace_s: float = 60.0
    heartbeat_file: Path | None = None
    # Job types a person is waiting on get slots of their own, so long jobs cannot starve
    # them: ``concurrency`` counts every other job, ``express_slots`` only these.
    express_types: frozenset[str] = frozenset()
    express_slots: int = 0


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
        self._wake = asyncio.Event()
        self._running: dict[int, asyncio.Task[None]] = {}
        self._express: set[int] = set()
        self._last_reap = 0.0
        self._last_partitions = 0.0
        self.processed = 0

    def stop(self) -> None:
        self._stopping.set()
        self._wake.set()

    def wake(self) -> None:
        """Look at the queue now instead of at the next poll (a ``job_wakeup`` notification)."""
        self._wake.set()

    def _lanes(self) -> list[tuple[list[str], int, bool]]:
        """What may be claimed now: (job types, free slots, express) per lane."""
        config = self.config
        express = sorted(t for t in self.handlers if t in config.express_types)
        if not express or config.express_slots <= 0:
            return [(sorted(self.handlers), config.concurrency - len(self._running), False)]
        ordinary = sorted(t for t in self.handlers if t not in config.express_types)
        busy = len(self._express)
        return [
            (express, config.express_slots - busy, True),
            (ordinary, config.concurrency - (len(self._running) - busy), False),
        ]

    async def run(self) -> None:
        log.info(
            "worker.started",
            worker_id=self.worker_id,
            job_types=sorted(self.handlers),
            concurrency=self.config.concurrency,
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
            log.info("worker.stopped", worker_id=self.worker_id, processed=self.processed)

    async def _turn(self) -> int:
        """One look at the queue: periodic work, then claim what fits. Returns jobs claimed."""
        await self._periodic()
        self._wake.clear()  # a notification from here on is seen by the wait in run()
        claimed = 0
        for job_types, free, express in self._lanes():
            for job in await self._claim(free, job_types) if free > 0 else []:
                task = asyncio.create_task(self._execute(job), name=f"job-{job.id}")
                self._running[job.id] = task
                if express:
                    self._express.add(job.id)
                task.add_done_callback(functools.partial(self._forget, job.id))
                claimed += 1
        return claimed

    def _forget(self, job_id: int, _task: asyncio.Task[None]) -> None:
        self._running.pop(job_id, None)
        self._express.discard(job_id)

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

    async def _execute(self, job: Job) -> None:
        handler = self.handlers[job.job_type]
        beat = asyncio.create_task(self._heartbeat_loop(job))
        started = time.perf_counter()
        bound = log.bind(job_id=job.id, job_type=job.job_type, attempt=job.attempts)
        try:
            await handler(job, self.context)
        except asyncio.CancelledError:
            beat.cancel()
            with self._unrecorded(bound, "release"):
                async with self.system_sessions() as session, session.begin():
                    await queue.release(session, job_id=job.id, worker_id=self.worker_id)
                bound.info("job.released")
            raise
        except Exception as exc:
            beat.cancel()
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
            if now - self._last_maintenance.get(task.name, 0.0) < task.interval_s:
                continue
            self._last_maintenance[task.name] = now
            async with self.system_sessions() as session, session.begin():
                if await queue.try_lock(session, task.lock_key):
                    changed = await task.run(session)
                    if changed:
                        emit = log.info if task.routine else log.warning
                        emit("maintenance.changed", task=task.name, count=changed)
        if now - self._last_partitions >= self.config.partition_interval_s:
            self._last_partitions = now
            async with self.system_sessions() as session, session.begin():
                if await queue.try_lock(session, PARTITION_LOCK_KEY):
                    created = await queue.ensure_event_partitions(session)
                    if created:
                        log.info("run_events.partitions_created", count=created)

    async def _drain(self) -> None:
        if not self._running:
            return
        tasks = list(self._running.values())
        _done, pending = await asyncio.wait(tasks, timeout=self.config.shutdown_grace_s)
        for task in pending:
            task.cancel()  # handlers release their jobs on cancellation
        await asyncio.gather(*pending, return_exceptions=True)

    def _touch_heartbeat_file(self) -> None:
        if self.config.heartbeat_file is not None:
            with contextlib.suppress(OSError):
                self.config.heartbeat_file.write_text(str(time.time()), encoding="utf-8")


def heartbeat_age_s(path: Path) -> float | None:
    try:
        return time.time() - float(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
