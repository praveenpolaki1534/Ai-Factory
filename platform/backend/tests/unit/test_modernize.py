"""A modernize run's planning inputs and gates (15 Part B): the request, the planner's brief with
the operations and the baseline, and the gates the changed code must pass."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from aifp.agents import modernize
from aifp.agents.planner import brief, role_scopes, with_final_gates
from aifp.gates.runner import GateOutcome
from aifp.orchestrator.models import ExecutionRun
from aifp.orchestrator.plan import validate

BASELINE: dict[str, Any] = {
    "commit_sha": "c0ffee" * 6 + "abcd",
    "stack": {"backend": "fastapi", "frontend": None},
    "gates": {
        "compile": "pass",
        "db_migration": "not_run",
        "backend_start": "pass",
        "runtime": "pass",
        "frontend_start": "not_run",
        "build": "not_run",
        "regression_tests": "warn",
        "security": "fail",
    },
    "reasons": {"db_migration": "the project has no migrations"},
    "tests": {
        "total": 6,
        "passed": 5,
        "failed": 1,
        "suites": {"unit": {"total": 6, "passed": 5, "failed": 1, "skipped": 0}},
        "known": ["tests.test_notes::test_export"],
        "unavailable": {},
    },
}


def graph() -> dict[str, Any]:
    tasks = [
        {"key": "impact", "role": "architect", "task_type": "impact_analysis",
         "title": "Impact of the modernization", "spec": "Read the notes module.",
         "owned_paths": ["docs/architecture/impact-modernization.md"], "depends_on": [],
         "gates": [], "priority": 90},
        {"key": "refactor-notes", "role": "backend_dev", "task_type": "implement_backend",
         "title": "Refactor the notes routes", "spec": "Pydantic models, one response builder.",
         "owned_paths": ["app/notes.py"], "depends_on": ["impact"],
         "gates": ["compile", "unit_tests", "frontend_start"], "priority": 70,
         "estimate": {"complexity": "m"}},
        {"key": "notes-tests", "role": "testing", "task_type": "generate_tests",
         "title": "Tests for update and delete", "spec": "Cover the untested routes.",
         "owned_paths": ["tests/test_notes_more.py"], "depends_on": ["refactor-notes"],
         "gates": ["unit_tests", "api_tests"], "priority": 60},
        {"key": "docs", "role": "documentation", "task_type": "generate_docs",
         "title": "Modernization notes", "spec": "docs/MODERNIZATION.md and the README.",
         "owned_paths": ["docs/MODERNIZATION.md", "README.md"], "depends_on": ["notes-tests"],
         "gates": [], "priority": 40},
    ]  # fmt: skip
    return {
        "schema_version": 1,
        "tasks": tasks,
        "checkpoints": [{"name": "mid", "after": ["refactor-notes"], "gates": ["unit_tests"]}],
    }


def run(operations: list[str], baseline: dict[str, Any] | None = BASELINE) -> ExecutionRun:
    return ExecutionRun(
        kind="modernize",
        params={"operations": operations},
        summary={"baseline": baseline} if baseline else {},
    )


def test_the_request_names_the_operations_and_keeps_the_notes() -> None:
    text = modernize.request_text(["code_refactoring", "improve_testing"], "  Keep the API.  ")
    assert text == (
        "Modernize this existing codebase: code modernization and refactoring, improve testing."
        "\n\nKeep the API."
    )
    assert set(modernize.OPERATIONS) == set(modernize.RULES) == set(modernize.LABELS)


def test_the_brief_has_the_operations_their_options_and_the_baseline() -> None:
    params = {
        "prompt": modernize.request_text(["dependency_upgrade", "improve_testing"], None),
        "operations": ["dependency_upgrade", "improve_testing"],
        "options": {"improve_testing": {"target_line_coverage_pct": 70}},
        "scope_paths": ["app/**", "tests/**"],
    }
    project: dict[str, Any] = {
        "name": "Notes",
        "mode": "modernize",
        "description": None,
        "tech_stack": {},
    }
    codebase = [{"path": "app/notes.py", "line_count": 52, "is_test": False},
                {"path": "tests/test_notes.py", "line_count": 31, "is_test": True}]  # fmt: skip
    text = brief(project, params, [], kind="modernize", codebase=codebase, baseline=BASELINE)
    assert "This run modernizes an existing, working codebase" in text
    assert "- Dependency upgrade: upgrade the dependencies" in text
    assert "Stay within the current major versions" in text  # allow_major is off by default
    assert "Aim for 70% line coverage." in text
    assert "Only these paths may change (new files included): app/**, tests/**" in text
    assert "`impact_analysis` task (role architect)" in text
    assert "Use the gate `regression_tests` (not `unit_tests`)" in text
    assert f"Results of the untouched code (commit {BASELINE['commit_sha'][:12]})" in text
    assert "db_migration: not run (the project has no migrations)" in text
    assert (
        "- tests: 6 (unit 6): 5 pass, 1 fail (known failures: tests.test_notes::test_export)"
        in (text)
    )
    # dependency_upgrade fixes what the security scan finds, so `security` is kept although it
    # failed on the untouched code.
    assert (
        "the final checkpoint runs what the untouched code passed: compile, backend_start, "
        "runtime, security; and `regression_tests` whenever the code has tests" in text
    )
    assert "- app/notes.py (52)" in text
    assert "- tests/test_notes.py (31) [test]" in text
    assert "adds a feature" not in text  # not the feature rules


def test_the_final_gates_are_what_the_untouched_code_passed() -> None:
    assert modernize.final_gates(BASELINE, ["code_refactoring"]) == (
        "compile",
        "backend_start",
        "runtime",
        "regression_tests",
    )
    assert "security" in modernize.final_gates(BASELINE, ["security_improvements"])
    # A frontend without tests: nothing for the regression check to run, unless the plan
    # writes tests or improving them is a goal (a gate that does not run fails a checkpoint).
    front = {
        "gates": {
            "compile": "pass",
            "frontend_start": "pass",
            "build": "fail",
            "regression_tests": "not_run",
        }
    }
    assert modernize.final_gates(front, ["ui_modernization"]) == ("compile", "frontend_start")
    assert modernize.final_gates(front, ["ui_modernization"], writes_tests=True)[-1] == (
        "regression_tests"
    )
    assert "regression_tests" in modernize.final_gates(front, ["improve_testing"])


def test_test_gates_run_as_the_regression_check_and_gates_that_failed_before_are_dropped() -> None:
    plan = validate(graph(), reviews=True, feature=True, write_scopes=role_scopes())
    shaped = with_final_gates(plan, run(["code_refactoring", "improve_testing"]))
    gates = {t.key: t.gates for t in shaped.tasks}
    assert gates["refactor-notes"] == ("compile", "regression_tests")  # frontend_start: no frontend
    assert gates["notes-tests"] == ("regression_tests",)
    assert gates["impact"] == ()
    checkpoints = {c.name: c.gates for c in shaped.checkpoints}
    assert checkpoints["mid"] == ("regression_tests",)
    assert checkpoints["final"] == ("compile", "backend_start", "runtime", "regression_tests")
    assert shaped.notes[-1].startswith("Modernize: the final checkpoint runs")
    # A feature run keeps its own policy.
    feature = ExecutionRun(kind="feature", params={"regression": {"suites": ["unit"]}}, summary={})
    [final] = [c for c in with_final_gates(plan, feature).checkpoints if c.name == "final"]
    assert "unit_tests" in final.gates


def test_code_the_platform_cannot_build_is_named(tmp_path: Path) -> None:
    # Laravel has an adapter now (P7); PHP without it does not.
    (tmp_path / "composer.json").write_text("{}", encoding="utf-8")
    reason = modernize.unsupported_reason(tmp_path)
    assert reason.endswith("This project looks like PHP without Laravel, which has no adapter yet.")
    assert "Laravel, ASP.NET Core, FastAPI, Express, NestJS, Next.js or React with Vite" in reason
    other = tmp_path / "other"
    other.mkdir()
    # A class library, not a web project: ASP.NET Core has an adapter (P7), other .NET does not.
    (other / "Shop.csproj").write_text("<Project />", encoding="utf-8")
    assert modernize.unsupported_reason(other).endswith(
        "looks like .NET without an ASP.NET Core web project at its root, which has no adapter yet."
    )
    empty = tmp_path / "empty"
    empty.mkdir()
    assert modernize.unsupported_reason(empty).endswith("None of them was found in this project.")


def test_the_baseline_record_summarises_the_gates_and_tests() -> None:
    outcomes = [
        GateOutcome("compile", "pass"),
        GateOutcome("db_migration", "not_run", reason="the project has no migrations"),
        GateOutcome(
            "regression_tests",
            "warn",
            reason="3 tests recorded; 1 fail",
            metrics={
                "baseline": True,
                "tests_total": 3,
                "tests_passed": 2,
                "tests_failed": 1,
                "suites": {"unit": {"total": 3, "passed": 2, "failed": 1, "skipped": 0}},
                "known": ["t::c"],
            },
        ),
    ]
    record = modernize.baseline_record("a" * 40, "fastapi", None, outcomes)
    assert record["gates"] == {
        "compile": "pass",
        "db_migration": "not_run",
        "regression_tests": "warn",
    }
    assert record["reasons"] == {
        "db_migration": "the project has no migrations",
        "regression_tests": "3 tests recorded; 1 fail",
    }
    assert record["tests"]["known"] == ["t::c"]
    assert (record["tests"]["total"], record["stack"]) == (
        3,
        {"backend": "fastapi", "frontend": None},
    )
