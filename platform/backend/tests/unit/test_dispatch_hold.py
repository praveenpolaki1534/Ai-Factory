"""The dispatch hold (P8 resilience, :mod:`aifp.sandbox.health`): when new task attempts wait for
the sandboxes, and when a momentary wait holds nothing."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx

from aifp.sandbox.client import LocalProcessSandbox
from aifp.sandbox.health import NO_CAPACITY, POLL_S, UNREACHABLE, SandboxHealth
from aifp.sandbox.runner import RunnerSandbox


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def runner(tmp_path: Path, usage: dict[str, Any], asked: list[int]) -> RunnerSandbox:
    def answer(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/health"
        asked.append(1)
        return httpx.Response(200, json={"status": "ok", **usage})

    return RunnerSandbox(
        "http://runner:8100",
        key_id="worker",
        secret="s" * 40,
        workspace_root=tmp_path,
        transport=httpx.MockTransport(answer),
    )


async def test_the_runner_not_answering_holds_after_a_while(tmp_path: Path) -> None:
    clock = Clock()
    client = runner(tmp_path, {"sandboxes": 3, "capacity": 10, "waiting": 0}, [])
    health = SandboxHealth(client, clock=clock)
    assert await health.hold() is None
    client.health.failures, client.health.failing_since = 5, clock.now - 10
    assert await health.hold() is None  # a short blip holds nothing
    clock.now += 25
    assert await health.hold() == UNREACHABLE
    client.health.ok()
    assert await health.hold() is None


async def test_creates_waiting_for_capacity_hold_new_attempts(tmp_path: Path) -> None:
    clock = Clock()
    usage: dict[str, Any] = {"sandboxes": 10, "capacity": 10, "waiting": 2, "oldest_wait_s": 5.0}
    asked: list[int] = []
    client = runner(tmp_path, usage, asked)
    health = SandboxHealth(client, clock=clock)
    # A create of this worker waiting for the runner's capacity for a minute.
    client.health.waiting(+1)
    assert client.health.capacity_since is not None
    client.health.capacity_since = clock.now - 61
    assert await health.hold() == NO_CAPACITY
    client.health.waiting(-1)

    # The runner's own line: a momentary wait holds nothing, a long one does; it is asked at
    # most every POLL_S.
    assert await health.hold() is None
    usage["oldest_wait_s"] = 75.0
    assert await health.hold() is None  # the answer is still the cached one
    clock.now += POLL_S
    assert await health.hold() == NO_CAPACITY
    assert len(asked) == 2


async def test_the_organizations_quota_wait_holds_its_runs(tmp_path: Path) -> None:
    clock = Clock()
    client = runner(tmp_path, {"waiting": 0}, [])
    org, other = uuid4(), uuid4()

    class Service:
        def quota_waiting_since(self, organization_id: Any) -> float | None:
            return clock.now - 90 if organization_id == org else None

    health = SandboxHealth(client, Service(), clock=clock)  # type: ignore[arg-type]
    assert await health.hold(org) == NO_CAPACITY
    assert await health.hold(other) is None


async def test_the_local_backend_never_holds() -> None:
    assert await SandboxHealth(LocalProcessSandbox()).hold(uuid4()) is None
    assert await SandboxHealth(None).hold() is None


async def test_task_slots_leave_room_for_gates_and_previews(tmp_path: Path) -> None:
    """Twelve parallel tasks filled a host of twelve sandboxes, and every gate got a 429."""
    clock = Clock()
    usage: dict[str, Any] = {"sandboxes": 3, "capacity": 12, "waiting": 0}
    client = runner(tmp_path, usage, [])
    health = SandboxHealth(client, reserved=4, clock=clock)
    assert await health.task_slots() == 8
    usage.pop("capacity")  # the runner stopped saying: the last capacity it said stands
    clock.now += POLL_S
    assert await health.task_slots() == 8
    assert await SandboxHealth(runner(tmp_path, {}, []), reserved=4).task_slots() is None
    tiny = SandboxHealth(runner(tmp_path, {"capacity": 2}, []), reserved=4)
    assert await tiny.task_slots() == 1  # at least one attempt
    assert await SandboxHealth(LocalProcessSandbox()).task_slots() is None

    # The running attempts are counted for all of a worker's orchestrators at most every 2 s,
    # and the ones dispatched meanwhile are added.
    counted: list[int] = []

    async def count() -> int:
        counted.append(1)
        return 5

    assert await health.running_tasks(count) == 5
    health.started(2)
    assert await health.running_tasks(count) == 7
    clock.now += 2
    assert await health.running_tasks(count) == 5
    assert len(counted) == 2


async def test_the_orchestrator_caps_new_attempts_by_the_hosts_free_slots(tmp_path: Path) -> None:
    from aifp.jobs.worker import JobContext
    from aifp.orchestrator import jobs

    client = runner(tmp_path, {"capacity": 10}, [])
    health = SandboxHealth(client, reserved=3)

    class Session:
        async def __aenter__(self) -> Session:
            return self

        async def __aexit__(self, *_: object) -> None:
            return None

        def begin(self) -> Session:
            return self

        async def scalar(self, *_: Any) -> int:
            return 6  # attempts running in every organization

    ctx = JobContext(
        app_sessions=None,  # type: ignore[arg-type]
        services={"sandbox_health": health},
        system_sessions=lambda: Session(),  # type: ignore[arg-type]
    )
    assert await jobs.host_limit(ctx) == 1  # 10 - 3 reserved - 6 running
    assert await jobs.host_limit(JobContext(app_sessions=None)) is None  # type: ignore[arg-type]


async def test_room_counts_the_hosts_live_sandboxes_not_the_attempts(tmp_path: Path) -> None:
    """The 10-build load test ran at most 8 attempts on a host of 10 that held 0 to 7 sandboxes:
    most attempts were with the model, and many never open a sandbox at all."""
    clock = Clock()
    usage: dict[str, Any] = {"sandboxes": 3, "capacity": 10, "waiting": 0}
    asked: list[int] = []
    health = SandboxHealth(runner(tmp_path, usage, asked), reserved=4, clock=clock)
    running = [7]

    async def count() -> int:
        return running[0]

    # 7 attempts hold 3 sandboxes: counting attempts (6 slots) would start none.
    assert await health.room(count) == 3  # min(6 slots - 3 live, 10 capacity - 7 running)

    # Dispatched attempts count as sandboxes until the runner answers again, so the ticks
    # between two answers cannot overshoot.
    running[0] = 2
    clock.now += 2  # the running attempts are counted again
    assert await health.room(count) == 3  # min(6 - 3, 10 - 2)
    health.started(2)
    assert await health.room(count) == 1  # min(6 - 3 - 2, 10 - 4)
    health.started(1)
    assert await health.room(count) == 0
    usage["sandboxes"] = 4  # the runner's next answer: one of the three opened its sandbox
    clock.now += POLL_S
    assert await health.room(count) == 2  # min(6 - 4, 10 - 2)
    assert len(asked) == 2

    # Gates and previews holding the reserve leave no room, however few attempts run.
    usage["sandboxes"] = 7
    clock.now += POLL_S
    assert await health.room(count) == -1

    # Attempts that have not opened a sandbox yet never exceed the host's capacity.
    usage["sandboxes"] = 0
    running[0] = 10
    clock.now += POLL_S
    assert await health.room(count) == 0  # min(6 - 0, 10 - 10)


async def test_room_counts_the_attempts_without_the_runners_live_count(tmp_path: Path) -> None:
    clock = Clock()
    usage: dict[str, Any] = {"capacity": 10, "waiting": 0}  # an older runner: no live count

    async def five() -> int:
        return 5

    health = SandboxHealth(runner(tmp_path, usage, []), reserved=4, clock=clock)
    assert await health.room(five) == 1  # 6 slots - 5 running

    # The runner stops answering: the last capacity stands, the attempts are counted.
    failing = RunnerSandbox(
        "http://runner:8100",
        key_id="worker",
        secret="s" * 40,
        workspace_root=tmp_path,
        transport=httpx.MockTransport(lambda _: httpx.Response(503)),
    )
    health.client = failing
    clock.now += POLL_S
    assert await health.room(five) == 1
    assert await SandboxHealth(LocalProcessSandbox()).room(five) is None
