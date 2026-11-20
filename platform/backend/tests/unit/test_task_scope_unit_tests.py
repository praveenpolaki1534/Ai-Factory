"""At task scope ``unit_tests`` runs the suites of the stacks the task touched only: a backend
task was failed by a frontend test nobody had touched. Checkpoints run every suite."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest

from aifp.adapters import Stack
from aifp.adapters.base import TechnologyAdapter
from aifp.adapters.react_vite import ReactViteAdapter
from aifp.gates.runner import GateOutcome, GateRunner, touched_stacks
from aifp.sandbox.service import SandboxRef

FRONT = Stack(ReactViteAdapter(), "frontend")


def test_the_stacks_a_task_touched_come_from_its_paths() -> None:
    backend = frozenset({"backend"})
    assert touched_stacks(["app/modules/x/**", "tests/x/test_a.py"], FRONT) == backend
    assert touched_stacks(["frontend/src/features/x/**"], FRONT) == {"frontend"}
    assert touched_stacks(["./frontend/src/a.ts", "frontend"], FRONT) == {"frontend"}
    assert touched_stacks(["app/main.py", "frontend/package.json"], FRONT) == {
        "backend",
        "frontend",
    }
    assert touched_stacks(["frontend-old/a.ts"], FRONT) == backend  # not the frontend's folder
    # What cannot be told: every stack.
    assert touched_stacks([], FRONT) is None
    assert touched_stacks(["", "  "], FRONT) is None
    assert touched_stacks(["app/x.py", "**/*.ts"], FRONT) is None
    assert touched_stacks(["app/x.py"], None) is None
    assert touched_stacks(["src/App.tsx"], Stack(ReactViteAdapter(), ".")) is None


class FakeSandboxes:
    def __init__(self) -> None:
        self.client = SimpleNamespace(egress=False)  # no install is added

    async def open(self, *, workdir: Path, **_: Any) -> SandboxRef:
        return SandboxRef(uuid4(), uuid4(), uuid4(), None, None, workdir)

    async def close(self, ref: SandboxRef) -> None:
        return None


@pytest.fixture
def full_stack(tmp_path: Path) -> Path:
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "main.py").write_text("", encoding="utf-8")
    src = tmp_path / "frontend" / "src"
    src.mkdir(parents=True)
    manifest = {"dependencies": {"react": "^18"}, "devDependencies": {"vite": "^5"}}
    (tmp_path / "frontend" / "package.json").write_text(json.dumps(manifest), encoding="utf-8")
    (src / "UsersPage.test.tsx").write_text("", encoding="utf-8")
    return tmp_path


async def suites(
    workdir: Path, monkeypatch: pytest.MonkeyPatch, scope: str, touched: list[str]
) -> tuple[list[str], GateOutcome]:
    """The suites ``unit_tests`` ran (``backend`` / ``frontend``) and its outcome."""
    ran: list[str] = []

    async def tests(
        self: GateRunner,
        ref: SandboxRef,
        adapter: TechnologyAdapter,
        scope: str,
        gate: str,
        env: dict[str, str],
        stack: Stack | None = None,
    ) -> GateOutcome:
        ran.append("frontend" if stack is not None else "backend")
        return GateOutcome(gate, "pass")

    async def database_env(self: GateRunner, *_: Any) -> dict[str, str]:
        return {}

    async def persist(self: GateRunner, *_: Any) -> None:
        return None

    monkeypatch.setattr(GateRunner, "_tests", tests)
    monkeypatch.setattr(GateRunner, "_database_env", database_env)
    monkeypatch.setattr(GateRunner, "_persist", persist)
    runner = GateRunner(None, FakeSandboxes())  # type: ignore[arg-type]
    ids: dict[str, UUID] = {"organization_id": uuid4(), "project_id": uuid4(), "run_id": uuid4()}
    [outcome] = await runner.run(
        **ids,
        task_id=uuid4(),
        gates=["unit_tests"],
        workdir=workdir,
        commit_sha="0" * 40,
        scope=scope,  # type: ignore[arg-type]
        touched=touched,
    )
    return ran, outcome


async def test_a_backend_task_runs_the_backends_unit_tests_only(
    full_stack: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = ["app/modules/register/**", "app/modules/register/importer.py"]
    ran, outcome = await suites(full_stack, monkeypatch, "task", paths)
    assert ran == ["backend"]
    assert outcome.status == "pass"
    assert outcome.metrics == {"stacks": ["backend"], "untouched_stacks": ["frontend"]}

    ran, outcome = await suites(full_stack, monkeypatch, "task", ["frontend/src/features/x/**"])
    assert ran == ["frontend"]
    assert outcome.metrics == {"stacks": ["frontend"], "untouched_stacks": ["backend"]}

    both = ["app/main.py", "frontend/src/App.tsx"]
    assert (await suites(full_stack, monkeypatch, "task", both))[0] == ["backend", "frontend"]
    # Paths that say nothing clear, and none at all: every suite.
    assert (await suites(full_stack, monkeypatch, "task", ["**/*.py"]))[0] == [
        "backend",
        "frontend",
    ]
    ran, outcome = await suites(full_stack, monkeypatch, "task", [])
    assert ran == ["backend", "frontend"]
    assert "stacks" not in outcome.metrics


async def test_checkpoints_run_every_suite_whatever_was_touched(
    full_stack: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for scope in ("checkpoint", "final"):
        ran, _ = await suites(full_stack, monkeypatch, scope, ["app/x.py"])
        assert ran == ["backend", "frontend"]


async def test_a_frontend_task_without_frontend_tests_still_runs_the_backends(
    full_stack: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (full_stack / "frontend" / "src" / "UsersPage.test.tsx").unlink()
    ran, outcome = await suites(full_stack, monkeypatch, "task", ["frontend/src/App.tsx"])
    assert ran == ["backend"]
    assert outcome.metrics == {"stacks": ["backend"], "untouched_stacks": []}
