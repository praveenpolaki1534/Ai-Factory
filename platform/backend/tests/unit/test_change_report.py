"""The change report of a modernize or feature run (15 §20) from what the run recorded: its
request, tasks, changed files with their owning tasks, gates before and after, and the test
comparison of ``regression_tests``."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from aifp.gates.runner import BASELINE_CHECKPOINT
from aifp.migration import change_report
from aifp.migration.change_report import ChangeInputs, FileChange, build

STARTED = datetime(2026, 11, 18, 9, 0, tzinfo=UTC)


def gate(status: str, reason: str | None = None, **metrics: Any) -> dict[str, Any]:
    return {"status": status, "reason": reason, "metrics": metrics, "blockers": []}


def modernize_inputs(**changes: Any) -> ChangeInputs:
    tasks = [
        {"id": "t1", "task_key": "impact", "title": "Impact", "role": "architect",
         "task_type": "impact_analysis", "status": "completed"},
        {"id": "t2", "task_key": "refactor-notes", "title": "Refactor", "role": "backend_dev",
         "task_type": "implement_backend", "status": "completed"},
        {"id": "t3", "task_key": "notes-tests", "title": "Tests", "role": "testing",
         "task_type": "generate_tests", "status": "completed"},
    ]  # fmt: skip
    inputs = ChangeInputs(
        run={
            "run_no": 4,
            "kind": "modernize",
            "status": "completed",
            "params": {
                "operations": [
                    "code_refactoring",
                    "performance_optimization",
                    "dependency_upgrade",
                ],
                "prompt": "Modernize this existing codebase: code modernization and refactoring."
                "\n\nKeep the API.",
            },
            "summary": {},
            "error": None,
            "failure_reason": None,
            "started_at": STARTED,
            "completed_at": STARTED + timedelta(minutes=42),
        },
        tasks=tasks,
        base="a" * 40,
        head="b" * 40,
        files=[
            FileChange(".ai-factory/context.md", "modified", 3, 1, None),
            FileChange("app/notes.py", "modified", 80, 52, "refactor-notes"),
            FileChange("app/logo.png", "added", None, None, "refactor-notes"),
            FileChange("migrations/versions/0002_note_index.py", "added", 20, 0, "refactor-notes"),
            FileChange("tests/test_notes_more.py", "added", 40, 0, "notes-tests"),
        ],
        files_total=5,
        before={
            "compile": gate("pass"),
            "backend_start": gate("pass"),
            "frontend_start": gate("not_run", "the project has no frontend"),
            "regression_tests": gate(
                "pass", "5 tests recorded", tests_total=5, tests_passed=5, tests_failed=0
            ),
        },
        after={
            "compile": gate("pass"),
            "backend_start": gate("pass"),
            "regression_tests": gate(
                "pass",
                "5 of 5 tests that passed before still pass",
                baseline_passed=5,
                still_passing=5,
                regressed=0,
                removed=0,
                new_tests=3,
                new_failing=0,
                known_failures=0,
                fixed=0,
                suites={"unit": {}},
            ),
            "security": gate("not_run", "no scanner for this stack"),
        },
        cost_usd=1.234,
    )
    for name, value in changes.items():
        setattr(inputs, name, value)
    return inputs


def test_a_completed_modernize_run_reports_every_section() -> None:
    body, markdown = build(modernize_inputs())
    assert body["kind"] == "final"
    summary = body["summary"]
    assert (summary["files_changed"], summary["files_added"], summary["files_modified"]) == (
        5,
        3,
        2,
    )
    assert (summary["lines_added"], summary["lines_removed"]) == (143, 53)  # the PNG has no lines
    assert (summary["tasks_completed"], summary["tasks_total"]) == (3, 3)
    assert (summary["duration_s"], summary["cost_usd"]) == (2520, 1.234)
    assert body["database"] == [
        {"path": "migrations/versions/0002_note_index.py", "status": "added"}
    ]
    for heading in (
        "# Change report: run #4 (modernize)",
        "## Summary of changes",
        "## Files",
        "## Database changes",
        "## API changes",
        "## Feature inventory",
        "## Regression results",
        "## Security and review",
        "## Known issues and next steps",
    ):
        assert heading in markdown
    assert (
        "Code modernization and refactoring, Performance optimization, Dependency upgrade."
        in markdown
    )
    assert (
        "Base `aaaaaaa` → result `bbbbbbb` · Status: completed · Model cost: $1.23 · "
        "Duration: 42 min"
    ) in markdown
    assert "- Request: Modernize this existing codebase" in markdown
    assert "| `app/notes.py` | modified | refactor-notes | +80 -52 |" in markdown
    assert "| `app/logo.png` | added | refactor-notes | binary |" in markdown
    assert "| `.ai-factory/context.md` | modified | platform | +3 -1 |" in markdown
    assert "| compile | pass | pass |" in markdown
    assert "| frontend_start | not run | not run |" in markdown
    assert "| security | - | not run |" in markdown
    assert (
        "5 tests passed on the untouched code: 5 still pass, 0 fail now, 0 were removed or "
        "skipped. 3 new tests (0 failing). 0 known failures as before; 0 fixed. (5 tests "
        "recorded before the change.)"
    ) in markdown
    issues = body["known_issues"]
    assert "`security` not run at the end: no scanner for this stack" in issues
    assert any(i.startswith("Performance optimization: Speed was not measured") for i in issues)
    # No install gate ran before or after: the upgraded versions were never installed.
    assert any(i.startswith("Dependencies were not installed in the sandbox") for i in issues)
    assert issues[-1].startswith("The API contract diff and the feature inventory")
    assert "Destructive changes are not detected yet" in markdown
    assert "Every changed file is inside the paths the approved plan's tasks owned." in markdown


def test_files_outside_the_approved_plan_are_listed_with_their_reason() -> None:
    files = [
        FileChange(".ai-factory/context.md", "modified", 3, 1, None, planned=False),
        FileChange("app/notes.py", "modified", 80, 52, "refactor-notes"),
        FileChange(
            "app/auth/deps.py", "modified", 2, 1, "debug-regression-1", planned=False, cause="debug"
        ),
        FileChange("scripts/fix.py", "added", 5, 0, None, planned=False),
    ]
    body, markdown = build(modernize_inputs(files=files, files_total=4))
    assert body["summary"]["files_outside_plan"] == 2  # the platform's own context is not counted
    assert body["outside_plan"] == [
        {"path": ".ai-factory/context.md", "task": None,
         "reason": "written by the platform (the project context)"},
        {"path": "app/auth/deps.py", "task": "debug-regression-1",
         "reason": "changed by debug-regression-1, added during the run (debugging a failed gate)"},
        {"path": "scripts/fix.py", "task": None, "reason": "changed by a commit no task made"},
    ]  # fmt: skip
    assert "## Files outside the approved plan" in markdown
    assert (
        "| `app/auth/deps.py` | changed by debug-regression-1, added during the run (debugging a "
        "failed gate) |"
    ) in markdown
    assert (
        "2 changed files outside the approved plan's paths: see the list and its reasons, and "
        "review them." in body["known_issues"]
    )


def test_a_failed_feature_run_says_what_it_could_not_prove() -> None:
    inputs = modernize_inputs(
        before={},
        after={"compile": gate("pass"), "unit_tests": gate("fail", "2 tests failed")},
    )
    inputs.run.update(
        kind="feature",
        status="failed",
        failure_reason="mandatory_gate_failed",
        params={"prompt": "Let customers cancel an order."},
    )
    body, markdown = build(inputs)
    assert body["regression"]["baseline"] is False
    assert "| Gate | Before (not recorded) | After the change |" in markdown
    assert "it was started without a baseline" in markdown
    assert body["known_issues"][0] == "The run failed (mandatory_gate_failed)."
    assert "`unit_tests` fail at the end: 2 tests failed" in body["known_issues"]
    assert "The regression check did not run at the end." in markdown
    assert not any("Dependencies were not installed" in i for i in body["known_issues"])


def test_a_report_of_a_run_that_goes_on_says_so() -> None:
    inputs = modernize_inputs(after={}, head=None, files=[], files_total=0)
    inputs.run.update(status="running", completed_at=None)
    body, markdown = build(inputs)
    assert body["kind"] == "progress"
    assert "Progress report: the run is still going." in markdown
    assert "Duration: not finished" in markdown
    assert "No file changed." in markdown


def test_the_baseline_checkpoint_name_matches_the_gate_runner() -> None:
    assert change_report.BASELINE == BASELINE_CHECKPOINT


def test_migration_files_are_recognised() -> None:
    assert change_report._is_migration("migrations/versions/0002_x.py")
    assert change_report._is_migration("backend/alembic/versions/0003_y.py")
    assert change_report._is_migration("prisma/migrations/20261118_init/migration.sql")
    assert change_report._is_migration("db/schema.sql")
    assert not change_report._is_migration("app/notes.py")
