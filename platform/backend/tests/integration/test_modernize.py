"""Modernize runs (13 §2.17, 15 Part B): the imported fastapi-mini application is measured before
any change (the baseline: compile, start, runtime and its tests, by the local process sandbox),
the planner gets the chosen operations with that baseline, the plan's gates hold the changed
code to it, and ``regression_tests`` compares changed code with it test by test. The planner's
model is scripted; real git, PostgreSQL and processes."""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import yaml
from sqlalchemy import select

from aifp.agents import modernize
from aifp.agents.planner import run_plan
from aifp.core.db import tenant_transaction
from aifp.core.objectstore import LocalObjectStore
from aifp.gates.runner import BASELINE_CHECKPOINT, GateOutcome, GateRunner
from aifp.indexing.jobs import INDEX_JOB, index_codebase
from aifp.jobs.queue import Job
from aifp.jobs.worker import JobContext
from aifp.orchestrator import tick as tick_module
from aifp.orchestrator.models import ExecutionRun
from aifp.orchestrator.states import RunStatus
from aifp.sandbox.client import LocalProcessSandbox
from aifp.sandbox.service import SandboxService
from aifp.sources.service import IMPORT_JOB, source_import
from aifp.workspace.service import WorkspaceService
from tests.integration.conftest import OBJECT_ROOT, owner_sql
from tests.integration.test_agent_runtime import workspace  # noqa: F401 - fixture
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures used by `world`
    app_sessions,
    system_sessions,
)
from tests.integration.test_feature_runs import request_text
from tests.integration.test_planner import World, world  # noqa: F401 - fixture
from tests.integration.test_source_analysis import zipped

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures"
OPERATIONS = ["code_refactoring", "improve_testing", "generate_docs"]


def modernize_graph() -> dict[str, Any]:
    tasks = [
        {"key": "impact", "role": "architect", "task_type": "impact_analysis",
         "title": "Impact of the modernization", "spec": "Read app/notes.py and the tests.",
         "owned_paths": ["docs/architecture/impact-modernization.md"], "depends_on": [],
         "gates": [], "priority": 90},
        {"key": "refactor-notes", "role": "backend_dev", "task_type": "implement_backend",
         "title": "Refactor the notes routes", "spec": "Pydantic models, one response builder.",
         "owned_paths": ["app/notes.py"], "depends_on": ["impact"],
         "gates": ["compile", "unit_tests"], "priority": 70, "estimate": {"complexity": "m"}},
        {"key": "notes-tests", "role": "testing", "task_type": "generate_tests",
         "title": "Tests for update and delete", "spec": "Cover the untested routes.",
         "owned_paths": ["tests/test_notes_more.py"], "depends_on": ["refactor-notes"],
         "gates": ["unit_tests"], "priority": 60},
        {"key": "docs", "role": "documentation", "task_type": "generate_docs",
         "title": "Modernization notes", "spec": "docs/MODERNIZATION.md and the README.",
         "owned_paths": ["docs/MODERNIZATION.md", "README.md"], "depends_on": ["notes-tests"],
         "gates": [], "priority": 40},
    ]  # fmt: skip
    return {"schema_version": 1, "tasks": tasks, "checkpoints": []}


# The refactor a modernize run is after: the same behaviour, built once.
REFACTORED = """from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

router = APIRouter()
_notes: dict[int, dict[str, object]] = {}
_next_id = 1


class NoteIn(BaseModel):
    title: str = ""
    body: str = ""


def _out(note_id: int) -> dict[str, object]:
    return {"id": note_id, **_notes[note_id]}


def _found(note_id: int) -> None:
    if note_id not in _notes:
        raise HTTPException(status_code=404, detail="Note not found")


@router.get("/api/notes")
def list_notes(q: str | None = None) -> list[dict[str, object]]:
    needle = (q or "").lower()
    return [_out(i) for i, n in _notes.items()
            if needle in str(n["title"]).lower() or needle in str(n["body"]).lower()]


@router.post("/api/notes", status_code=201)
def create_note(data: NoteIn) -> dict[str, object]:
    global _next_id
    if not data.title:
        raise HTTPException(status_code=422, detail="title is required")
    note_id, _next_id = _next_id, _next_id + 1
    _notes[note_id] = {"title": data.title, "body": data.body, "done": False}
    return _out(note_id)


@router.get("/api/notes/{note_id}")
def get_note(note_id: int) -> dict[str, object]:
    _found(note_id)
    return _out(note_id)


@router.put("/api/notes/{note_id}")
def update_note(note_id: int, data: dict[str, object]) -> dict[str, object]:
    _found(note_id)
    if "title" in data and not data["title"]:
        raise HTTPException(status_code=422, detail="title is required")
    for key in ("title", "body"):
        if key in data:
            _notes[note_id][key] = data[key]
    if "done" in data:
        _notes[note_id]["done"] = bool(data["done"])
    return _out(note_id)


@router.delete("/api/notes/{note_id}", status_code=204)
def delete_note(note_id: int) -> None:
    _found(note_id)
    del _notes[note_id]
"""

NEW_TEST = """from fastapi.testclient import TestClient

from app.main import app


def test_listing_without_a_query_returns_every_note():
    client = TestClient(app)
    client.post("/api/notes", json={"title": "One"})
    assert any(n["title"] == "One" for n in client.get("/api/notes").json())
"""


async def test_a_modernize_run_records_the_baseline_then_plans(
    world: World,  # noqa: F811 - fixture
    workspace: WorkspaceService,  # noqa: F811 - fixture
    tmp_path: Path,
) -> None:
    w = world
    w.users.app.state.workspace = workspace
    expected = yaml.safe_load((FIXTURES / "fastapi-mini" / "fixture.yaml").read_text("utf-8"))
    store = LocalObjectStore(OBJECT_ROOT)
    gates = GateRunner(
        w.sessions, SandboxService(w.sessions, LocalProcessSandbox()), probe_timeout_s=60
    )
    ctx = JobContext(
        app_sessions=w.sessions,
        services={"planner": w.planner, "workspace": workspace, "gates": gates,
                  "object_store": store},
    )  # fmt: skip
    url = f"{w.base}/modernize"
    body: dict[str, Any] = {
        "operations": OPERATIONS,
        "notes": "Keep every route as it is.",
        "options": {"improve_testing": {"target_line_coverage_pct": 80}},
    }

    # Nothing to modernize before there is code.
    early = await w.user.post(url, json=body)
    assert early.status_code == 409, early.text
    assert "no code to modernize" in early.json()["detail"]

    data = zipped(FIXTURES / "fastapi-mini", "fastapi-mini-main")
    accepted = await w.user.post(
        f"{w.base}/repository/upload", files={"file": ("notes.zip", data, "application/zip")}
    )
    assert accepted.status_code in {201, 202}, accepted.text
    payload = {"source_id": accepted.json()["id"], "project_id": str(w.project)}
    await source_import(Job(1, w.user.org_id, "ingestion", IMPORT_JOB, payload, 1, 3, 0), ctx)
    # The import queues the code index of main; the plan's impact is read from it.
    index = {"project_id": str(w.project), "ref": "main"}
    await index_codebase(Job(1, w.user.org_id, "indexing", INDEX_JOB, index, 1, 3, 0), ctx)

    for invalid, field in (
        ({"operations": []}, "operations"),
        ({"operations": ["rewrite_everything"]}, "operations"),
        ({"operations": ["code_refactoring"], "scope_paths": ["../elsewhere/**"]}, "scope_paths"),
        ({"operations": ["code_refactoring"], "scope_paths": ["/etc/**"]}, "scope_paths"),
    ):
        refused = await w.user.post(url, json=invalid)
        assert refused.status_code == 422, (invalid, refused.text)
        assert field in refused.json()["errors"][0]["loc"], refused.text
    viewer = await w.user_viewer()
    assert (await viewer.post(url, json=body)).status_code == 403

    started = await w.user.post(url, json=body, headers={"Idempotency-Key": "modernize-1"})
    assert started.status_code == 202, started.text
    run = started.json()
    assert (run["kind"], run["status"]) == ("modernize", "queued")
    again = await w.user.post(url, json=body, headers={"Idempotency-Key": "modernize-1"})
    assert again.json()["id"] == run["id"]
    run_id = UUID(run["id"])
    stored = await w.run(run_id)
    assert stored.params["operations"] == OPERATIONS
    assert stored.params["prompt"] == (
        "Modernize this existing codebase: code modernization and refactoring, improve "
        "testing, generate documentation.\n\nKeep every route as it is."
    )
    assert stored.params["options"] == {"improve_testing": {"target_line_coverage_pct": 80}}
    assert stored.params["base_version_id"]

    assert await w.tick(run_id) == "running"
    w.provider.answers = [json.dumps(modernize_graph())]
    await run_plan(
        Job(1, w.user.org_id, "agents", "run_plan", {"run_id": str(run_id)}, 1, 5, 0), ctx
    )

    # The baseline: the untouched code, measured before the planner saw anything.
    planned = await w.run(run_id)
    baseline = (planned.summary or {})["baseline"]
    assert baseline["gates"] == expected["baseline"]["gates"], baseline
    assert baseline["stack"] == {"backend": "fastapi", "frontend": None}
    tests = baseline["tests"]
    assert (tests["total"], tests["passed"], tests["failed"]) == (5, 5, 0)
    rows = await owner_sql(
        w.owner_url,
        "SELECT suite_kind, is_baseline, tests_total, tests_passed, commit_sha FROM test_runs "
        "WHERE run_id = :r",
        {"r": run_id},
    )
    assert [tuple(r)[:4] for r in rows] == [("unit", True, 5, 5)]
    assert rows[0][4] == baseline["commit_sha"]
    recorded = await owner_sql(
        w.owner_url,
        "SELECT gate_type, status FROM quality_gate_results WHERE run_id = :r "
        "AND checkpoint_name = :c ORDER BY gate_type",
        {"r": run_id, "c": BASELINE_CHECKPOINT},
    )
    assert dict(tuple(r) for r in recorded) == expected["baseline"]["gates"]
    events = await owner_sql(
        w.owner_url,
        "SELECT type FROM run_events WHERE run_id = :r AND type LIKE 'run.baseline%' ORDER BY id",
        {"r": run_id},
    )
    assert [e[0] for e in events] == ["run.baseline_started", "run.baseline_recorded"]

    # The planner saw the operations, the baseline and the existing files.
    prompt = request_text(w.provider.requests[0])
    assert "This run modernizes an existing, working codebase" in prompt
    assert "- Improve testing: add tests" in prompt
    assert "Aim for 80% line coverage." in prompt
    assert "- tests: 5 (unit 5): 5 pass, 0 fail" in prompt
    assert "Keep every route as it is." in prompt
    # The code index lists what exists: paths and line counts, never content.
    assert "Existing files (path, lines):" in prompt
    assert "- app/notes.py (" in prompt
    assert "- tests/test_notes.py (31) [test]" in prompt

    # The plan's gates hold the changed code to the baseline.
    plan = planned.plan or {}
    gates_of = {t["key"]: t["gates"] for t in plan["tasks"]}
    assert gates_of["refactor-notes"] == ["compile", "regression_tests"]
    assert gates_of["notes-tests"] == ["regression_tests"]
    [final] = [c for c in plan["checkpoints"] if c["name"] == "final"]
    assert final["gates"] == expected["final_gates"]
    assert planned.status == "waiting_approval"
    [approval] = (await w.user.get(f"{w.base}/approvals")).json()["items"]
    details = approval["details"]
    assert (approval["kind"], details["run_kind"]) == ("plan", "modernize")
    assert details["modernize"]["operations"] == OPERATIONS
    assert details["modernize"]["baseline"]["tests"]["passed"] == 5
    # 15 §17: what the plan reaches in the existing code, before anyone approves it.
    impact = details["impact"]
    assert (impact["available"], impact["index_ready"]) == (True, True)
    assert impact["index_commit"] == baseline["commit_sha"]
    assert "app/notes.py" in impact["existing"]
    assert {"docs/architecture/impact-modernization.md", "tests/test_notes_more.py",
            "docs/MODERNIZATION.md"} <= set(impact["new_places"])  # fmt: skip
    assert impact["dependents"] == ["app/main.py"]  # it imports the notes routes
    assert impact["tests"] == ["tests/test_notes.py"]  # through app/main.py
    assert impact["risk"]["level"] == "low", impact["risk"]

    # The regression check on changed code: a faithful refactor with a new test passes...
    source = workspace.run_worktree(w.user.org_id, w.project, planned.run_no)
    changed = tmp_path / "changed"
    shutil.copytree(source, changed, ignore=shutil.ignore_patterns(".git", "__pycache__"))
    notes = changed / "app" / "notes.py"

    async def regression() -> GateOutcome:
        [outcome] = await gates.run(
            organization_id=w.user.org_id,
            project_id=w.project,
            run_id=run_id,
            task_id=None,
            gates=["regression_tests"],
            workdir=changed,
            commit_sha="b" * 40,
            scope="final",
        )
        return outcome

    notes.write_text(REFACTORED, "utf-8")
    (changed / "tests" / "test_listing.py").write_text(NEW_TEST, "utf-8")
    good = await regression()
    assert good.status == "pass", (good.reason, good.blockers)
    assert good.reason == "5 of 5 tests that passed before still pass"
    assert (good.metrics["still_passing"], good.metrics["new_tests"]) == (5, 1)

    # ... and one that breaks a route, drops a test and adds a failing one does not.
    working = "    _found(note_id)\n    return _out(note_id)\n"
    assert REFACTORED.count(working) == 1  # get_note's body
    notes.write_text(
        REFACTORED.replace(working, "    raise HTTPException(status_code=404)\n"), "utf-8"
    )
    test_file = changed / "tests" / "test_notes.py"
    test_file.write_text(test_file.read_text("utf-8").split("def test_search_by_title")[0], "utf-8")
    (changed / "tests" / "test_listing.py").write_text(
        NEW_TEST.replace("assert any(", "assert not any("), "utf-8"
    )
    bad = await regression()
    assert bad.status == "fail", bad.reason
    assert bad.reason == (
        "1 passed before and fail now; 1 passed before and no longer run; 1 new tests fail"
    )
    summaries = [b["summary"] for b in bad.blockers]
    assert summaries[0].startswith("tests.test_notes::test_create_and_get_a_note passed before")
    assert summaries[1].startswith(
        "tests.test_notes::test_search_by_title passed before the change"
    )
    assert summaries[2].startswith("tests.test_listing::test_listing_without_a_query")
    assert {b["file"] for b in bad.blockers} == {"tests/test_notes.py", "tests/test_listing.py"}
    stored_runs = await owner_sql(
        w.owner_url,
        "SELECT count(*) FILTER (WHERE is_baseline), count(*) FILTER (WHERE NOT is_baseline) "
        "FROM test_runs WHERE run_id = :r",
        {"r": run_id},
    )
    assert tuple(stored_runs[0]) == (1, 2)  # the baseline once, then each comparison


KNOWN_FAILURE = """

def test_export_is_csv():  # broken before anyone touched the code
    assert client.get("/api/notes/export").status_code == 200
"""


async def test_known_failures_are_recorded_and_never_block(
    world: World,  # noqa: F811 - fixture
    tmp_path: Path,
) -> None:
    w = world
    started = await w.user.post(f"{w.base}/plan", json={"prompt": "Modernize the notes API."})
    run_id = UUID(started.json()["id"])  # any run owns the results
    project = tmp_path / "notes"
    shutil.copytree(
        FIXTURES / "fastapi-mini", project, ignore=shutil.ignore_patterns("__pycache__")
    )
    tests = project / "tests" / "test_notes.py"
    tests.write_text(tests.read_text("utf-8") + KNOWN_FAILURE, "utf-8")
    gates = GateRunner(w.sessions, SandboxService(w.sessions, LocalProcessSandbox()))

    async def run_gate(*, baseline: bool) -> GateOutcome:
        [outcome] = await gates.run(
            organization_id=w.user.org_id,
            project_id=w.project,
            run_id=run_id,
            task_id=None,
            gates=["regression_tests"],
            workdir=project,
            commit_sha="c" * 40,
            scope="checkpoint",
            checkpoint_name=BASELINE_CHECKPOINT if baseline else "mid",
            baseline=baseline,
        )
        return outcome

    recorded = await run_gate(baseline=True)
    assert recorded.status == "warn", recorded.reason
    assert (
        recorded.reason == "6 tests recorded; 1 fail on the untouched code and are known failures"
    )
    assert recorded.metrics["known"] == ["tests.test_notes::test_export_is_csv"]

    unchanged = await run_gate(baseline=False)
    assert unchanged.status == "pass", unchanged.blockers
    assert unchanged.reason == (
        "5 of 5 tests that passed before still pass; 1 known failures as before"
    )
    # Deleting every test is not a way to pass.
    shutil.rmtree(project / "tests")
    emptied = await run_gate(baseline=False)
    assert emptied.status == "fail"
    assert emptied.reason == "5 passed before and no longer run"
    assert emptied.metrics["removed_failing"] == 1


async def test_a_finished_modernize_run_gets_its_change_report(
    world: World,  # noqa: F811 - fixture
    workspace: WorkspaceService,  # noqa: F811 - fixture
) -> None:
    """15 §20: the tasks' commits on the run branch, the final gates and the run's end become
    the change report, written once by the worker and served by the reports API."""
    w = world
    org = w.user.org_id
    w.users.app.state.workspace = workspace
    store = LocalObjectStore(OBJECT_ROOT)
    gates = GateRunner(
        w.sessions, SandboxService(w.sessions, LocalProcessSandbox()), probe_timeout_s=60
    )
    ctx = JobContext(
        app_sessions=w.sessions,
        services={"planner": w.planner, "workspace": workspace, "gates": gates,
                  "object_store": store},
    )  # fmt: skip
    data = zipped(FIXTURES / "fastapi-mini", "fastapi-mini-main")
    accepted = await w.user.post(
        f"{w.base}/repository/upload", files={"file": ("notes.zip", data, "application/zip")}
    )
    payload = {"source_id": accepted.json()["id"], "project_id": str(w.project)}
    await source_import(Job(1, org, "ingestion", IMPORT_JOB, payload, 1, 3, 0), ctx)
    started = await w.user.post(f"{w.base}/modernize", json={"operations": OPERATIONS})
    run_id = UUID(started.json()["id"])
    await w.tick(run_id)
    w.provider.answers = [json.dumps(modernize_graph())]
    await run_plan(Job(1, org, "agents", "run_plan", {"run_id": str(run_id)}, 1, 5, 0), ctx)
    run = await w.run(run_id)
    task_ids = {
        str(r[0]): UUID(str(r[1]))
        for r in await owner_sql(
            w.owner_url,
            "SELECT task_key, id FROM execution_tasks WHERE run_id = :r",
            {"r": run_id},
        )
    }

    # Two tasks commit their work the way agents do (08 §A15.2), and it lands on the run branch.
    for key, role, path, content in (
        ("refactor-notes", "backend_dev", "app/notes.py", REFACTORED),
        ("notes-tests", "testing", "tests/test_notes_more.py", NEW_TEST),
    ):
        tree = await workspace.add_worktree(
            org, w.project, run_no=run.run_no, task_id=task_ids[key], task_key=key, attempt=1
        )
        (tree.path / path).write_text(content, encoding="utf-8")
        commit = await workspace.commit_attempt(
            tree, role=role, title=key, task_id=task_ids[key], attempt=1
        )
        assert commit is not None
        merged = await workspace.merge_attempt(
            org, w.project, run_no=run.run_no, branch=tree.branch, title=key
        )
        assert merged.merged
    head = await workspace.ensure_run_branch(org, w.project, run.run_no)
    await owner_sql(
        w.owner_url,
        "UPDATE execution_tasks SET status = 'completed', merged_commit = :head WHERE run_id = :r",
        {"r": run_id, "head": head},
    )
    final = await gates.run(
        organization_id=org,
        project_id=w.project,
        run_id=run_id,
        task_id=None,
        gates=["compile", "backend_start", "runtime", "regression_tests"],
        workdir=workspace.run_worktree(org, w.project, run.run_no),
        commit_sha=head,
        scope="final",
    )
    assert [o.status for o in final] == ["pass", "pass", "pass", "pass"], [
        (o.gate_type, o.reason) for o in final
    ]

    # The run ends: the tick's finish queues the report once.
    await owner_sql(
        w.owner_url, "UPDATE execution_runs SET status = 'running' WHERE id = :r", {"r": run_id}
    )
    async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
        locked = await s.scalar(select(ExecutionRun).where(ExecutionRun.id == run_id))
        assert locked is not None
        await tick_module._finish(s, locked, RunStatus.COMPLETED, datetime.now(UTC))
    jobs = await owner_sql(
        w.owner_url,
        "SELECT payload->>'run_id', dedupe_key FROM jobs WHERE job_type = 'change_report'",
    )
    assert [tuple(j) for j in jobs] == [(str(run_id), f"change-report:{run_id}")]
    job = Job(1, org, "default", "change_report", {"run_id": str(run_id)}, 1, 5, 0)
    await modernize.write_change_report(job, ctx)
    await modernize.write_change_report(job, ctx)  # a second delivery stores nothing more

    listed = (await w.user.get(f"{w.base}/reports", params={"type": "change_report"})).json()
    [item] = listed["items"]
    assert (item["run_id"], item["metadata"]["kind"]) == (str(run_id), "final")
    assert item["metadata"]["files_changed"] == 2
    report = (await w.user.get(f"{w.base}/reports/{item['id']}")).json()["content"]
    body, markdown = report["body"], report["markdown"]
    assert body["commits"] == {"base": run.summary["baseline"]["commit_sha"], "head": head}
    assert body["files"] == [
        {"path": "app/notes.py", "status": "modified", "added": body["files"][0]["added"],
         "removed": body["files"][0]["removed"], "task": "refactor-notes"},
        {"path": "tests/test_notes_more.py", "status": "added", "added": 9, "removed": 0,
         "task": "notes-tests"},
    ]  # fmt: skip
    assert "| `tests/test_notes_more.py` | added | notes-tests | +9 -0 |" in markdown
    # FR-MOD-06: every change stayed inside what the approved plan's tasks owned.
    assert (body["outside_plan"], body["summary"]["files_outside_plan"]) == ([], 0)
    assert "Every changed file is inside the paths the approved plan's tasks owned." in markdown
    assert "| regression_tests | pass | pass |" in markdown
    assert "5 tests passed on the untouched code: 5 still pass, 0 fail now" in markdown
    assert "1 new tests (0 failing)" in markdown
