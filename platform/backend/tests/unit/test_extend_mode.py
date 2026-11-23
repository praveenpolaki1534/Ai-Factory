"""Extend an existing application (17 §5): a feature run on an imported application records the
untouched code's baseline, the planner gets the extend rules, and the changed code is held to the
baseline at the end, like a modernize run."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from aifp.agents import modernize
from aifp.agents.planner import EXTEND_RULES, brief, role_scopes, with_final_gates
from aifp.orchestrator.approvals import plan_details
from aifp.orchestrator.models import ExecutionRun
from aifp.orchestrator.plan import validate

EXTEND = {"name": "HRMS", "mode": "extend"}
BUILD = {"name": "Shop", "mode": "build"}
FILES = [
    {"path": "app/employees.py", "line_count": 210, "is_test": False},
    {"path": "tests/test_employees.py", "line_count": 80, "is_test": True},
]
BASELINE: dict[str, Any] = {
    "commit_sha": "feedface" * 5,
    "stack": {"backend": "fastapi", "frontend": "react-vite"},
    "gates": {
        "compile": "pass",
        "db_migration": "pass",
        "backend_start": "pass",
        "runtime": "pass",
        "frontend_start": "pass",
        "build": "fail",
        "regression_tests": "warn",
    },
    "reasons": {"build": "vite build: 2 type errors"},
    "tests": {
        "total": 12,
        "passed": 11,
        "failed": 1,
        "suites": {"unit": {"total": 12, "passed": 11, "failed": 1, "skipped": 0}},
        "known": ["tests.test_employees::test_export_csv"],
        "unavailable": {},
    },
}
WITH_BASELINE = {
    "prompt": "Add performance reviews with manager feedback and ratings.",
    "constraints": ["Do not change GET /api/employees"],
    "regression": {"suites": ["unit"], "baseline": True},
}
WITHOUT_BASELINE = {**WITH_BASELINE, "regression": {"suites": ["unit"]}}


def feature_run(params: dict[str, Any], baseline: dict[str, Any] | None = BASELINE) -> ExecutionRun:
    return ExecutionRun(
        kind="feature",
        params=params,
        summary={"baseline": baseline} if baseline else {},
        plan_version=1,
    )


def graph() -> dict[str, Any]:
    tasks = [
        {"key": "impact", "role": "architect", "task_type": "impact_analysis",
         "title": "Impact of performance reviews", "spec": "Read employees and roles.",
         "owned_paths": ["docs/architecture/impact-reviews.md"], "depends_on": [],
         "gates": [], "priority": 90},
        {"key": "reviews-api", "role": "backend_dev", "task_type": "implement_backend",
         "title": "Review endpoints", "spec": "CRUD for reviews under the employee module.",
         "owned_paths": ["app/reviews.py"], "depends_on": ["impact"],
         "gates": ["compile", "unit_tests"], "priority": 70, "estimate": {"complexity": "s"}},
        {"key": "reviews-tests", "role": "testing", "task_type": "generate_tests",
         "title": "Tests for reviews", "spec": "Create, rate, list.",
         "owned_paths": ["tests/test_reviews.py"], "depends_on": ["reviews-api"],
         "gates": ["unit_tests", "api_tests"], "priority": 60},
    ]  # fmt: skip
    return {
        "schema_version": 1,
        "tasks": tasks,
        "checkpoints": [{"name": "mid", "after": ["reviews-api"], "gates": ["unit_tests"]}],
    }


def test_which_runs_record_a_baseline() -> None:
    assert modernize.needs_baseline("modernize", {})
    assert modernize.needs_baseline("feature", {"regression": {"baseline": True}})
    assert not modernize.needs_baseline("feature", {"regression": {"suites": ["unit"]}})
    assert not modernize.needs_baseline("feature", None)
    assert not modernize.needs_baseline("build", {"regression": {"baseline": True}})
    assert not modernize.needs_baseline(None, None)


def test_an_extend_feature_brief_carries_the_extend_rules_and_the_baseline() -> None:
    text = brief(EXTEND, WITH_BASELINE, [], kind="feature", codebase=FILES, baseline=BASELINE)
    assert EXTEND_RULES in text
    assert "never build a separate application beside it" in text
    assert "Introduce no new design system" in text
    assert "- Do not change GET /api/employees" in text
    assert "- app/employees.py (210)" in text
    # The baseline: its rules, then what the untouched code passed.
    assert "Rules for the recorded baseline:" in text
    assert "Use the gate `regression_tests` (not `unit_tests`)" in text
    assert f"Results of the untouched code (commit {BASELINE['commit_sha'][:12]})" in text
    assert "12 (unit 12): 11 pass, 1 fail" in text
    assert "known failures: tests.test_employees::test_export_csv" in text
    # build failed on the untouched code: the final checkpoint does not require it.
    assert (
        "the final checkpoint runs what the untouched code passed: compile, db_migration, "
        "backend_start, runtime, frontend_start;"
    ) in text
    assert "build: fail (vite build: 2 type errors)" in text


def test_a_feature_on_a_built_project_gets_neither_the_extend_rules_nor_a_baseline() -> None:
    text = brief(BUILD, WITHOUT_BASELINE, [], kind="feature", codebase=FILES)
    assert "impact_analysis" in text
    assert EXTEND_RULES not in text
    assert "Rules for the recorded baseline" not in text
    # A built project's feature asked for a baseline gets the baseline rules, not the extend ones.
    asked = brief(BUILD, WITH_BASELINE, [], kind="feature", codebase=FILES, baseline=BASELINE)
    assert "Rules for the recorded baseline:" in asked
    assert EXTEND_RULES not in asked
    # Before the baseline is recorded the rules stand without results.
    early = brief(EXTEND, WITH_BASELINE, [], kind="feature", codebase=FILES, baseline=None)
    assert "Rules for the recorded baseline:" in early
    assert "Results of the untouched code" not in early


def test_a_baselined_feature_is_held_to_what_the_untouched_code_passed() -> None:
    plan = validate(graph(), reviews=True, feature=True, write_scopes=role_scopes())
    shaped = with_final_gates(plan, feature_run(WITH_BASELINE))
    gates = {t.key: t.gates for t in shaped.tasks}
    assert gates["reviews-api"] == ("compile", "regression_tests")
    assert gates["reviews-tests"] == ("regression_tests",)
    checkpoints = {c.name: c.gates for c in shaped.checkpoints}
    assert checkpoints["mid"] == ("regression_tests",)
    # The gates the untouched code passed, never `build` (it failed before the change), and the
    # regression check.
    assert checkpoints["final"] == (
        "compile",
        "db_migration",
        "backend_start",
        "runtime",
        "frontend_start",
        "regression_tests",
    )
    assert shaped.notes[-1].startswith("Feature with baseline: the final checkpoint runs")

    # Without a baseline a feature keeps its own policy: the regression suites it asked for.
    plain = with_final_gates(plan, feature_run(WITHOUT_BASELINE, baseline=None))
    final = next(c for c in plain.checkpoints if c.name == "final")
    assert "unit_tests" in final.gates
    assert "regression_tests" not in final.gates


def test_the_plan_approval_of_a_baselined_feature_shows_the_baseline() -> None:
    run = feature_run(WITH_BASELINE)
    run.plan = {"tasks": [], "checkpoints": [], "notes": []}
    details = plan_details(run)
    assert details["run_kind"] == "feature"
    assert details["feature"] == {
        "constraints": ["Do not change GET /api/employees"],
        "baseline": BASELINE,
        "stories": [],
    }
    plain = feature_run(WITHOUT_BASELINE, baseline=None)
    plain.plan = {"tasks": [], "checkpoints": [], "notes": []}
    assert "feature" not in plan_details(plain)


def test_code_the_platform_cannot_measure_says_why_for_an_extension(tmp_path: Path) -> None:
    (tmp_path / "manage.py").write_text("")
    reason = modernize.unsupported_reason(tmp_path, "Extending")
    assert reason.startswith("Extending needs code the platform can build and test")
    assert "Django (Python)" in reason
    assert modernize.unsupported_reason(tmp_path).startswith("Modernizing needs code")
