"""The planner's inputs for a ``feature`` run (13 §2.17): the brief describes the existing code,
and the final checkpoint always runs the regression suites."""

from __future__ import annotations

from typing import Any

from aifp.agents.planner import MAX_LISTED_FILES, brief, with_final_gates
from aifp.orchestrator.models import ExecutionRun
from aifp.orchestrator.plan import validate

PROJECT = {"name": "Shop", "mode": "build"}


def test_the_feature_brief_lists_the_codebase_and_the_constraints() -> None:
    params = {
        "prompt": "Add order cancellation.",
        "constraints": ["Do not change the /orders response shape", " "],
    }
    files = [
        {"path": "app/orders.py", "line_count": 120, "is_test": False},
        {"path": "tests/test_orders.py", "line_count": 40, "is_test": True},
    ]
    text = brief(PROJECT, params, [], kind="feature", codebase=files)
    assert "Add order cancellation." in text
    assert "- Do not change the /orders response shape" in text
    assert "- app/orders.py (120)" in text
    assert "- tests/test_orders.py (40) [test]" in text
    assert "impact_analysis" in text
    assert "do not scaffold a new project" in text

    build = brief(PROJECT, params, [])
    assert "Existing files" not in build
    assert "impact_analysis` task (role architect)" not in build

    empty = brief(PROJECT, params, [], kind="feature", codebase=[])
    assert "the code index has no files yet" in empty
    many = [{"path": f"app/m{i}.py", "line_count": 1, "is_test": False} for i in range(400)]
    cut = brief(PROJECT, params, [], kind="feature", codebase=many)
    assert cut.count("- app/m") == MAX_LISTED_FILES
    assert "and more files" in cut


def plan(final_gates: list[str] | None = None) -> Any:
    task = {
        "key": "docs", "role": "documentation", "task_type": "generate_docs", "title": "Docs",
        "spec": "Docs.", "requirements": [], "owned_paths": ["docs/**"], "depends_on": [],
        "gates": [], "priority": 50,
    }  # fmt: skip
    checkpoints = (
        [{"name": "final", "after": ["docs"], "gates": final_gates}] if final_gates else []
    )
    return validate({"schema_version": 1, "tasks": [task], "checkpoints": checkpoints})


def test_a_feature_run_always_validates_with_its_regression_suites() -> None:
    feature = ExecutionRun(kind="feature", params={"regression": {"suites": ["unit", "api"]}})
    [final] = with_final_gates(plan(), feature).checkpoints
    assert final.gates == ("compile", "unit_tests", "backend_start", "api_tests")
    # The planner's own gates stay, and the suites are added to them.
    [chosen] = with_final_gates(plan(["compile"]), feature).checkpoints
    assert chosen.gates == ("compile", "unit_tests", "api_tests")
    # No suites given: the unit suite.
    [default] = with_final_gates(
        plan(["compile"]), ExecutionRun(kind="feature", params={})
    ).checkpoints
    assert default.gates == ("compile", "unit_tests")

    build = ExecutionRun(kind="build", params={})
    assert with_final_gates(plan(), build).checkpoints[0].gates == (
        "compile", "unit_tests", "backend_start",
    )  # fmt: skip
    assert with_final_gates(plan(["compile"]), build).checkpoints[0].gates == ("compile",)
    assert with_final_gates(plan(["compile"])).checkpoints[0].gates == ("compile",)
