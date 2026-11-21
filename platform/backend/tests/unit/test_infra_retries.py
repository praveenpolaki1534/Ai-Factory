"""Infrastructure trouble never fails work quickly (P8 resilience): the waits between tries, the
streak a task keeps, a job deferred without counting its delivery, a dead job's reason, and gates
tried again within one attempt. ``tests/integration/test_jobs.py`` and
``tests/integration/test_retry_carry_over.py`` run the same on PostgreSQL."""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest

from aifp.gates.runner import GateOutcome, GateRunner
from aifp.jobs import queue
from aifp.jobs.queue import DeadJob, Deferred, Job
from aifp.jobs.worker import (
    JobContext,
    PermanentJobError,
    TransientInfraError,
    Worker,
    WorkerConfig,
)
from aifp.orchestrator.service import infra_streak
from aifp.sandbox.client import SandboxUnavailableError
from aifp.sandbox.runner import SandboxLostError


class Fixed(random.Random):
    def __init__(self, value: float) -> None:
        super().__init__()
        self.value = value

    def random(self) -> float:
        return self.value


def test_infrastructure_waits_grow_from_30_seconds_to_5_minutes() -> None:
    middle = [queue.infra_retry_delay_s(n, Fixed(0.5)) for n in range(7)]
    assert middle == [30.0, 60.0, 120.0, 240.0, 300.0, 300.0, 300.0]
    assert queue.infra_retry_delay_s(0, Fixed(0.0)) == 22.5  # -25%
    assert queue.infra_retry_delay_s(9, Fixed(1.0)) == 375.0  # +25% of the cap
    assert 22.5 <= queue.infra_retry_delay_s(0) <= 37.5


def test_a_task_keeps_its_infrastructure_streak_until_another_outcome() -> None:
    now = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)
    assert infra_streak(None, now) == (now, 0)
    assert infra_streak({"message": "gate failed"}, now) == (now, 0)  # a counted failure: new
    earlier = now - timedelta(minutes=40)
    kept = {"infra_since": earlier.isoformat(), "infra_retries": 7, "message": "busy"}
    assert infra_streak(kept, now) == (earlier, 7)
    assert infra_streak({"infra_since": "not a time"}, now) == (now, 0)


def test_sandbox_trouble_is_transient_infrastructure() -> None:
    assert isinstance(SandboxUnavailableError("busy"), TransientInfraError)
    lost = SandboxLostError("404 no such sandbox")
    assert isinstance(lost, TransientInfraError)
    assert isinstance(lost, RuntimeError)  # callers that handled the bare 404 still do


def test_a_job_dead_after_an_hour_of_infrastructure_trouble_says_so() -> None:
    error = {
        "code": "infra_timeout",
        "type": "TransientInfraError",
        "message": "checkpoint final: a gate hit an infrastructure error",
        "infra_retries": 14,
    }
    dead = DeadJob(1, error)
    assert dead.infra_timeout
    assert not dead.lease_lost
    assert dead.describe() == (
        "infrastructure trouble on each of its last 14 deliveries, for over an hour; the last: "
        "TransientInfraError: checkpoint final: a gate hit an infrastructure error"
    )
    assert "failed on each of 5 deliveries" in DeadJob(5, {"type": "E", "message": "x"}).describe()


class Session:
    async def __aenter__(self) -> Session:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    def begin(self) -> Session:
        return self


async def test_a_handler_with_infrastructure_trouble_defers_its_job(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deferred: list[tuple[int, dict[str, Any], float]] = []
    failed: list[tuple[int, bool]] = []

    async def defer(session: Any, *, job: Job, worker_id: str, error: dict[str, Any],
                    give_up_s: float, **_: Any) -> Deferred:  # fmt: skip
        deferred.append((job.id, error, give_up_s))
        return Deferred("queued", 30.0, 1)

    async def fail(session: Any, *, job: Job, retryable: bool = True, **_: Any) -> str:
        failed.append((job.id, retryable))
        return "queued"

    monkeypatch.setattr(queue, "defer", defer)
    monkeypatch.setattr(queue, "fail", fail)

    async def handler(job: Job, _ctx: JobContext) -> None:
        if job.id == 1:
            raise SandboxUnavailableError("sandbox-runner answered 502: engine_error")
        if job.id == 2:
            raise PermanentJobError("bad payload")
        raise RuntimeError("a bug")

    worker = Worker(
        handlers={"t": handler},
        system_sessions=lambda: Session(),  # type: ignore[arg-type]
        context=JobContext(app_sessions=None),  # type: ignore[arg-type]
        config=WorkerConfig(concurrency=4, lease_s=60, heartbeat_s=3600, infra_give_up_s=1800),
        worker_id="host:1",
    )
    for job_id in (1, 2, 3):
        await worker._execute(Job(job_id, None, "default", "t", {}, 1, 5, 0))
    assert deferred == [
        (
            1,
            {
                "type": "SandboxUnavailableError",
                "message": "sandbox-runner answered 502: engine_error",
            },
            1800,
        )
    ]
    assert failed == [(2, False), (3, True)]  # real failures count as before


async def test_gates_with_infrastructure_trouble_run_again_within_the_attempt() -> None:
    runs: list[list[str]] = []
    script = {
        "compile": ["pass"],
        "unit_tests": ["error", "error", "pass"],
        "e2e_tests": ["error", "fail"],
    }

    class Gates:
        async def run(self, **kwargs: Any) -> list[GateOutcome]:
            runs.append(list(kwargs["gates"]))
            return [GateOutcome(g, script[g].pop(0)) for g in kwargs["gates"]]  # type: ignore[arg-type]

    gates = Gates()
    ids = {"organization_id": uuid4(), "project_id": uuid4(), "run_id": uuid4()}
    outcomes = await GateRunner.run_settled(
        gates,  # type: ignore[arg-type]
        waits=(0.0, 0.0, 0.0),
        **ids,
        gates=["compile", "unit_tests", "e2e_tests"],
    )
    # Only the gates with trouble run again, until none is left; each keeps its last outcome
    # and its place.
    assert runs == [["compile", "unit_tests", "e2e_tests"], ["unit_tests", "e2e_tests"],
                    ["unit_tests"]]  # fmt: skip
    assert [(o.gate_type, o.status) for o in outcomes] == [
        ("compile", "pass"),
        ("unit_tests", "pass"),
        ("e2e_tests", "fail"),
    ]

    # Out of retries: the trouble stays an error for the caller's infrastructure policy.
    script.update(unit_tests=["error", "error"], compile=["pass"], e2e_tests=["pass"])
    runs.clear()
    outcomes = await GateRunner.run_settled(
        gates,  # type: ignore[arg-type]
        waits=(0.0,),
        **ids,
        gates=["compile", "unit_tests", "e2e_tests"],
    )
    assert [o.status for o in outcomes] == ["pass", "error", "pass"]
    assert len(runs) == 2
