"""What a checkpoint keeps of its story tests beside the verdict (G-02): the screenshot every
failing test stopped on, at every checkpoint and not only for ``e2e.run`` and the recorded
demo, and the results as a ``test_runs`` row of suite ``e2e`` with one ``test_results`` row per
test naming its story, which is what ``requirements_coverage`` reads."""

from __future__ import annotations

import contextlib
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest

from aifp.adapters import Stack
from aifp.adapters.fastapi import FastAPIAdapter
from aifp.adapters.react_vite import ReactViteAdapter
from aifp.core.objectstore import LocalObjectStore
from aifp.gates import e2e, runner
from aifp.gates.runner import E2eWatch, GateOutcome, GateRunner, _Bound
from aifp.sandbox.client import ExecResult, ServiceHandle
from aifp.sandbox.service import SandboxRef

COMMIT = "c" * 40
PASSED: dict[str, Any] = {
    "file": "e2e/test_req_0001.py",
    "test": "test_sign_in",
    "story": "REQ-0001",
    "title": "REQ-0001 Sign in",
    "status": "pass",
    "error": None,
    "steps": [
        {"text": "AC-0001.1 The form is shown", "ok": True, "shot": "001-01.png"},
        {"text": "AC-0001.2 Signed in", "ok": True, "shot": "001-02.png"},
    ],
    "duration_ms": 2000,
}
FAILED: dict[str, Any] = {
    "file": "e2e/test_req_0003.py",
    "test": "test_place_an_order",
    "story": "REQ-0003",
    "title": "REQ-0003 Place an order",
    "status": "fail",
    "error": "AssertionError: Locator expected to be visible",
    "trace": "Traceback ...",
    "steps": [
        {"text": "AC-0003.1 In the cart", "ok": True, "shot": "002-01.png"},
        {"text": "The order is placed", "ok": False, "shot": "002-02.png"},
    ],
    "duration_ms": 9000,
}
UNCLEAN: dict[str, Any] = {
    "file": "e2e/test_req_0004.py",
    "test": "test_list_orders",
    "story": "REQ-0004",
    "status": "pass",
    "error": None,
    "steps": [{"text": "AC-0004.1 Listed", "ok": True, "shot": "003-01.png"}],
    "server_errors": ["500 GET /api/orders"],
    "duration_ms": 1500,
}
BROKEN_FILE: dict[str, Any] = {
    "file": "e2e/test_req_0005.py",
    "test": None,
    "story": "",
    "title": "test_req_0005",
    "status": "error",
    "error": "the file does not load: SyntaxError: invalid syntax",
    "steps": [],
    "duration_ms": 0,
}
NO_STEPS: dict[str, Any] = {
    "file": "e2e/test_misc.py",
    "test": "test_home",
    "story": "the home page",  # not a requirement key
    "status": "fail",
    "error": "TimeoutError",
    "steps": [],
    "shot": "005-00.png",
    "duration_ms": 30,
}


# --- the results as a test report -------------------------------------------------------------


def test_each_story_test_is_a_case_that_names_its_requirements() -> None:
    results = e2e.strict([PASSED, FAILED, UNCLEAN, BROKEN_FILE, NO_STEPS])
    report, keys = e2e.test_report(results)
    assert (report.total, report.passed, report.failed, report.errored, report.skipped) == (
        5, 1, 3, 1, 0,
    )  # fmt: skip
    assert report.duration_ms == 12530
    by_id = {case.test_id: case for case in report.cases}
    passed = by_id["e2e/test_req_0001.py::test_sign_in"]
    assert (passed.status, passed.name, passed.file_path, passed.failure_message) == (
        "passed",
        "test_sign_in",
        "e2e/test_req_0001.py",
        None,
    )
    failed = by_id["e2e/test_req_0003.py::test_place_an_order"]
    assert (failed.status, failed.duration_ms) == ("failed", 9000)
    assert failed.failure_message == "AssertionError: Locator expected to be visible"
    # Every step passed on a screen the application broke under: failed, with what broke.
    unclean = by_id["e2e/test_req_0004.py::test_list_orders"]
    assert unclean.status == "failed"
    assert "500 GET /api/orders" in str(unclean.failure_message)
    # A file that does not load is an error under its own name.
    assert by_id["e2e/test_req_0005.py"].status == "error"
    # The story, then each acceptance criterion a step names at its start; nothing else.
    assert keys == {
        "e2e/test_req_0001.py::test_sign_in": ["REQ-0001", "AC-0001.1", "AC-0001.2"],
        "e2e/test_req_0003.py::test_place_an_order": ["REQ-0003", "AC-0003.1"],
        "e2e/test_req_0004.py::test_list_orders": ["REQ-0004", "AC-0004.1"],
    }
    assert e2e.test_report([])[0].total == 0


def test_a_blocker_names_the_screenshot_its_test_stopped_on() -> None:
    results = [PASSED, FAILED, NO_STEPS, BROKEN_FILE]
    _, blockers, _ = e2e.judge(results)
    assert (e2e.last_shot(FAILED), e2e.last_shot(NO_STEPS)) == ("002-02.png", "005-00.png")
    assert e2e.last_shot(BROKEN_FILE) is None
    kept = {"002-02.png": "objects/o/p/e2e-runs/1/002-02.png", "005-00.png": "objects/k2"}
    shown = e2e.attach_shots(results, blockers, kept)
    assert [b.get("screenshot") for b in blockers] == [
        "objects/o/p/e2e-runs/1/002-02.png",
        "objects/k2",
        None,
    ]
    assert shown == {
        "e2e/test_req_0003.py::test_place_an_order": "objects/o/p/e2e-runs/1/002-02.png",
        "e2e/test_misc.py::test_home": "objects/k2",
    }
    # Nothing kept (no object store): the blockers stay as they were.
    _, plain, _ = e2e.judge(results)
    assert e2e.attach_shots(results, plain, {}) == {}
    assert all("screenshot" not in b for b in plain)


# --- the gate at a checkpoint -----------------------------------------------------------------


class Client:
    """The sandbox client's services; ``e2e`` writes what the harness would."""

    def __init__(self, results: list[dict[str, Any]]) -> None:
        self.egress = False
        self.results = results

    async def start_service(
        self, workdir: Path, name: str, argv: list[str], *, port: int, **kw: Any
    ) -> ServiceHandle:
        return ServiceHandle(name, port)

    async def service_exit(self, handle: ServiceHandle) -> int | None:
        return None

    async def probe(self, handle: ServiceHandle, path: str) -> int | None:
        return 200

    async def stop_service(self, handle: ServiceHandle) -> str:
        return "INFO started\n"

    async def e2e(self, workdir: Path, image: str | None, **kw: Any) -> dict[str, Any]:
        folder = workdir / kw["out_dir"]
        (folder / "results.json").write_text(json.dumps(self.results), encoding="utf-8")
        for result in self.results:
            for name in [s.get("shot") for s in result["steps"]] + [result.get("shot")]:
                if name:
                    (folder / name).write_bytes(f"png of {name}".encode())
        return {"exit_code": 0, "timed_out": False}


class Sandboxes:
    def __init__(self, client: Client) -> None:
        self.client = client

    async def record_start(self, ref: SandboxRef, argv: list[str], **_: Any) -> UUID:
        return uuid4()

    async def record_end(self, ref: SandboxRef, exec_id: UUID, result: ExecResult) -> None:
        return None


def left_behind(project: Path) -> list[Path]:
    """The run folders still in the worktree."""
    return list(project.glob(".aifp-e2e-*"))


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "work"
    (root / "app").mkdir(parents=True)
    (root / "app" / "main.py").write_text("", encoding="utf-8")
    (root / "e2e").mkdir()
    (root / "e2e" / "test_req_0001.py").write_text("", encoding="utf-8")
    (root / "frontend").mkdir()
    manifest = {"dependencies": {"react": "^18"}, "devDependencies": {"vite": "^5"}}
    (root / "frontend" / "package.json").write_text(json.dumps(manifest), encoding="utf-8")

    async def command(self: GateRunner, gate: str, *_: Any, **__: Any) -> GateOutcome:
        return GateOutcome(gate, "pass", exec_ids=[uuid4()])

    async def migrated(
        self: GateRunner, *_: Any, **__: Any
    ) -> tuple[dict[str, str], list[UUID], None]:
        return {"DATABASE_URL": "postgresql+psycopg://app:pw@db:5432/d_1"}, [], None

    async def healthy(self: GateRunner, *_: Any) -> tuple[int, str]:
        return 200, ""

    async def drop_sqlite(*_: Any) -> None:
        return None

    monkeypatch.setattr(GateRunner, "_command", command)
    monkeypatch.setattr(GateRunner, "_migrated", migrated)
    monkeypatch.setattr(GateRunner, "_healthy", healthy)
    monkeypatch.setattr(GateRunner, "_drop_sqlite", staticmethod(drop_sqlite))
    return root


async def gate(
    project: Path,
    results: list[dict[str, Any]],
    store: LocalObjectStore | None,
    *,
    scope: str = "checkpoint",
    watch: E2eWatch | None = None,
) -> GateOutcome:
    gates = GateRunner(None, Sandboxes(Client(results)), store=store)  # type: ignore[arg-type]
    ref = SandboxRef(uuid4(), uuid4(), uuid4(), None, None, project)
    bound = _Bound(ref.organization_id, ref.project_id, uuid4(), None, COMMIT)
    front = Stack(ReactViteAdapter(), "frontend")
    return await gates._e2e_tests(bound, FastAPIAdapter(), front, ref, scope, [], watch=watch)


async def test_every_checkpoint_keeps_the_screenshot_of_each_failing_test(
    project: Path, tmp_path: Path
) -> None:
    store = LocalObjectStore(tmp_path / "store")
    outcome = await gate(project, [PASSED, FAILED, UNCLEAN], store)
    assert outcome.status == "fail"
    failed, unclean = outcome.blockers
    assert "/e2e-runs/" in failed["screenshot"]
    assert failed["screenshot"].endswith("/002-02.png")
    assert await store.read_head(failed["screenshot"], 100) == b"png of 002-02.png"
    assert unclean["screenshot"].endswith("/003-01.png")  # passed its steps on a broken screen
    assert outcome.metrics["screenshots"] == {
        "e2e/test_req_0003.py::test_place_an_order": failed["screenshot"],
        "e2e/test_req_0004.py::test_list_orders": unclean["screenshot"],
    }
    # The gate result that is stored carries them (quality_gate_results.result).
    stored = outcome.result_v2()
    assert stored["blockers"][0]["screenshot"] == failed["screenshot"]
    # A passing test's screenshots are not kept: only where something stopped.
    kept = [p.name for p in (tmp_path / "store").rglob("*.png")]
    assert sorted(kept) == ["002-02.png", "003-01.png"]
    assert not left_behind(project)  # the run's folder is gone, the evidence is not


async def test_a_passing_checkpoint_keeps_no_screenshot_and_reports_its_stories(
    project: Path, tmp_path: Path
) -> None:
    store = LocalObjectStore(tmp_path / "store")
    outcome = await gate(project, [PASSED], store)
    assert (outcome.status, outcome.blockers) == ("pass", [])
    assert "screenshots" not in outcome.metrics
    assert not list((tmp_path / "store").rglob("*.png"))
    assert outcome.report is not None
    assert (outcome.report.total, outcome.report.passed) == (1, 1)
    assert outcome.requirement_keys == {
        "e2e/test_req_0001.py::test_sign_in": ["REQ-0001", "AC-0001.1", "AC-0001.2"]
    }
    # Without an object store the gate still judges and reports; it only keeps no picture.
    plain = await gate(project, [FAILED], None)
    assert plain.status == "fail"
    assert "screenshot" not in plain.blockers[0]
    assert plain.report is not None


async def test_an_agents_own_run_is_never_the_checkpoints_evidence(
    project: Path, tmp_path: Path
) -> None:
    watch = E2eWatch()
    outcome = await gate(project, [FAILED], LocalObjectStore(tmp_path / "store"), watch=watch)
    assert outcome.report is None  # e2e.run: no test run is stored for it
    assert outcome.requirement_keys == {}
    assert list(watch.shots) == ["002-02.png"]  # the agent still gets its screenshot


# --- stored as a test run ---------------------------------------------------------------------


class Session:
    def __init__(self) -> None:
        self.statements: list[tuple[str, dict[str, Any]]] = []

    async def execute(self, statement: Any, params: dict[str, Any] | None = None) -> None:
        self.statements.append((str(statement), params or {}))


async def persist(monkeypatch: pytest.MonkeyPatch, outcome: GateOutcome) -> Session:
    session = Session()

    @contextlib.asynccontextmanager
    async def sessions() -> AsyncIterator[Session]:
        yield session

    @contextlib.asynccontextmanager
    async def no_tenant(*_: Any, **__: Any) -> AsyncIterator[None]:
        yield None

    monkeypatch.setattr(runner, "tenant_transaction", no_tenant)
    gates = GateRunner(sessions, None)  # type: ignore[arg-type]
    await gates._persist(
        "sprint-1", uuid4(), uuid4(), uuid4(), None, "checkpoint", 1, COMMIT, outcome
    )
    return session


async def test_the_story_results_are_stored_as_the_checkpoints_e2e_test_run(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    outcome = await gate(project, [PASSED, FAILED], LocalObjectStore(tmp_path / "store"))
    # A checkpoint may soften the gate to a warning: the stored tests keep their own verdict.
    outcome.status = "warn"
    session = await persist(monkeypatch, outcome)
    runs = [p for sql, p in session.statements if "INSERT INTO test_runs" in sql]
    cases = [p for sql, p in session.statements if "INSERT INTO test_results" in sql]
    gates = [p for sql, p in session.statements if "INSERT INTO quality_gate_results" in sql]
    [run] = runs
    assert (run["suite"], run["framework"], run["sha"], run["baseline"]) == (
        "e2e",
        "playwright",
        COMMIT,
        False,
    )
    assert (run["status"], run["total"], run["passed"], run["failed"]) == ("failed", 2, 1, 1)
    assert [(c["tid"], c["status"], c["keys"]) for c in cases] == [
        ("e2e/test_req_0001.py::test_sign_in", "passed", ["REQ-0001", "AC-0001.1", "AC-0001.2"]),
        ("e2e/test_req_0003.py::test_place_an_order", "failed", ["REQ-0003", "AC-0003.1"]),
    ]
    assert all(c["run"] == run["id"] for c in cases)
    # The gate result links the run, and is stored with the status the checkpoint gave it.
    [stored] = gates
    assert (stored["gate"], stored["status"], stored["test_run"]) == (
        "e2e_tests",
        "warn",
        run["id"],
    )


async def test_a_gate_that_ran_no_test_stores_no_test_run(monkeypatch: pytest.MonkeyPatch) -> None:
    skipped = GateOutcome("e2e_tests", "warn", reason="the project has no end-to-end tests")
    session = await persist(monkeypatch, skipped)
    assert not [sql for sql, _ in session.statements if "INSERT INTO test_runs" in sql]
    [stored] = [p for sql, p in session.statements if "quality_gate_results" in sql]
    assert stored["test_run"] is None
