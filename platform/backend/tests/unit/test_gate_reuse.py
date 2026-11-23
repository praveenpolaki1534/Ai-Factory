"""A gate that passed on a commit at a checkpoint of the run stands for the same gate at a later
checkpoint on that commit (P8, :func:`aifp.gates.runner.reusable`): sprint checkpoints due
together, and a checkpoint job that came back after infrastructure trouble, ran their passed
gates again (one build ran 37 checkpoint unit test runs)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

from aifp.gates.runner import GateOutcome, GateRunner, reusable, reuse_match
from aifp.sandbox.service import SandboxRef


class Rows:
    def __init__(self, rows: list[Any]) -> None:
        self.rows = rows
        self.params: dict[str, Any] = {}

    async def execute(self, _statement: Any, params: dict[str, Any]) -> list[Any]:
        self.params = params
        return self.rows


async def test_passed_gates_on_the_commit_are_reused_with_their_evidence() -> None:
    exec_id, test_run, row_id = uuid4(), uuid4(), uuid4()
    result = {
        "evidence": {"command": ["pytest", "-q"], "duration_ms": 91000},
        "metrics": {"tests": 42},
        "blockers": [],
    }
    session = Rows(
        [
            SimpleNamespace(
                id=row_id,
                gate_type="unit_tests",
                status="pass",
                result=result,
                evidence_exec_ids=[exec_id],
                evidence_exit_code=0,
                test_run_id=test_run,
                commit_sha="a" * 40,
                tree_sha=None,
            )
        ]
    )
    found = await reusable(session, uuid4(), "a" * 40, ["unit_tests", "e2e_tests", "compile"])  # type: ignore[arg-type]
    # Only gates whose commands do not depend on the checkpoint are asked for.
    assert session.params["gates"] == ["compile", "unit_tests"]
    outcome = found["unit_tests"]
    assert (outcome.status, outcome.exec_ids, outcome.exit_code) == ("pass", [exec_id], 0)
    assert outcome.metrics == {"tests": 42, "reused_from": str(row_id)}
    assert outcome.test_run_ids == [test_run]
    assert outcome.command == ["pytest", "-q"]
    assert await reusable(session, uuid4(), "a" * 40, ["e2e_tests"]) == {}  # type: ignore[arg-type]


class Sandboxes:
    def __init__(self) -> None:
        self.client = SimpleNamespace(egress=True)
        self.opened = 0

    async def open(self, *, workdir: Path, **_: Any) -> SandboxRef:
        self.opened += 1
        return SandboxRef(uuid4(), uuid4(), uuid4(), None, None, workdir)

    async def close(self, ref: SandboxRef) -> None:
        return None


async def test_reused_gates_are_stored_and_not_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "main.py").write_text("", encoding="utf-8")
    (tmp_path / "requirements.txt").write_text("fastapi\n", encoding="utf-8")
    ran: list[str] = []
    stored: list[str] = []

    async def one(self: GateRunner, gate: str, *_: Any, **__: Any) -> GateOutcome:
        ran.append(gate)
        return GateOutcome(gate, "pass")

    async def persist(self: GateRunner, *args: Any) -> None:
        stored.append(args[-1].gate_type)

    monkeypatch.setattr(GateRunner, "_one", one)
    monkeypatch.setattr(GateRunner, "_persist", persist)
    sandboxes = Sandboxes()
    runner = GateRunner(None, sandboxes)  # type: ignore[arg-type]
    org, project, run_id = uuid4(), uuid4(), uuid4()
    passed = {g: GateOutcome(g, "pass", exec_ids=[uuid4()]) for g in ("compile", "unit_tests")}
    outcomes = await runner.run(
        organization_id=org,
        project_id=project,
        run_id=run_id,
        task_id=None,
        gates=["compile", "unit_tests", "backend_start"],
        workdir=tmp_path,
        commit_sha="a" * 40,
        scope="checkpoint",
        reuse=passed,
    )
    assert [o.gate_type for o in outcomes] == ["install", "compile", "unit_tests", "backend_start"]
    assert ran == ["install", "backend_start"]  # the install for the start, which still runs
    assert stored == ["install", "compile", "unit_tests", "backend_start"]

    # Every gate reused: no sandbox is opened and nothing is installed.
    ran.clear()
    opened = sandboxes.opened
    outcomes = await runner.run(
        organization_id=org,
        project_id=project,
        run_id=run_id,
        task_id=None,
        gates=["compile", "unit_tests"],
        workdir=tmp_path,
        commit_sha="a" * 40,
        scope="checkpoint",
        reuse=passed,
    )
    assert ran == []
    assert sandboxes.opened == opened
    assert [o.status for o in outcomes] == ["pass", "pass"]


# --- evidence bound to the tree (G-18) ----------------------------------------------------------


def row(gate: str, commit: str, tree: str | None) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid4(),
        gate_type=gate,
        status="pass",
        result={},
        evidence_exec_ids=[uuid4()],
        evidence_exit_code=0,
        test_run_id=None,
        commit_sha=commit,
        tree_sha=tree,
    )


def test_a_result_matches_by_commit_then_by_tree_and_never_by_neither() -> None:
    commit, other, tree = "a" * 40, "b" * 40, "c" * 40
    assert reuse_match(commit, tree, commit, tree) == "commit"
    assert reuse_match(commit, None, commit, None) == "commit"  # stored before trees were kept
    assert reuse_match(other, tree, commit, tree) == "tree"  # a merge commit, same files
    assert reuse_match(other, "d" * 40, commit, tree) is None
    assert reuse_match(other, None, commit, tree) is None  # an old row has no tree to match
    assert reuse_match(other, tree, commit, None) is None  # the caller does not know its tree
    assert reuse_match(other, None, commit, None) is None  # two unknown trees are not equal


async def test_a_pass_on_another_commit_with_the_same_tree_is_reused_and_says_so() -> None:
    merged, validated, tree = "a" * 40, "b" * 40, "c" * 40
    session = Rows([row("unit_tests", validated, tree), row("compile", "d" * 40, "e" * 40)])
    found = await reusable(session, uuid4(), merged, ["unit_tests", "compile"], tree)  # type: ignore[arg-type]
    assert session.params["sha"] == merged
    assert session.params["tree"] == tree
    assert list(found) == ["unit_tests"]  # the row about other code is not evidence
    outcome = found["unit_tests"]
    assert outcome.metrics["reused_by"] == "tree"
    assert outcome.metrics["reused_commit"] == validated
    assert "tree is identical" in (outcome.reason or "")


async def test_without_a_tree_only_the_commit_matches() -> None:
    commit = "a" * 40
    session = Rows([row("unit_tests", commit, "c" * 40), row("compile", "b" * 40, "c" * 40)])
    found = await reusable(session, uuid4(), commit, ["unit_tests", "compile"])  # type: ignore[arg-type]
    assert session.params["tree"] is None
    assert list(found) == ["unit_tests"]
    assert "reused_by" not in found["unit_tests"].metrics


def test_the_runner_keeps_a_commits_tree_and_ignores_what_is_not_a_hash() -> None:
    runner = GateRunner(None, None)  # type: ignore[arg-type]
    runner.bind_tree("a" * 40, "c" * 40)
    runner.bind_tree("b" * 40, "not a hash")
    runner.bind_tree("d" * 40, None)
    assert runner._trees == {"a" * 40: "c" * 40}
