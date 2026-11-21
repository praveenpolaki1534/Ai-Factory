"""Sandboxes under load (P8 resilience): the runner client against a simulated runner that loses
sandboxes, answers late or is at capacity; the gates starting a step over in a new sandbox when
the runner lost theirs; and the sandbox service keeping a directory's containers while another
record of the process still uses them."""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest

from aifp.gates.runner import GateOutcome, GateRunner
from aifp.sandbox import service as sandbox_service
from aifp.sandbox.client import SandboxUnavailableError
from aifp.sandbox.runner import RunnerCapacityError, RunnerSandbox, SandboxLostError, sign
from aifp.sandbox.service import SandboxRef, SandboxService

SECRET = "s" * 40
ORG, PROJECT = "0193a000-0000-7000-8000-000000000001", "0193a000-0000-7000-8000-000000000002"


class Runner:
    """A runner whose sandboxes can be lost, whose polls can fail and whose capacity can be
    used up. Every request's signature is checked."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, Any]] = []
        self.sandboxes: set[str] = set()
        self.full = 0  # creates answered 429 capacity_exhausted before one is admitted
        self.poll_failures = 0  # polls answered 502 before the command's state
        self.lose_on_poll = False  # the sandbox vanishes while its command runs

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.raw_path.decode()
        headers = request.headers
        assert headers["x-aifp-signature"] == sign(
            SECRET,
            headers["x-aifp-timestamp"],
            headers["x-aifp-nonce"],
            request.method,
            path,
            request.content,
        )
        body: Any = json.loads(request.content) if request.content else {}
        self.calls.append((request.method, path, body))
        if request.method == "POST" and path == "/v1/sandboxes":
            if self.full > 0:
                self.full -= 1
                detail = "the sandbox host is at capacity (2 of 2 sandboxes live, 1 waiting)"
                return httpx.Response(429, json={"code": "capacity_exhausted", "detail": detail})
            self.sandboxes.add(body["sandbox_id"])
            return httpx.Response(201, json={"sandbox_id": body["sandbox_id"]})
        sandbox_id = path.split("/")[3] if path.startswith("/v1/sandboxes/") else ""
        if request.method == "DELETE" and path.count("/") == 3:
            self.sandboxes.discard(sandbox_id)
            return httpx.Response(200, json={"status": "destroyed"})
        if sandbox_id not in self.sandboxes:
            return httpx.Response(404, json={"code": "not_found", "detail": "no such sandbox"})
        if request.method == "POST" and path.endswith("/exec"):
            return httpx.Response(202, json={"exec_id": body["exec_id"], "status": "running"})
        if request.method == "GET" and "/exec/" in path:
            if self.lose_on_poll:
                self.sandboxes.discard(sandbox_id)
                return httpx.Response(404, json={"code": "not_found", "detail": "no such sandbox"})
            if self.poll_failures > 0:
                self.poll_failures -= 1
                return httpx.Response(502, json={"code": "engine_error", "detail": "slow"})
            return httpx.Response(200, json={"status": "exited", "exit_code": 0, "stdout": "ok"})
        if request.method == "POST" and path.endswith("/services"):
            return httpx.Response(201, json={"service_id": body["service_id"]})
        if request.method == "DELETE" and "/services/" in path:
            return httpx.Response(200, json={"status": "exited", "log_tail": ""})
        return httpx.Response(404, json={"code": "not_found", "detail": "no such route"})


def client(runner: Runner, root: Path) -> RunnerSandbox:
    made = RunnerSandbox(
        "http://runner:8100",
        key_id="worker",
        secret=SECRET,
        workspace_root=root,
        transport=httpx.MockTransport(runner),
    )
    made.capacity_pause_s = 0.0
    return made


@pytest.fixture
def workdir(tmp_path: Path) -> Path:
    work = tmp_path / ORG / PROJECT / "worktrees" / "_run-1"
    work.mkdir(parents=True)
    return work


def created(runner: Runner) -> list[str]:
    return [c[2]["sandbox_id"] for c in runner.calls if c[:2] == ("POST", "/v1/sandboxes")]


async def test_a_sandbox_lost_while_its_command_runs_is_forgotten_and_counted(
    tmp_path: Path, workdir: Path
) -> None:
    runner = Runner()
    sandbox = client(runner, tmp_path)
    assert (await sandbox.exec(workdir, ["true"])).status == "exited"
    assert sandbox.losses(workdir) == 0

    # Polling a command whose sandbox the runner no longer has: the work there is gone.
    runner.lose_on_poll = True
    with pytest.raises(SandboxLostError, match="no such sandbox"):
        await sandbox.exec(workdir, ["pytest"])
    assert sandbox.losses(workdir) == 1
    assert sandbox.known(workdir) == []
    # Lost is infrastructure (a 404 that is not a verdict), and the next command gets a new one.
    runner.lose_on_poll = False
    assert (await sandbox.exec(workdir, ["true"])).status == "exited"
    assert len(created(runner)) == 2

    # A sandbox gone before the first request of a command is made again (once) and counted.
    runner.sandboxes.clear()
    assert (await sandbox.exec(workdir, ["true"])).status == "exited"
    assert (len(created(runner)), sandbox.losses(workdir)) == (3, 2)

    # A service stop in a lost sandbox says so instead of a bare refusal.
    handle = await sandbox.start_service(workdir, "backend", ["serve"], port=8000)
    runner.sandboxes.clear()
    with pytest.raises(SandboxLostError):
        await sandbox.stop_service(handle)
    await sandbox.aclose()


async def test_a_create_at_capacity_asks_again_with_the_same_id(
    tmp_path: Path, workdir: Path
) -> None:
    runner = Runner()
    sandbox = client(runner, tmp_path)
    runner.full = 3
    waits: list[int] = []
    original = sandbox._request

    async def watching(*args: Any, **kwargs: Any) -> dict[str, Any]:
        waits.append(sandbox.health.capacity_waiting)
        return await original(*args, **kwargs)

    sandbox._request = watching  # type: ignore[method-assign]
    assert (await sandbox.exec(workdir, ["true"])).status == "exited"
    ids = created(runner)
    assert len(ids) == 4
    assert len(set(ids)) == 1  # the same id keeps its place in the runner's line
    assert max(waits) == 1  # counted as waiting for capacity meanwhile
    assert sandbox.health.capacity_waiting == 0
    assert sandbox.health.capacity_since is None

    # Past the wait bound: unavailable (infrastructure), never a verdict.
    sandbox._request = original  # type: ignore[method-assign]
    sandbox.capacity_wait_s = 0
    runner.full = 5
    with pytest.raises(RunnerCapacityError, match="capacity_exhausted"):
        await sandbox.exec(workdir, ["true"], image="node22")
    assert isinstance(RunnerCapacityError("x"), SandboxUnavailableError)
    await sandbox.aclose()


async def test_a_late_poll_is_asked_again_and_failures_are_counted(
    tmp_path: Path, workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from aifp.sandbox import runner as runner_module

    monkeypatch.setattr(runner_module, "POLL_PAUSE_S", 0.0)
    runner = Runner()
    sandbox = client(runner, tmp_path)
    runner.poll_failures = 3
    assert (await sandbox.exec(workdir, ["pytest"])).status == "exited"
    assert sandbox.health.failures == 0  # the last answer was a good one
    assert sandbox.health.last_ok is not None

    runner.poll_failures = runner_module.POLL_RETRIES + 1
    with pytest.raises(SandboxUnavailableError, match="502"):
        await sandbox.exec(workdir, ["pytest"])
    assert sandbox.health.failures == runner_module.POLL_RETRIES + 1
    assert sandbox.health.failing_since is not None
    await sandbox.aclose()


# --- the gates start a step over in a new sandbox ------------------------------------------------


class LosingSandboxes:
    """Records opens and closes; ``client.losses`` grows when the test says a sandbox was lost."""

    def __init__(self) -> None:
        self.lost = 0
        self.client = SimpleNamespace(egress=True, losses=lambda _workdir: self.lost)
        self.opened: list[SandboxRef] = []
        self.closed: list[SandboxRef] = []

    async def open(self, *, workdir: Path, **_: Any) -> SandboxRef:
        ref = SandboxRef(uuid4(), uuid4(), uuid4(), None, None, workdir)
        self.opened.append(ref)
        return ref

    async def close(self, ref: SandboxRef) -> None:
        self.closed.append(ref)


async def gate_run(
    workdir: Path,
    monkeypatch: pytest.MonkeyPatch,
    sandboxes: LosingSandboxes,
    script: dict[str, list[Any]],
) -> tuple[list[GateOutcome], list[tuple[str, UUID]]]:
    """Run ``install`` and ``unit_tests`` with each step's results taken from ``script`` (an
    exception is raised, ``lose`` bumps the client's losses and fails the step)."""
    ran: list[tuple[str, UUID]] = []

    async def one(self: GateRunner, gate: str, adapter: Any, front: Any, ref: SandboxRef,
                  *_: Any, **__: Any) -> GateOutcome:  # fmt: skip
        ran.append((gate, ref.id))
        step = script[gate].pop(0)
        if isinstance(step, Exception):
            raise step
        if step == "lose":
            sandboxes.lost += 1
            return GateOutcome(gate, "fail", reason="ModuleNotFoundError: fastapi")
        return GateOutcome(gate, step)

    async def persist(self: GateRunner, *_: Any) -> None:
        return None

    monkeypatch.setattr(GateRunner, "_one", one)
    monkeypatch.setattr(GateRunner, "_persist", persist)
    runner = GateRunner(None, sandboxes)  # type: ignore[arg-type]
    outcomes = await runner.run(
        organization_id=uuid4(),
        project_id=uuid4(),
        run_id=uuid4(),
        task_id=None,
        gates=["install", "unit_tests"],
        workdir=workdir,
        commit_sha="0" * 40,
        scope="checkpoint",
    )
    return outcomes, ran


@pytest.fixture
def python_project(tmp_path: Path) -> Path:
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "main.py").write_text("", encoding="utf-8")
    (tmp_path / "requirements.txt").write_text("fastapi\n", encoding="utf-8")
    return tmp_path


async def test_a_step_whose_sandbox_was_lost_runs_again_in_a_new_one(
    python_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sandboxes = LosingSandboxes()
    lost = SandboxLostError("sandbox-runner refused GET .../exec/x: 404 no such sandbox")
    outcomes, ran = await gate_run(
        python_project,
        monkeypatch,
        sandboxes,
        {"install": ["pass", "pass"], "unit_tests": [lost, "pass"]},
    )
    assert [(o.gate_type, o.status) for o in outcomes] == [
        ("install", "pass"),
        ("unit_tests", "pass"),
    ]
    first, fresh = sandboxes.opened
    # The tests ran in the first sandbox, were lost there, and ran again after the install was
    # repeated in a new sandbox; the lost one was closed, the new one too at the end.
    assert ran == [
        ("install", first.id),
        ("unit_tests", first.id),
        ("install", fresh.id),
        ("unit_tests", fresh.id),
    ]
    assert sandboxes.closed == [first, fresh]


async def test_a_step_that_ran_in_a_sandbox_made_again_under_it_runs_again(
    python_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The runner restarted between two steps: the client made the sandbox again on the first
    request (counted as a loss), so the tests ran without the dependencies and failed. That
    failure is not the code's: the step starts over with the install repeated."""
    sandboxes = LosingSandboxes()
    outcomes, ran = await gate_run(
        python_project,
        monkeypatch,
        sandboxes,
        {"install": ["pass", "pass"], "unit_tests": ["lose", "fail"]},
    )
    # The second run is a real verdict: a failure in a sandbox nobody lost.
    assert [o.status for o in outcomes] == ["pass", "fail"]
    assert [g for g, _ in ran] == ["install", "unit_tests", "install", "unit_tests"]


async def test_a_sandbox_lost_twice_is_an_infrastructure_error(
    python_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sandboxes = LosingSandboxes()
    outcomes, _ = await gate_run(
        python_project,
        monkeypatch,
        sandboxes,
        {"install": ["pass", "pass"], "unit_tests": ["lose", "lose"]},
    )
    assert outcomes[1].status == "error"
    assert "lost again" in (outcomes[1].reason or "")

    # A repeated install that fails leaves the step an infrastructure error, not a verdict.
    sandboxes = LosingSandboxes()
    unavailable = SandboxUnavailableError("sandbox-runner answered 502")
    outcomes, ran = await gate_run(
        python_project,
        monkeypatch,
        sandboxes,
        {"install": ["pass", unavailable], "unit_tests": ["lose"]},
    )
    assert outcomes[1].status == "error"
    assert "could not be installed again" in (outcomes[1].reason or "")
    assert [g for g, _ in ran] == ["install", "unit_tests", "install"]


# --- the sandbox service keeps shared containers ------------------------------------------------


class Session:
    async def __aenter__(self) -> Session:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    async def execute(self, *_: Any, **__: Any) -> Any:
        return SimpleNamespace(one_or_none=lambda: None, rowcount=1)

    async def scalar(self, *_: Any, **__: Any) -> int:
        return 0


@contextlib.asynccontextmanager
async def no_transaction(session: Any, **_: Any) -> AsyncIterator[Any]:
    yield session


async def test_a_directorys_containers_stay_while_another_record_uses_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two checkpoints of a run validated its worktree at once and shared its containers: the
    first to finish destroyed them under the other."""
    monkeypatch.setattr(sandbox_service, "tenant_transaction", no_transaction)
    released: list[Path] = []

    class Client:
        isolated, egress, host = True, True, "runner"

        async def release(self, workdir: Path) -> None:
            released.append(workdir)

    service = SandboxService(lambda: Session(), Client())  # type: ignore[arg-type]
    org, project = uuid4(), uuid4()
    first = await service.open(organization_id=org, project_id=project, workdir=tmp_path,
                               kind="gate")  # fmt: skip
    second = await service.open(organization_id=org, project_id=project, workdir=tmp_path,
                                kind="gate")  # fmt: skip
    await service.close(first)
    assert released == []  # the second record still uses them
    await service.close(second)
    assert released == [tmp_path]


async def test_a_command_in_a_lost_sandbox_ends_its_evidence_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sandbox_service, "tenant_transaction", no_transaction)
    ended: list[str] = []

    class Client:
        isolated, egress, host = True, True, "runner"

        async def exec(self, *_: Any, **__: Any) -> Any:
            raise SandboxLostError("no such sandbox")

        async def release(self, workdir: Path) -> None:
            return None

    service = SandboxService(lambda: Session(), Client())  # type: ignore[arg-type]

    async def record_end(ref: SandboxRef, exec_id: UUID, result: Any) -> None:
        ended.append(result.status)

    service.record_end = record_end  # type: ignore[method-assign]
    ref = await service.open(organization_id=uuid4(), project_id=uuid4(), workdir=tmp_path,
                             kind="task")  # fmt: skip
    with pytest.raises(SandboxLostError):
        await service.exec(ref, ["pytest"], origin="gate")
    assert ended == ["lost"]


async def test_a_429_is_honoured_with_its_retry_after(
    tmp_path: Path, workdir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ten builds' gates failed at once on "sandbox-runner answered 429" (910 of 1,330 results
    in three hours): a request the runner cannot take yet is asked again after its
    Retry-After, jittered and capped, instead."""

    pauses: list[float] = []

    async def sleep(seconds: float) -> None:
        pauses.append(seconds)

    monkeypatch.setattr(asyncio, "sleep", sleep)
    busy = {"exec": 2}

    def answer(request: httpx.Request) -> httpx.Response:
        path = request.url.raw_path.decode()
        body = json.loads(request.content) if request.content else {}
        if path == "/v1/sandboxes":
            return httpx.Response(201, json={"sandbox_id": body["sandbox_id"]})
        if path.endswith("/exec") and busy["exec"] > 0:
            busy["exec"] -= 1
            detail = "too many commands are running in this sandbox"
            return httpx.Response(
                429,
                json={"code": "capacity_exhausted", "detail": detail, "retry_after_s": 5},
                headers={"Retry-After": "5"},
            )
        if path.endswith("/exec"):
            return httpx.Response(202, json={"exec_id": body["exec_id"], "status": "running"})
        return httpx.Response(200, json={"status": "exited", "exit_code": 0})

    sandbox = RunnerSandbox(
        "http://runner:8100",
        key_id="worker",
        secret=SECRET,
        workspace_root=tmp_path,
        transport=httpx.MockTransport(answer),
    )
    assert (await sandbox.exec(workdir, ["pytest"])).status == "exited"
    assert len(pauses) == 2
    assert all(4.0 <= p <= 6.0 for p in pauses)  # Retry-After 5 s, +/-20%
    # A long Retry-After is capped; a 429 that is not about capacity is not asked again.
    sandbox.capacity_pause_s = 1.0
    busy["exec"] = 1
    pauses.clear()
    await sandbox.exec(workdir, ["pytest"])
    assert pauses
    assert pauses[0] <= 1.2
    await sandbox.aclose()


async def test_no_sandbox_to_be_had_makes_every_gate_an_infrastructure_error(
    python_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An organization's sandbox quota that stays full is infrastructure trouble for the
    gates (retried later), not an exception that ends the attempt's job."""

    class Full(LosingSandboxes):
        async def open(self, *, workdir: Path, **_: Any) -> SandboxRef:
            raise SandboxUnavailableError("the organization already has 12 sandboxes running")

    sandboxes = Full()
    outcomes, ran = await gate_run(python_project, monkeypatch, sandboxes, {})
    assert ran == []
    assert [(o.gate_type, o.status) for o in outcomes] == [
        ("install", "error"),
        ("unit_tests", "error"),
    ]
    assert "already has 12 sandboxes" in (outcomes[1].reason or "")


class EvictingRunner(Runner):
    """Evicts a sandbox at capacity right after its install ended (it looked idle), and keeps
    what each sandbox installed: a command that needs the packages fails without them."""

    def __init__(self) -> None:
        super().__init__()
        self.installed: set[str] = set()
        self.commands: dict[str, tuple[str, list[str]]] = {}  # exec id -> (sandbox, argv)
        self.evict_after_install = True

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.raw_path.decode()
        body: Any = json.loads(request.content) if request.content else {}
        sandbox_id = path.split("/")[3] if path.startswith("/v1/sandboxes/") else ""
        if request.method == "POST" and path.endswith("/exec") and sandbox_id in self.sandboxes:
            self.commands[body["exec_id"]] = (sandbox_id, list(body["argv"]))
        if request.method == "GET" and "/exec/" in path and sandbox_id in self.sandboxes:
            exec_id = path.split("/")[5].split("?")[0]
            owner, argv = self.commands[exec_id]
            self.calls.append((request.method, path, body))
            if "pip" in argv:
                self.installed.add(owner)
                if self.evict_after_install:
                    self.evict_after_install = False
                    self.sandboxes.discard(owner)  # the runner made room: it looked idle
                return httpx.Response(200, json={"status": "exited", "exit_code": 0})
            if owner not in self.installed:
                error = "ModuleNotFoundError: No module named 'fastapi'"
                return httpx.Response(200, json={"status": "exited", "exit_code": 1,
                                                 "stderr": error})  # fmt: skip
            return httpx.Response(200, json={"status": "exited", "exit_code": 0, "stdout": ""})
        return super().__call__(request)


class RunnerService:
    """The sandbox service's part the gates use, over a real runner client (no records)."""

    def __init__(self, client: RunnerSandbox) -> None:
        self.client = client
        self.opened = 0

    async def open(self, *, workdir: Path, **_: Any) -> SandboxRef:
        self.opened += 1
        return SandboxRef(uuid4(), uuid4(), uuid4(), None, None, workdir)

    async def close(self, ref: SandboxRef) -> None:
        await self.client.release(ref.workdir)

    async def exec(self, ref: SandboxRef, argv: list[str], **kw: Any) -> tuple[UUID, Any]:
        keep = {k: kw[k] for k in ("cwd", "env", "timeout_s", "egress", "image") if k in kw}
        return uuid4(), await self.client.exec(ref.workdir, argv, **keep)


async def test_a_sandbox_evicted_between_install_and_compile_is_not_a_compile_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P8: "vite: not found" and "No module named 'bcrypt'" right after a passing install: the
    runner evicted the sandbox between two commands at capacity, and the client made it again,
    empty. The gates notice the sandbox was made again and run the install before the step."""

    async def persist(self: GateRunner, *_: Any) -> None:
        return None

    monkeypatch.setattr(GateRunner, "_persist", persist)
    workdir = tmp_path / ORG / PROJECT / "worktrees" / "_run-1"
    (workdir / "app").mkdir(parents=True)
    (workdir / "app" / "main.py").write_text("import fastapi\n", encoding="utf-8")
    (workdir / "requirements.txt").write_text("fastapi\n", encoding="utf-8")
    fake = EvictingRunner()
    client = RunnerSandbox(
        "http://runner:8100",
        key_id="worker",
        secret=SECRET,
        workspace_root=tmp_path,
        egress=True,
        transport=httpx.MockTransport(fake),
    )
    service = RunnerService(client)
    gates = GateRunner(None, service)  # type: ignore[arg-type]
    outcomes = await gates.run(
        organization_id=uuid4(),
        project_id=uuid4(),
        run_id=uuid4(),
        task_id=None,
        gates=["install", "compile"],
        workdir=workdir,
        commit_sha="0" * 40,
        scope="checkpoint",
    )
    assert [(o.gate_type, o.status) for o in outcomes] == [("install", "pass"), ("compile", "pass")]
    assert client.losses(workdir) == 1  # the eviction was noticed
    assert service.opened == 2  # the compile ran again in a new sandbox, after an install
    installs = [c for c in fake.calls if c[0] == "POST" and "pip" in json.dumps(c[2])]
    assert len(installs) == 2
    await client.aclose()


async def test_the_keep_alive_asks_about_open_sandboxes_and_finds_lost_ones(
    tmp_path: Path, workdir: Path
) -> None:
    runner = Runner()
    sandbox = client(runner, tmp_path)
    await sandbox.exec(workdir, ["true"])
    await sandbox.exec(workdir, ["npm", "test"], image="node22")
    runner.calls.clear()
    await sandbox.touch()
    asked = sorted(c[1] for c in runner.calls)
    assert len(asked) == 2
    assert all(c[0] == "GET" and c[1].count("/") == 3 for c in runner.calls)
    # One the runner no longer has is forgotten before any command needs it.
    runner.sandboxes.clear()
    await sandbox.touch()
    assert sandbox.losses(workdir) == 2
    assert sandbox.known(workdir) == []
    assert sandbox._keepalive is not None  # started with the first sandbox
    await sandbox.aclose()
    assert sandbox._keepalive.cancelled() or sandbox._keepalive.done()
