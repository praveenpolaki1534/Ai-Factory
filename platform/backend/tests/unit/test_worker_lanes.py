"""Worker lanes (P8, :class:`aifp.jobs.worker.Lane`): the run orchestrators and the short control
jobs have slots of their own and never take the agent and gate jobs' (``concurrency``). Three
orchestrators and five gate jobs once filled a worker's eight slots while agent attempts and a
scope proposal waited ten minutes."""

from __future__ import annotations

import asyncio
from typing import Any

from aifp import main_worker
from aifp.core.settings import Settings
from aifp.jobs.queue import Job
from aifp.jobs.worker import JobContext, Lane, Worker, WorkerConfig

TYPES = ("run_orchestrate", "propose_scope", "task_execute", "gate_run", "workspace_read")


def worker(**config: Any) -> Worker:
    async def handler(_job: Job, _ctx: JobContext) -> None:
        await asyncio.sleep(3600)

    values: dict[str, Any] = {
        "concurrency": 3,
        "lease_s": 60,
        "heartbeat_s": 3600,
        "express_types": frozenset({"workspace_read"}),
        "express_slots": 1,
        "lanes": (
            Lane("orchestrator", frozenset({"run_orchestrate"}), 4),
            Lane("control", frozenset({"propose_scope"}), 2),
        ),
    }
    values.update(config)
    return Worker(
        handlers=dict.fromkeys(TYPES, handler),
        system_sessions=None,  # type: ignore[arg-type]
        context=JobContext(app_sessions=None),  # type: ignore[arg-type]
        config=WorkerConfig(**values),
        worker_id="host:1",
    )


def job(job_id: int, job_type: str) -> Job:
    return Job(job_id, None, "default", job_type, {}, 1, 5, 0)


async def test_each_lane_counts_only_its_own_jobs() -> None:
    w = worker()
    assert w._lanes() == [
        (["workspace_read"], 1, "express"),
        (["run_orchestrate"], 4, "orchestrator"),
        (["propose_scope"], 2, "control"),
        (["gate_run", "task_execute"], 3, ""),
    ]
    for n in range(1, 4):  # three long-lived orchestrators
        w._start(job(n, "run_orchestrate"), "orchestrator")
    w._start(job(10, "gate_run"), "")
    w._start(job(11, "propose_scope"), "control")
    free = {lane: slots for _types, slots, lane in w._lanes()}
    # The orchestrators take none of the agent and gate slots.
    assert free == {"express": 1, "orchestrator": 1, "control": 1, "": 2}
    for task in list(w._running.values()):
        task.cancel()
    await asyncio.gather(*w._running.values(), return_exceptions=True)
    await asyncio.sleep(0)
    assert w._lane_of == {}


async def test_a_turn_claims_per_lane(monkeypatch: Any) -> None:
    w = worker()
    asked: list[tuple[int, list[str]]] = []
    queued = {
        "run_orchestrate": [job(1, "run_orchestrate"), job(2, "run_orchestrate")],
        "propose_scope": [job(3, "propose_scope")],
        "task_execute": [job(4, "task_execute"), job(5, "task_execute")],
    }

    async def claim(limit: int, job_types: list[str]) -> list[Job]:
        asked.append((limit, job_types))
        found = [j for t in job_types for j in queued.pop(t, [])]
        return found[:limit]

    async def periodic() -> None:
        return None

    monkeypatch.setattr(w, "_claim", claim)
    monkeypatch.setattr(w, "_periodic", periodic)
    assert await w._turn() == 5
    assert asked == [
        (1, ["workspace_read"]),
        (4, ["run_orchestrate"]),
        (2, ["propose_scope"]),
        (3, ["gate_run", "task_execute"]),
    ]
    assert sorted(w._lane_of.values()) == ["", "", "control", "orchestrator", "orchestrator"]
    for task in list(w._running.values()):
        task.cancel()
    await asyncio.gather(*w._running.values(), return_exceptions=True)


def test_without_lanes_every_job_shares_concurrency() -> None:
    w = worker(lanes=(), express_slots=0)
    assert w._lanes() == [(sorted(TYPES), 3, "")]


def test_the_worker_entrypoint_gives_orchestrators_and_control_jobs_their_lanes() -> None:
    settings = Settings()
    assert settings.worker_concurrency == 16
    lanes = {lane.name: lane for lane in main_worker.worker_lanes(settings)}
    assert lanes["orchestrator"].job_types == {"run_orchestrate"}
    assert lanes["orchestrator"].slots == settings.worker_orchestrator_slots == 32
    control = lanes["control"].job_types
    assert {"run_plan", "run_triage", "propose_scope", "classify_document", "index_codebase"} <= (
        control
    )
    assert not control & {"task_execute", "gate_run", "run_orchestrate"}
    assert lanes["control"].slots == settings.worker_control_slots == 6
