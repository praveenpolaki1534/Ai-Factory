"""A stopping worker (aifp.jobs.worker, aifp.main_worker): the phases it moves through, jobs that
finish within the drain timeout, jobs handed back after it (their handlers cancelled, their jobs
released without a counted delivery), a second signal that skips the wait, a handler that does
not end, and the signal handlers on loops with and without ``add_signal_handler``. The queue is a
recording fake; ``tests/integration/test_worker_restart.py`` runs the same on PostgreSQL."""

from __future__ import annotations

import asyncio
import signal
import sys
import time
from collections.abc import Callable
from typing import Any

import pytest

from aifp import main_worker
from aifp.jobs.queue import Job
from aifp.jobs.worker import (
    CURRENT_JOB,
    JobContext,
    JobOwner,
    MaintenanceTask,
    Phase,
    Worker,
    WorkerConfig,
)


class Result:
    rowcount = 1

    def __iter__(self) -> Any:
        return iter(())


class Session:
    """Records the statements the worker sends; claims nothing, locks nothing."""

    def __init__(self, sent: list[tuple[str, dict[str, Any]]]) -> None:
        self.sent = sent

    async def __aenter__(self) -> Session:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    def begin(self) -> Session:
        return self

    async def execute(self, statement: Any, params: dict[str, Any] | None = None) -> Result:
        self.sent.append((str(statement), params or {}))
        return Result()

    async def scalar(self, statement: Any, params: dict[str, Any] | None = None) -> bool:
        self.sent.append((str(statement), params or {}))
        return True  # the advisory locks


def released(sent: list[tuple[str, dict[str, Any]]]) -> list[int]:
    return [p["id"] for s, p in sent if "GREATEST(attempts - 1, 0)" in s]


def outcome(sent: list[tuple[str, dict[str, Any]]], word: str) -> list[int]:
    return [p["id"] for s, p in sent if f"status = {word}" in s or f"SET status = '{word}'" in s]


def phase_of(w: Worker) -> Phase:
    """The worker's phase, read afresh (an assert on `w.phase` would narrow it)."""
    return w.phase


def worker(
    handler: Callable[[Job, JobContext], Any],
    *,
    grace: float = 5.0,
    hand_back: float = 1.0,
    maintenance: tuple[MaintenanceTask, ...] = (),
) -> tuple[Worker, list[tuple[str, dict[str, Any]]]]:
    sent: list[tuple[str, dict[str, Any]]] = []
    made = Worker(
        handlers={"t": handler},
        system_sessions=lambda: Session(sent),  # type: ignore[arg-type]
        context=JobContext(app_sessions=None),  # type: ignore[arg-type]
        config=WorkerConfig(
            concurrency=4,
            lease_s=60,
            heartbeat_s=3600,
            poll_interval_s=0.01,
            shutdown_grace_s=grace,
            hand_back_s=hand_back,
        ),
        worker_id="host:1",
        maintenance=maintenance,
    )
    return made, sent


def job(job_id: int) -> Job:
    return Job(job_id, None, "default", "t", {}, 1, 5, 0)


async def test_stop_drains_then_hands_back_what_is_still_running() -> None:
    cleaned: list[int] = []
    owners: list[JobOwner | None] = []

    async def handler(j: Job, _ctx: JobContext) -> None:
        owners.append(CURRENT_JOB.get())
        try:
            await asyncio.sleep(0.05 if j.id == 1 else 3600)
        finally:
            cleaned.append(j.id)  # a handler's finally closes its sandbox

    w, sent = worker(handler, grace=0.3)
    assert phase_of(w) is Phase.RUNNING
    w._start(job(1), False)
    w._start(job(2), False)
    await asyncio.sleep(0)
    w.stop()
    assert phase_of(w) is Phase.DRAINING
    started = time.monotonic()
    await w._drain()
    assert 0.25 <= time.monotonic() - started < 2
    assert w.phase is Phase.HANDING_BACK
    assert owners == [JobOwner(1, "host:1"), JobOwner(2, "host:1")]
    assert CURRENT_JOB.get() is None  # only inside the handler
    assert sorted(cleaned) == [1, 2]
    # The quick job finished within the drain; the other went back, its delivery not counted.
    assert outcome(sent, "'succeeded'") == [1]
    assert released(sent) == [2]
    assert w.handed_back == [2]


async def test_a_second_stop_hands_back_at_once() -> None:
    async def forever(_j: Job, _ctx: JobContext) -> None:
        await asyncio.sleep(3600)

    w, sent = worker(forever, grace=60.0)
    w._start(job(7), False)
    await asyncio.sleep(0)
    w.stop()
    drain = asyncio.create_task(w._drain())
    await asyncio.sleep(0.05)
    assert not drain.done()  # draining: up to a minute
    started = time.monotonic()
    w.stop()  # Ctrl+C again
    await asyncio.wait_for(drain, 5)
    assert time.monotonic() - started < 2
    assert released(sent) == [7]


async def test_a_handler_that_does_not_end_is_released_from_the_worker() -> None:
    async def stubborn(_j: Job, _ctx: JobContext) -> None:
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            await asyncio.sleep(3600)  # stuck cleaning up

    w, sent = worker(stubborn, grace=0.05, hand_back=0.2)
    w._start(job(3), False)
    await asyncio.sleep(0)
    w.stop()
    started = time.monotonic()
    await w._drain()
    assert time.monotonic() - started < 2
    assert released(sent) == [3]  # given back from here, not left for the reaper
    for task in list(w._running.values()):
        task.cancel()


async def test_a_cancellation_turned_into_an_error_is_not_a_failed_delivery() -> None:
    async def converts(_j: Job, _ctx: JobContext) -> None:
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError as exc:
            raise RuntimeError("connection closed") from exc

    w, sent = worker(converts, grace=0.05)
    w._start(job(4), False)
    await asyncio.sleep(0)
    w.stop()
    await w._drain()
    assert released(sent) == [4]
    assert not [s for s, _ in sent if "last_error = CAST" in s]  # queue.fail never ran


async def test_the_loop_stops_claiming_and_runs_the_stop_maintenance() -> None:
    ran: list[str] = []

    async def cleanup(_session: Any) -> int:
        ran.append("orphans")
        return 0

    async def nothing(_j: Job, _ctx: JobContext) -> None:
        return None

    task = MaintenanceTask("sandbox_orphans", 1, 3600.0, cleanup, at_stop=True)
    w, sent = worker(nothing, maintenance=(task,))
    loop = asyncio.create_task(w.run())
    await asyncio.sleep(0.1)
    claims = sum("UPDATE jobs SET status = 'running'" in s for s, _ in sent)
    assert claims > 0
    w.stop()
    await asyncio.wait_for(loop, 5)
    assert w.phase is Phase.STOPPED
    assert ran == ["orphans", "orphans"]  # at start (first maintenance pass) and on the way out
    assert sum("UPDATE jobs SET status = 'running'" in s for s, _ in sent) == claims


class LoopWithoutSignals:
    """A Windows event loop: no add_signal_handler."""

    def __init__(self) -> None:
        self.soon: list[Callable[[], None]] = []

    def add_signal_handler(self, *_: Any) -> None:
        raise NotImplementedError

    def call_soon_threadsafe(self, callback: Callable[[], None]) -> None:
        self.soon.append(callback)


def test_every_stop_signal_is_caught_on_windows_loops(monkeypatch: pytest.MonkeyPatch) -> None:
    installed: dict[int, Any] = {}
    monkeypatch.setattr(signal, "signal", lambda s, h: installed.__setitem__(s, h))
    loop = LoopWithoutSignals()
    stops: list[str] = []
    main_worker.install_signal_handlers(loop, lambda: stops.append("stop"))  # type: ignore[arg-type]
    expected = {signal.SIGINT, signal.SIGTERM}
    if sys.platform == "win32":
        expected.add(signal.SIGBREAK)
    assert set(installed) == expected
    installed[signal.SIGINT](signal.SIGINT, None)
    installed[signal.SIGINT](signal.SIGINT, None)  # each signal reaches the worker
    assert len(loop.soon) == 2
    for callback in loop.soon:
        callback()
    assert stops == ["stop", "stop"]


def test_loops_with_signal_support_get_the_handler_directly() -> None:
    added: list[tuple[int, Any]] = []

    class Loop:
        def add_signal_handler(self, sig: int, callback: Any) -> None:
            added.append((sig, callback))

    def stop() -> None:
        return None

    main_worker.install_signal_handlers(Loop(), stop)  # type: ignore[arg-type]
    assert [s for s, _ in added] == main_worker.signals()
    assert all(callback is stop for _, callback in added)
