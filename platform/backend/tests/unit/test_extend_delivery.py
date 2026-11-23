"""Delivering an extend project's feature (17 §5.3, §5.4; E4): the extend-rules gate's verdict,
its place at the final checkpoint, the feature's stories in the planner's brief, the push's
commit message and pull-request link, and the delivery sections of the change report."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from aifp.agents import feature_stories, modernize
from aifp.agents.planner import role_scopes, with_final_gates
from aifp.integrations import service as integration_service
from aifp.knowledge import checks
from aifp.migration import change_report
from aifp.orchestrator import checkpoints
from aifp.orchestrator.models import ExecutionRun
from aifp.orchestrator.plan import validate
from aifp.sources import git, push

BASELINE: dict[str, Any] = {
    "commit_sha": "a" * 40,
    "gates": {"compile": "pass", "backend_start": "pass", "regression_tests": "pass"},
    "tests": {"total": 4, "passed": 4, "failed": 0, "known": []},
}


def package(deps: dict[str, str], dev: dict[str, str] | None = None) -> str:
    return json.dumps({"dependencies": deps, "devDependencies": dev or {}})


def verdict(**overrides: Any) -> dict[str, Any]:
    arguments: dict[str, Any] = {
        "changed": [("A", "app/reviews.py", None)],
        "request": "Add performance reviews.",
        "manifests": {},
        "endpoints_before": [],
        "endpoints_after": [],
        "added_lines": {},
        "has_colour_tokens": True,
    }
    return checks.evaluate(**{**arguments, **overrides})


def test_a_change_that_keeps_the_rules_passes() -> None:
    result = verdict(
        changed=[("M", "app/main.py", None), ("A", "migrations/versions/0009_reviews.py", None)],
        endpoints_before=["GET /api/employees", "POST /api/employees/{id}"],
        endpoints_after=[
            "GET /api/employees",
            "POST /api/employees/:employee_id",
            "GET /api/reviews",
        ],
        added_lines={"src/Reviews.tsx": ["<Card style={{ color: 'var(--color-primary)' }} />"]},
    )
    assert result["status"] == "pass"
    assert result["reason"] == "the change keeps the extend rules (2 files changed)"
    assert result["metrics"]["removed_endpoints"] == []


def test_an_edited_migration_and_a_new_ui_library_fail() -> None:
    result = verdict(
        changed=[
            ("M", "database/migrations/2024_01_01_create_users.php", None),
            ("R", "alembic/versions/0003_new.py", "alembic/versions/0003_old.py"),
            ("M", "frontend/package.json", None),
        ],
        manifests={
            "frontend/package.json": (
                package({"react": "^18.3.1", "axios": "^1.0.0"}),
                package(
                    {"react": "^18.3.1", "axios": "^1.7.0", "@mui/material": "^6.0.0"},
                    {"tailwindcss": "^4.0.0"},
                ),
            )
        },
    )
    assert result["status"] == "fail"
    errors = [b["summary"] for b in result["blockers"] if b["severity"] == "error"]
    assert errors[0].startswith("The change edits an existing migration")
    assert "renames an existing migration (alembic/versions/0003_old.py)" in errors[1]
    assert any("Adds Material UI (@mui/material)" in e for e in errors)
    assert any("Adds Tailwind CSS (tailwindcss)" in e for e in errors)
    assert result["metrics"]["migrations_edited"] == 2
    assert result["metrics"]["new_ui_libraries"] == ["Material UI", "Tailwind CSS"]


def test_a_library_the_request_asks_for_is_allowed() -> None:
    result = verdict(
        request="Add a reporting dashboard built with Recharts and Tailwind CSS.",
        changed=[("M", "package.json", None)],
        manifests={"package.json": (package({}), package({}, {"tailwindcss": "^4.0.0"}))},
    )
    assert result["status"] == "pass"
    assert result["metrics"]["new_ui_libraries"] == ["Tailwind CSS"]


def test_a_removed_endpoint_fails_unless_the_request_removes_it() -> None:
    before = ["GET /api/employees", "DELETE /api/employees/{id}", "GET /api/legacy-report"]
    after = ["GET /api/employees", "DELETE /api/employees/{id}"]
    kept = verdict(endpoints_before=before, endpoints_after=after)
    assert kept["status"] == "fail"
    assert kept["metrics"]["removed_endpoints"] == ["GET /api/legacy-report"]
    assert "keep existing API contracts backward compatible" in kept["blockers"][0]["summary"]
    asked = verdict(
        request="Remove the legacy report endpoint.", endpoints_before=before, endpoints_after=after
    )
    assert asked["status"] == "warn"
    assert "the request asks for that" in asked["blockers"][0]["summary"]


def test_major_upgrades_and_hard_coded_colours_are_warnings() -> None:
    result = verdict(
        changed=[("M", "package.json", None), ("M", "src/styles/reviews.css", None)],
        manifests={"package.json": (package({"react": "^17.0.2"}), package({"react": "^18.3.1"}))},
        added_lines={
            "src/styles/reviews.css": [
                ".badge { color: #ff0000; background: rgb(0, 0, 0); }",
                ".ok { color: var(--color-danger); }",
            ],
        },
    )
    assert result["status"] == "warn"
    assert result["metrics"]["major_upgrades"] == ["react ^17.0.2 → ^18.3.1"]
    assert result["metrics"]["hardcoded_colours"] == 2
    # Without colour tokens in the application, colours are its own business.
    plain = verdict(
        changed=[("M", "src/a.css", None)],
        added_lines={"src/a.css": [".x { color: #fff; }"]},
        has_colour_tokens=False,
    )
    assert plain["status"] == "pass"


def test_migration_paths_are_recognized() -> None:
    assert checks.is_migration("app/migrations/0001_initial.py")
    assert checks.is_migration("database/migrations/2024_create.php")
    assert checks.is_migration("alembic/versions/abc.py")
    assert checks.is_migration("src/main/resources/db/migration/V1__init.sql")
    assert not checks.is_migration("app/versions.py")
    assert not checks.is_migration("docs/migration-guide.md")


def graph() -> dict[str, Any]:
    tasks = [
        {"key": "impact", "role": "architect", "task_type": "impact_analysis", "title": "Impact",
         "spec": "Read.", "owned_paths": ["docs/architecture/impact-x.md"], "depends_on": [],
         "gates": [], "priority": 90},
        {"key": "api", "role": "backend_dev", "task_type": "implement_backend", "title": "API",
         "spec": "Build.", "owned_paths": ["app/x.py"], "depends_on": ["impact"],
         "gates": ["compile", "unit_tests"], "priority": 70, "estimate": {"complexity": "s"}},
    ]  # fmt: skip
    return {"schema_version": 1, "tasks": tasks, "checkpoints": []}


def test_an_extend_features_final_checkpoint_checks_the_extend_rules() -> None:
    plan = validate(graph(), reviews=True, feature=True, write_scopes=role_scopes())
    params = {"prompt": "x", "regression": {"suites": ["unit"], "baseline": True}, "extend": True}
    run = ExecutionRun(kind="feature", params=params, summary={"baseline": BASELINE})
    shaped = with_final_gates(plan, run)
    final = next(c for c in shaped.checkpoints if c.name == "final")
    assert final.gates[-2:] == ("requirements_coverage", "extend_rules")
    # Never on a task: a task sees only its own part of the change.
    assert all("extend_rules" not in t.gates for t in shaped.tasks)
    assert all("requirements_coverage" not in t.gates for t in shaped.tasks)
    # A built project's baselined feature is not held to them.
    plain = ExecutionRun(
        kind="feature",
        params={**params, "extend": False},
        summary={"baseline": BASELINE},
    )
    assert (
        "extend_rules"
        not in next(c for c in with_final_gates(plan, plain).checkpoints if c.name == "final").gates
    )
    assert modernize.needs_baseline("feature", params)


def test_the_planner_gets_the_features_stories() -> None:
    stories = {
        "status": "ready",
        "items": [
            {"key": "US-001", "kind": "user_story", "title": "A manager rates a review",
             "priority": "must",
             "criteria": [{"key": "AC-001.1", "title": "Ratings go from 1 to 5"}]},
            {"key": "REQ-002", "kind": "functional", "title": "Reviews are listed per employee",
             "priority": "should", "criteria": []},
        ],
    }  # fmt: skip
    text = feature_stories.brief_text(stories)
    assert text.splitlines()[0].startswith("Stories and acceptance criteria of this feature")
    assert "- US-001 (user_story, must): A manager rates a review" in text
    assert "  - AC-001.1: Ratings go from 1 to 5" in text
    assert "- REQ-002 (functional, should): Reviews are listed per employee" in text
    assert feature_stories.brief_text({"status": "unavailable", "items": []}) == ""
    assert feature_stories.brief_text(None) == ""


def test_the_pushed_commit_and_the_pull_request_link() -> None:
    assert push.default_branch(7) == "ai-factory/feature-7"
    assert push.message("Add performance reviews\nwith ratings", 7) == (
        "Add performance reviews\n\nBuilt by AI Factory, run #7.\n"
    )
    github = git.GitUrl("https://github.com/acme/hrms.git", "github.com", "github")
    assert git.compare_url(github, "ai-factory/feature-7", "main") == (
        "https://github.com/acme/hrms/compare/main...ai-factory/feature-7?expand=1"
    )
    gitlab = git.GitUrl("https://gitlab.com/acme/hrms", "gitlab.com", "gitlab")
    assert git.compare_url(gitlab, "f", None) == (
        "https://gitlab.com/acme/hrms/-/merge_requests/new?merge_request[source_branch]=f"
    )
    other = git.GitUrl("https://git.example.com/acme/hrms", "git.example.com", "generic_git")
    assert git.compare_url(other, "f", None) is None
    assert set(git.PUSH_EXIT) == {91, 92, 93, 94, 95}
    assert "latest commit of the branch" in git.PUSH_EXIT[95]
    # The push queues the integrations' status job by name (the layers cannot import each other).
    assert push.INTEGRATION_STATUS_JOB == integration_service.STATUS_JOB


def test_the_change_report_says_what_is_left_and_how_to_get_it() -> None:
    now = datetime.now(UTC)
    inputs = change_report.ChangeInputs(
        run={
            "run_no": 7, "kind": "feature", "status": "completed", "started_at": now,
            "completed_at": now, "error": None, "failure_reason": None,
            "params": {"prompt": "Add performance reviews.", "extend": True},
            "summary": {"push": {"status": "pushed", "branch": "ai-factory/feature-7",
                                 "compare_url": "https://github.com/acme/hrms/compare/x"}},
        },
        tasks=[
            {"task_key": "impact", "title": "Impact", "status": "completed"},
            {"task_key": "report", "title": "Reviews report page", "status": "failed"},
        ],
        base="a" * 40,
        head="b" * 40,
        after={
            "extend_rules": {
                "status": "fail",
                "reason": "1 extend-rule violation(s), 0 warning(s)",
                "metrics": {"removed_endpoints": ["GET /api/legacy"], "new_ui_libraries": [],
                            "migrations_edited": 0},
                "blockers": ["Removes or renames the endpoint GET /api/legacy"],
            }
        },
    )  # fmt: skip
    body, markdown = change_report.build(inputs)
    assert body["remaining"] == [
        {"task": "report", "title": "Reviews report page", "status": "failed"}
    ]
    assert body["push"]["status"] == "pushed"
    assert (
        "Endpoints the untouched code served and the result no longer does: `GET /api/legacy`"
        in markdown
    )
    assert "## Extend rules" in markdown
    assert "| Reviews report page | failed |" in markdown
    assert "Pushed to the branch `ai-factory/feature-7` of the source repository" in markdown
    assert "can be pushed to a branch of the source repository" in markdown


def test_an_extend_features_coverage_blocks_only_where_its_tests_can_run() -> None:
    """Found building full-stack-fastapi-template: its stories stayed "not implemented" after a
    completed run (the final checkpoint had no coverage), and the gates could not run its backend
    tests, so blocking on coverage would fail a delivery on a check the platform cannot make."""
    params = {"prompt": "x", "regression": {"suites": ["unit"], "baseline": True}, "extend": True}

    def run(regression: str, **extra: Any) -> ExecutionRun:
        gates = {"compile": "pass", "regression_tests": regression}
        return ExecutionRun(kind="feature", params={**params, **extra},
                            summary={"baseline": {"gates": gates}})  # fmt: skip

    assert checkpoints.coverage_enforced(run("pass"))  # its suites ran: tests verify the stories
    assert not checkpoints.coverage_enforced(run("warn"))  # no suite the platform could run
    assert not checkpoints.coverage_enforced(run("not_run"))
    # Every other run keeps coverage as it was.
    assert checkpoints.coverage_enforced(run("warn", extend=False))
    assert checkpoints.coverage_enforced(ExecutionRun(kind="build", params={}, summary={}))
