"""Deterministic memory templates (14 §5, §9): execution summaries, secret screening of role notes,
the L3 decision index line, open/resolved issues, and the ``decisions.md`` projection."""

from __future__ import annotations

import json
from datetime import date
from uuid import UUID

import pytest

from aifp.context.writers import TaskFacts, decision_line, execution_summary, has_secret, is_open
from aifp.workspace.projection import ProjectionInput, render

FACTS = TaskFacts(
    task_id=UUID(int=1),
    task_key="items",
    title="Items CRUD",
    role="backend_dev",
    run_no=2,
    merged_commit="0123456789abcdef0123",
    gates_passed=("compile", "unit_tests"),
)


def test_execution_summary_is_a_template_over_the_report() -> None:
    report = {
        "status": "completed",
        "summary": "Added   the items\nrouter.",
        "changed_files": [f"app/f{i}.py" for i in range(32)],
        "follow_ups": ["paginate /items"],
    }
    text = execution_summary(FACTS, report, ["D-0001"])
    assert text.splitlines() == [
        "### items: Items CRUD",
        "Run 2 · role backend_dev · status completed · commit 0123456789ab",
        "Summary: Added the items router.",
        "Files changed: " + ", ".join(f"app/f{i}.py" for i in range(30)) + " (+2 more)",
        "Gates passed: compile, unit_tests",
        "Decisions: D-0001",
        "Follow-ups: paginate /items",
    ]
    bare = execution_summary(
        TaskFacts(UUID(int=2), "docs", "Docs", "documentation", 2, None), {"summary": "x"}, []
    )
    assert "Gates passed: none run" in bare
    assert "commit" not in bare.splitlines()[1]


@pytest.mark.parametrize(
    ("note", "secret"),
    [
        ("backend tests need DATABASE_URL pointing to the sandbox Postgres", False),
        ("run `pytest -q tests` from the repo root; app/main.py builds the app", False),
        ("JWT_SECRET=abc123 is what the tests use", True),
        ("api_key: 1234", True),
        ("the provider key is sk-ant-abcdefghijk", True),
        ("db at postgresql://app:hunter2@db:5432/app", True),
        ("send Authorization: Bearer abc.def.ghi", True),
    ],
)
def test_secret_screening(note: str, secret: bool) -> None:
    assert has_secret(note) is secret


def test_decision_index_line_and_issue_state() -> None:
    record = {"id": "D-0003", "title": "Storage", "status": "proposed", "decision": "x"}
    assert decision_line("D-0003", json.dumps(record)) == "D-0003 Storage (proposed)"
    assert decision_line("D-0009", "Use JWT.\nBecause mobile.") == "D-0009 Use JWT."
    assert is_open(json.dumps({"status": "open"}))
    assert not is_open(json.dumps({"status": "resolved"}))
    assert is_open("free text written by a person")


def test_decisions_projection() -> None:
    accepted = {
        "id": "D-0001", "title": "Storage", "status": "superseded", "decision": "in-memory list",
        "context": "no database yet", "proposed_by": "backend_dev", "task": "items", "run_no": 1,
        "superseded_by": "D-0002",
    }  # fmt: skip
    files = render(
        ProjectionInput(
            project_name="Items",
            run_no=1,
            created=date(2026, 11, 6),
            decisions=(("D-0001", json.dumps(accepted)), ("D-0002", "Use SQLite.")),
        )
    )
    assert files[".ai-factory/decisions.md"].decode() == (
        "# Decisions\n\n"
        "> Decisions and assumptions recorded while building this project (ADR-lite).\n\n"
        "## D-0001: Storage\n\n"
        "- Status: superseded\n"
        "- Decision: in-memory list\n"
        "- Context: no database yet\n"
        "- Proposed by: backend_dev (task items, run 1)\n"
        "- Superseded by: D-0002\n\n"
        "## D-0002\n\nUse SQLite.\n"
    )
