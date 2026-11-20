"""The browser gates start the application's background worker beside the backend (08 §B2
``e2e_tests``): a story built on a job (a bulk import) cannot pass without it. A worker that
does not start leaves the gate running, and its reason says so."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest

from aifp.adapters import Stack
from aifp.adapters.base import worker_cmd
from aifp.adapters.fastapi import FastAPIAdapter
from aifp.adapters.react_vite import ReactViteAdapter
from aifp.gates import e2e, runner
from aifp.gates.runner import GateOutcome, GateRunner, _Bound
from aifp.sandbox.client import ExecResult, ServiceHandle
from aifp.sandbox.service import SandboxRef

DB = {"DATABASE_URL": "postgresql+psycopg://app:pw@db:5432/d_1"}


class Client:
    """The sandbox client's services: what was started and stopped, in order."""

    def __init__(self) -> None:
        self.egress = False
        self.started: list[dict[str, Any]] = []
        self.events: list[str] = []
        self.exits: dict[str, int | None] = {}
        self.refuse: set[str] = set()

    async def start_service(
        self, workdir: Path, name: str, argv: list[str], *, port: int, **kw: Any
    ) -> ServiceHandle:
        if name in self.refuse:
            raise RuntimeError("sandbox-runner refused POST /services: 502 no such file")
        self.started.append({"name": name, "argv": argv, "port": port, **kw})
        self.events.append(f"start {name}")
        return ServiceHandle(name, port)

    async def service_exit(self, handle: ServiceHandle) -> int | None:
        return self.exits.get(handle.name)

    async def probe(self, handle: ServiceHandle, path: str) -> int | None:
        return 200

    async def stop_service(self, handle: ServiceHandle) -> str:
        self.events.append(f"stop {handle.name}")
        return f"{handle.name} log\nModuleNotFoundError: No module named 'redis'\n"

    async def e2e(self, workdir: Path, image: str | None, **kw: Any) -> dict[str, Any]:
        self.events.append("browser")
        return {"exit_code": 0, "timed_out": False}


class Sandboxes:
    def __init__(self) -> None:
        self.client = Client()
        self.ended: dict[UUID, ExecResult] = {}
        self.recorded: dict[UUID, list[str]] = {}

    async def record_start(self, ref: SandboxRef, argv: list[str], **_: Any) -> UUID:
        exec_id = uuid4()
        self.recorded[exec_id] = argv
        return exec_id

    async def record_end(self, ref: SandboxRef, exec_id: UUID, result: ExecResult) -> None:
        self.ended[exec_id] = result


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "main.py").write_text("", encoding="utf-8")
    (tmp_path / "app" / "worker.py").write_text("", encoding="utf-8")
    (tmp_path / "e2e").mkdir()
    (tmp_path / "e2e" / "test_req_0001.py").write_text("", encoding="utf-8")
    manifest = {"dependencies": {"react": "^18"}, "devDependencies": {"vite": "^5"}}
    (tmp_path / "frontend").mkdir()
    (tmp_path / "frontend" / "package.json").write_text(json.dumps(manifest), encoding="utf-8")
    return tmp_path


async def e2e_gate(
    project: Path, monkeypatch: pytest.MonkeyPatch, sandboxes: Sandboxes
) -> GateOutcome:
    async def command(self: GateRunner, gate: str, *_: Any, **__: Any) -> GateOutcome:
        return GateOutcome(gate, "pass", exec_ids=[uuid4()])

    async def migrated(
        self: GateRunner, *_: Any, **__: Any
    ) -> tuple[dict[str, str], list[UUID], None]:
        return dict(DB), [], None

    async def healthy(self: GateRunner, *_: Any) -> tuple[int, str]:
        return 200, ""

    async def drop_sqlite(*_: Any) -> None:
        return None

    monkeypatch.setattr(GateRunner, "_command", command)
    monkeypatch.setattr(GateRunner, "_migrated", migrated)
    monkeypatch.setattr(GateRunner, "_healthy", healthy)
    monkeypatch.setattr(GateRunner, "_drop_sqlite", staticmethod(drop_sqlite))
    monkeypatch.setattr(runner, "WORKER_SETTLE_S", 0)
    monkeypatch.setattr(e2e, "read_results", lambda folder: [{"test": "test_req_0001"}])
    monkeypatch.setattr(e2e, "judge", lambda results: ("pass", [], {"passed": 1}))
    gates = GateRunner(None, sandboxes)  # type: ignore[arg-type]
    ref = SandboxRef(uuid4(), uuid4(), uuid4(), None, None, project)
    bound = _Bound(ref.organization_id, ref.project_id, uuid4(), None, "0" * 40)
    front = Stack(ReactViteAdapter(), "frontend")
    return await gates._e2e_tests(bound, FastAPIAdapter(), front, ref, "checkpoint", [])


def test_the_fastapi_adapter_finds_the_starter_kits_worker(tmp_path: Path) -> None:
    adapter = FastAPIAdapter()
    assert worker_cmd(adapter, tmp_path) is None
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "worker.py").write_text("", encoding="utf-8")
    assert worker_cmd(adapter, tmp_path) == ["python", "-m", "app.worker"]
    # Adapters without one opt out by having no `worker_cmd`.
    assert worker_cmd(ReactViteAdapter(), tmp_path) is None  # type: ignore[arg-type]
    assert worker_cmd(SimpleNamespace(), tmp_path) is None  # type: ignore[arg-type]


async def test_the_worker_runs_beside_the_backend_while_the_browser_tests(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sandboxes = Sandboxes()
    outcome = await e2e_gate(project, monkeypatch, sandboxes)
    client = sandboxes.client
    assert outcome.status == "pass"
    assert outcome.reason is None
    assert outcome.metrics["worker"] == "started"
    # Started after the backend, before the browser; stopped first afterwards.
    assert client.events == ["start backend", "start worker", "browser", "stop worker",
                             "stop backend"]  # fmt: skip
    backend, worker = client.started
    assert worker["argv"] == ["python", "-m", "app.worker"]
    # The backend's environment, database, settings and image.
    for key in ("env", "config_env", "image"):
        assert worker[key] == backend[key], key
    assert worker["env"]["DATABASE_URL"] == DB["DATABASE_URL"]
    assert worker["port"] != backend["port"]
    # Its command is recorded with the gate's, and ended with what it logged.
    [worker_exec] = [e for e, argv in sandboxes.recorded.items() if argv == worker["argv"]]
    assert worker_exec in outcome.exec_ids
    assert sandboxes.ended[worker_exec].status == "killed"
    assert "worker log" in sandboxes.ended[worker_exec].stderr


async def test_a_worker_that_ends_at_once_is_reported_and_the_tests_still_run(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sandboxes = Sandboxes()
    sandboxes.client.exits["worker"] = 1
    outcome = await e2e_gate(project, monkeypatch, sandboxes)
    assert "browser" in sandboxes.client.events
    assert outcome.status == "pass"
    assert outcome.metrics["worker"] == "failed"
    assert outcome.reason is not None
    assert outcome.reason.startswith("the background worker exited with code 1; its log:")
    assert "No module named 'redis'" in outcome.reason
    [ended] = [r for r in sandboxes.ended.values() if r.exit_code == 1]
    assert ended.status == "exited"


async def test_a_worker_that_cannot_start_is_reported_and_the_tests_still_run(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sandboxes = Sandboxes()
    sandboxes.client.refuse.add("worker")
    outcome = await e2e_gate(project, monkeypatch, sandboxes)
    assert sandboxes.client.events == ["start backend", "browser", "stop backend"]
    assert outcome.status == "pass"
    assert outcome.reason is not None
    assert outcome.reason.startswith("the background worker did not start: sandbox-runner")


async def test_a_project_without_a_worker_starts_only_the_backend(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (project / "app" / "worker.py").unlink()
    sandboxes = Sandboxes()
    outcome = await e2e_gate(project, monkeypatch, sandboxes)
    assert sandboxes.client.events == ["start backend", "browser", "stop backend"]
    assert "worker" not in outcome.metrics
