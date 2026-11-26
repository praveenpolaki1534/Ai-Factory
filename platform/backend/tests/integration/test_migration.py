"""Planning a migration (13 §2.17, 15 §4 stages 1-4): an imported Laravel application is read
into the AppModel, mapped, written down as requirements and planned for FastAPI + React, and the
plan waits for approval. No model call is made. Real git, PostgreSQL and object store."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.agents import migration
from aifp.agents.planner import run_plan
from aifp.core.db import tenant_transaction
from aifp.core.objectstore import LocalObjectStore
from aifp.gates.runner import GateRunner, SourceRun
from aifp.jobs.queue import Job
from aifp.jobs.worker import JobContext
from aifp.orchestrator.tick import tick
from aifp.sandbox.client import LocalProcessSandbox
from aifp.sandbox.service import SandboxService
from aifp.sources.service import IMPORT_JOB, source_import
from aifp.workspace.service import WorkspaceService
from tests.integration.conftest import OBJECT_ROOT, Users, owner_sql
from tests.integration.test_agent_runtime import workspace  # noqa: F401 - fixture
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures
    app_sessions,
    org_with_project,
)
from tests.integration.test_source_analysis import zipped

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures"


async def test_a_laravel_app_is_planned_for_fastapi_and_react(
    users: Users,
    db_urls: tuple[str, str],
    app_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
    workspace: WorkspaceService,  # noqa: F811
) -> None:
    users.app.state.workspace = workspace
    owner = db_urls[1]
    ctx = JobContext(
        app_sessions=app_sessions,
        services={
            "workspace": workspace,
            "object_store": LocalObjectStore(OBJECT_ROOT),
            # The local sandbox cannot install Composer packages: planning tries to record the
            # source's answers, finds it cannot, and keeps the static cases with the reason.
            "gates": GateRunner(app_sessions, SandboxService(app_sessions, LocalProcessSandbox())),
        },
    )
    user, project = await org_with_project(users, "migrate@plan.test")
    base = f"/api/v1/projects/{project}"

    # Nothing to migrate before the source is imported.
    early = await user.post(f"{base}/migrate", json={})
    assert early.status_code == 409, early.text

    data = zipped(FIXTURES / "laravel-mini", "laravel-mini-main")
    accepted = await user.post(
        f"{base}/repository/upload", files={"file": ("app.zip", data, "application/zip")}
    )
    payload = {"source_id": accepted.json()["id"], "project_id": str(project)}
    await source_import(Job(1, user.org_id, "ingestion", IMPORT_JOB, payload, 1, 3, 0), ctx)

    # What P6 does not build is refused, not half done.
    for body, field in (
        ({"target": {"backend": {"framework": "django"}}}, "target"),
        ({"scope": {"modules": ["post"]}}, "scope"),
    ):
        refused = await user.post(f"{base}/migrate", json=body)
        assert refused.status_code == 422, refused.text
        error = refused.json()["errors"][0]
        assert (error["type"], error["loc"][-1]) == ("unsupported", field)
    # A redesigned UI needs one of the layouts.
    for ui_body, field in (
        ({"preservation": "rewrite_ui"}, "preservation"),
        ({"ui": {"mode": "modernize"}}, "ui"),
        ({"ui": {"mode": "modernize", "layout": "glass"}}, "ui"),
    ):
        refused = await user.post(f"{base}/migrate", json=ui_body)
        assert refused.status_code == 422, refused.text
        error = refused.json()["errors"][0]
        assert (error["type"], error["loc"][-1]) == ("invalid_value", field), ui_body
    layouts = (await user.get("/api/v1/migration/ui-layouts")).json()["items"]
    assert [x["id"] for x in layouts] == ["sidebar", "topnav", "dashboard", "split"]

    request: dict[str, Any] = {
        "source": {"backend": {"framework": "laravel", "language": "php"}},
        "target": {"backend": {"framework": "fastapi", "language": "python"},
                   "frontend": {"framework": "react", "language": "typescript"}},
        "strategy": "complete",
        "preservation": "strict",
    }  # fmt: skip
    headers = {"Idempotency-Key": "migrate-1"}
    started = await user.post(f"{base}/migrate", json=request, headers=headers)
    assert started.status_code == 202, started.text
    body = started.json()
    assert (body["kind"], body["status"]) == ("migrate", "queued")
    again = await user.post(f"{base}/migrate", json=request, headers=headers)
    assert (again.json()["id"], again.json()["migration_job_id"]) == (
        body["id"],
        body["migration_job_id"],
    )
    run_id, run_no = UUID(body["id"]), body["run_no"]

    async def step() -> str:
        async with app_sessions() as s, tenant_transaction(s, user_id=None, org_id=user.org_id):
            return (await tick(s, run_id)).status

    async def plan_job() -> None:
        job = Job(1, user.org_id, "agents", "run_plan", {"run_id": str(run_id)}, 1, 5, 0)
        await run_plan(job, ctx)  # no LLM gateway: a migration is planned without a model

    assert await step() == "running"
    await plan_job()
    await step()

    # The plan: a task per module and its tests, the frontend, and an approval to wait for.
    run = (await user.get(f"{base}/runs/{run_id}")).json()
    assert run["status"] == "waiting_approval", run
    assert run["plan_version"] == 1
    planned = (await user.get(f"{base}/runs/{run_id}/plan")).json()
    keys = {t["key"] for t in planned["nodes"]}
    assert {"target-scaffold", "data-model", "auth", "migrate-post", "tests-post",
            "migrate-comment", "migrate-auth", "jobs", "backend-integrate",
            "frontend-scaffold", "screens-post", "frontend-integrate",
            "review-migrate-post"} <= keys  # fmt: skip
    [final] = [c for c in planned["checkpoints"] if c["name"] == "final"]
    assert {"requirements_coverage", "equivalence"} <= set(final["gates"])
    approvals = await owner_sql(
        owner,
        "SELECT kind, status FROM approvals WHERE run_id = :r",
        {"r": run_id},
    )
    assert [tuple(a) for a in approvals] == [("plan", "pending")]
    # No UI choice made: the source's pages are rebuilt as they are, from their templates.
    [shell] = await owner_sql(
        owner,
        "SELECT spec::text FROM execution_tasks WHERE run_id = :r AND task_key = 'ui-shell'",
        {"r": run_id},
    )
    assert "source/resources/views/layouts/app.blade.php" in shell[0]

    # Every element of the application is a confirmed requirement with its source.
    listed = (await user.get(f"{base}/requirements", params={"limit": 100})).json()["items"]
    assert len(listed) == 18  # 17 elements and the login screen (UI-auth-login)
    assert {r["req_status"] for r in listed} == {"confirmed"}
    store = next(r for r in listed if r["title"] == "Create a post (POST /api/posts)")
    assert store["source_refs"][0]["element"] == "EP-post-store"
    assert store["module_key"] == "post"
    claimed = {k for t in planned["nodes"] for k in t["requirement_keys"]}
    assert {r["req_key"] for r in listed} <= claimed

    # The migration job, and the AppModel it was planned from.
    [job] = (await user.get(f"{base}/migrations")).json()["items"]
    assert job["id"] == body["migration_job_id"]
    assert (job["stage"], job["modules_total"], job["source_stack"]["backend"]) == (
        "planning",
        3,
        "laravel@11",
    )
    assert job["mapping_summary"]["complete"] is True
    assert (job["preservation"], job["ui"]) == ("strict", {"mode": "same"})
    assert job["app_model_report_id"].startswith("ta_")
    model = (await user.get(f"{base}/migrations/{job['id']}/app-model")).json()
    assert len(model["endpoints"]) == 9

    # The golden cases the final equivalence gate will replay: stored, summarised on the job,
    # and committed for the tasks to read. Nothing has replayed them yet.
    assert job["equivalence_summary"]["status"] == "planned"
    assert job["equivalence_summary"]["golden"]["cases"] == 14
    assert job["equivalence_summary"]["golden"]["origin"] == "static"
    assert job["equivalence_summary"]["golden"]["recording"] == {
        "status": "not_recorded",
        "reason": "installing the source's dependencies needs the egress proxy",
    }
    [details] = await owner_sql(
        owner, "SELECT details->'equivalence' FROM approvals WHERE run_id = :r", {"r": run_id}
    )
    assert details[0]["recording"]["status"] == "not_recorded"  # the Inbox says so (15 §13)
    assert not list(workspace.worktrees_dir(user.org_id, project).glob("_record-*"))
    golden_cases = (await user.get(f"{base}/migrations/{job['id']}/golden-cases")).json()
    assert (len(golden_cases["items"]), golden_cases["replay"]) == (14, None)
    store_case = next(c for c in golden_cases["items"] if c["case_id"] == "GC-post-store-anonymous")
    assert (store_case["class"], store_case["expected"]["status"]) == ("critical", 401)
    assert store_case["verdict"] is None

    # The run branch: the application under source/, the migration's documents, main as it was.
    repo = workspace.repo_dir(user.org_id, project)
    _, run_tree, _ = await workspace.git(repo, "ls-tree", "--name-only", f"aif/run/{run_no}")
    assert {"source", "docs"} <= set(run_tree.split())
    assert "routes" not in run_tree.split()
    _, main_tree, _ = await workspace.git(repo, "ls-tree", "--name-only", "main")
    assert "routes" in main_tree.split()
    _, routes, _ = await workspace.git(repo, "show", f"aif/run/{run_no}:source/routes/api.php")
    assert "PostController" in routes
    _, slice_, _ = await workspace.git(
        repo, "show", f"aif/run/{run_no}:docs/migration/modules/post.json"
    )
    assert '"EP-post-store"' in slice_
    _, committed, _ = await workspace.git(
        repo, "show", f"aif/run/{run_no}:docs/migration/golden_cases.jsonl"
    )
    assert "GC-post-store-anonymous" in committed

    # A second delivery of the plan job changes nothing.
    await plan_job()
    after = (await user.get(f"{base}/requirements", params={"limit": 100})).json()["items"]
    assert len(after) == 18
    assert (await user.get(f"{base}/runs/{run_id}")).json()["plan_version"] == 1

    # The report as it stands (15 §12): a progress report, nothing replayed or stored yet.
    current = (await user.get(f"{base}/migrations/{job['id']}/report")).json()
    assert current["kind"] == "progress"
    assert current["body"]["summary"]["requirements"] == 18
    assert current["body"]["summary"]["impl_status"]["not_implemented"] == 18
    assert current["body"]["equivalence"]["status"] == "not_run"
    assert current["body"]["compatibility"]["summary"]["elements"] == 42  # 41 and the login screen
    assert "## 8. Limitations" in current["markdown"]
    assert current["stored"] == []

    # The final report the worker stores when the run completes: Markdown and JSON, once.
    store = LocalObjectStore(OBJECT_ROOT)
    assert await migration.store_report(app_sessions, store, user.org_id, UUID(job["id"]))
    assert await migration.store_report(app_sessions, store, user.org_id, UUID(job["id"])) is None
    stored = (await user.get(f"{base}/migrations/{job['id']}/report")).json()["stored"]
    assert sorted(r["format"] for r in stored) == ["json", "md"]
    markdown = next(r for r in stored if r["format"] == "md")
    download = await user.get(f"{base}/migrations/{job['id']}/reports/{markdown['id']}")
    assert download.status_code == 200, download.text
    assert download.headers["content-type"].startswith("text/markdown")
    assert download.text.startswith("# Migration report: Laravel to FastAPI + React")
    missing = await user.get(f"{base}/migrations/{job['id']}/reports/{run_id}")
    assert missing.status_code == 404


class ListsAnExtraRoute:
    """A gate runner whose source application registers one route the code reading did not
    find (a route made in a loop, say), and whose answers are not recorded."""

    async def run_source(self, **_: object) -> SourceRun:
        routes = [
            {"method": "GET|HEAD", "uri": "api/posts", "action": "PostController@index"},
            {"method": "POST", "uri": "api/reports/{kind}", "action": "ReportController@make"},
        ]
        return SourceRun(
            reason="not recorded in this test",
            routes=json.dumps(routes),
            tool="artisan route:list",
        )


async def test_a_route_the_analysis_missed_stops_planning(
    users: Users,
    db_urls: tuple[str, str],
    app_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
    workspace: WorkspaceService,  # noqa: F811
) -> None:
    """15 §5.2: every route the framework lists must map to an AppModel element; otherwise the
    migration would leave it out, so planning stops with the list."""
    users.app.state.workspace = workspace
    ctx = JobContext(
        app_sessions=app_sessions,
        services={
            "workspace": workspace,
            "object_store": LocalObjectStore(OBJECT_ROOT),
            "gates": ListsAnExtraRoute(),
        },
    )
    user, project = await org_with_project(users, "migrate@routes.test")
    base = f"/api/v1/projects/{project}"
    data = zipped(FIXTURES / "laravel-mini", "laravel-mini-main")
    accepted = await user.post(
        f"{base}/repository/upload", files={"file": ("app.zip", data, "application/zip")}
    )
    payload = {"source_id": accepted.json()["id"], "project_id": str(project)}
    await source_import(Job(1, user.org_id, "ingestion", IMPORT_JOB, payload, 1, 3, 0), ctx)
    request: dict[str, Any] = {
        "source": {"backend": {"framework": "laravel", "language": "php"}},
        "target": {"backend": {"framework": "fastapi", "language": "python"},
                   "frontend": {"framework": "react", "language": "typescript"}},
        "strategy": "complete",
    }  # fmt: skip
    started = await user.post(f"{base}/migrate", json=request)
    assert started.status_code == 202, started.text
    run_id = UUID(started.json()["id"])

    async def step() -> str:
        async with app_sessions() as s, tenant_transaction(s, user_id=None, org_id=user.org_id):
            return (await tick(s, run_id)).status

    assert await step() == "running"
    await run_plan(Job(1, user.org_id, "agents", "run_plan", {"run_id": str(run_id)}, 1, 5, 0), ctx)
    assert await step() == "failed"
    [error] = await owner_sql(
        db_urls[1], "SELECT error FROM migration_jobs WHERE run_id = :r", {"r": run_id}
    )
    [problem] = error[0]["problems"]
    assert "POST /api/reports/{kind}" in problem
    assert "the migration would leave them out" in problem
    # The analysis report keeps the check, with the route and what the code reading found.
    [report] = (await user.get(f"{base}/reports", params={"type": "source_analysis"})).json()[
        "items"
    ]
    content = (await user.get(f"{base}/reports/{report['id']}")).json()["content"]
    listing = content["introspection"]
    assert (listing["routes"], listing["covered"], listing["complete"]) == (2, 1, False)
    assert listing["missing"][0]["path"] == "/api/reports/{kind}"
    # No requirement was written for a plan that cannot be made.
    listed = (await user.get(f"{base}/requirements")).json()["items"]
    assert listed == []


async def test_a_modern_layout_redesigns_the_ui_with_the_backend_strict(
    users: Users,
    db_urls: tuple[str, str],
    app_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
    workspace: WorkspaceService,  # noqa: F811
) -> None:
    """The person chose the Dashboard layout: preservation is rewrite_ui (15 §4), the UI tasks
    are briefed with the layout instead of the source's look, and every page keeps its fields."""
    users.app.state.workspace = workspace
    ctx = JobContext(
        app_sessions=app_sessions,
        services={"workspace": workspace, "object_store": LocalObjectStore(OBJECT_ROOT)},
    )
    user, project = await org_with_project(users, "migrate@layout.test")
    base = f"/api/v1/projects/{project}"
    data = zipped(FIXTURES / "laravel-mini", "laravel-mini-main")
    accepted = await user.post(
        f"{base}/repository/upload", files={"file": ("app.zip", data, "application/zip")}
    )
    payload = {"source_id": accepted.json()["id"], "project_id": str(project)}
    await source_import(Job(1, user.org_id, "ingestion", IMPORT_JOB, payload, 1, 3, 0), ctx)
    started = await user.post(
        f"{base}/migrate", json={"ui": {"mode": "modernize", "layout": "dashboard"}}
    )
    assert started.status_code == 202, started.text
    run_id = UUID(started.json()["id"])
    async with app_sessions() as s, tenant_transaction(s, user_id=None, org_id=user.org_id):
        assert (await tick(s, run_id)).status == "running"
    await run_plan(Job(1, user.org_id, "agents", "run_plan", {"run_id": str(run_id)}, 1, 5, 0), ctx)
    async with app_sessions() as s, tenant_transaction(s, user_id=None, org_id=user.org_id):
        assert (await tick(s, run_id)).status == "waiting_approval"
    [job] = (await user.get(f"{base}/migrations")).json()["items"]
    assert (job["preservation"], job["ui"]) == (
        "rewrite_ui",
        {"mode": "modernize", "layout": "dashboard"},
    )
    specs = dict(
        await owner_sql(
            db_urls[1],
            "SELECT task_key, spec::text FROM execution_tasks WHERE run_id = :r "
            "AND task_key IN ('ui-shell', 'screens-auth', 'screens-post')",
            {"r": run_id},
        )
    )
    assert "Dashboard layout the person chose" in specs["ui-shell"]
    assert "a row of tiles" in specs["ui-shell"]
    assert "source/resources/views/layouts/app.blade.php" not in specs["ui-shell"]
    assert "Lay the pages out in the Dashboard layout" in specs["screens-post"]
    # The login page is redesigned but keeps its fields and actions.
    assert "keep their fields and actions: Log in" in specs["screens-auth"]


async def test_an_incremental_migration_moves_one_module_at_a_time(
    users: Users,
    db_urls: tuple[str, str],
    app_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
    workspace: WorkspaceService,  # noqa: F811
) -> None:
    """``strategy: incremental`` (15 §10): the routing layer and runbook are committed with the
    plan, the modules are chained in cut-over order, and each has a checkpoint that replays its
    recorded answers before the next one starts."""
    users.app.state.workspace = workspace
    ctx = JobContext(
        app_sessions=app_sessions,
        services={"workspace": workspace, "object_store": LocalObjectStore(OBJECT_ROOT)},
    )
    user, project = await org_with_project(users, "migrate@incremental.test")
    base = f"/api/v1/projects/{project}"
    data = zipped(FIXTURES / "laravel-mini", "laravel-mini-main")
    accepted = await user.post(
        f"{base}/repository/upload", files={"file": ("app.zip", data, "application/zip")}
    )
    payload = {"source_id": accepted.json()["id"], "project_id": str(project)}
    await source_import(Job(1, user.org_id, "ingestion", IMPORT_JOB, payload, 1, 3, 0), ctx)
    started = await user.post(f"{base}/migrate", json={"strategy": "incremental"})
    assert started.status_code == 202, started.text
    run_id, run_no = UUID(started.json()["id"]), started.json()["run_no"]
    async with app_sessions() as s, tenant_transaction(s, user_id=None, org_id=user.org_id):
        assert (await tick(s, run_id)).status == "running"
    await run_plan(Job(1, user.org_id, "agents", "run_plan", {"run_id": str(run_id)}, 1, 5, 0), ctx)
    async with app_sessions() as s, tenant_transaction(s, user_id=None, org_id=user.org_id):
        assert (await tick(s, run_id)).status == "waiting_approval"

    [job] = (await user.get(f"{base}/migrations")).json()["items"]
    assert job["strategy"] == "incremental"
    order = job["mapping_summary"]["cutover"]["order"]
    assert [(e["order"], e["key"], e["checkpoint"]) for e in order] == [
        (1, "comment", "cutover-comment"), (2, "post", "cutover-post"), (3, "auth", "cutover-auth")
    ]  # fmt: skip
    assert order[-1]["reason"].startswith("sign-in")

    planned = (await user.get(f"{base}/runs/{run_id}/plan")).json()
    checkpoints = {c["name"]: c for c in planned["checkpoints"]}
    assert list(checkpoints) == ["cutover-comment", "cutover-post", "cutover-auth", "final"]
    assert checkpoints["cutover-post"]["gates"] == [
        "compile", "unit_tests", "backend_start", "equivalence"]  # fmt: skip
    nodes = {t["key"]: t for t in planned["nodes"]}
    depends = dict(
        await owner_sql(
            db_urls[1],
            "SELECT t.task_key, array_agg(d.task_key) FROM execution_tasks t "
            "JOIN task_dependencies e ON e.task_id = t.id "
            "JOIN execution_tasks d ON d.id = e.depends_on_task_id "
            "WHERE t.run_id = :r AND t.task_key IN ('migrate-post', 'migrate-auth') "
            "GROUP BY t.task_key",
            {"r": run_id},
        )
    )
    assert "tests-comment" in depends["migrate-post"]
    assert "tests-post" in depends["migrate-auth"]
    assert "migrate-comment" in nodes

    # The routing layer travels with the code: everything on the source until a module moves.
    repo = workspace.repo_dir(user.org_id, project)
    _, listing, _ = await workspace.git(
        repo, "ls-tree", "--name-only", f"aif/run/{run_no}", "docs/migration/routing/"
    )
    assert sorted(listing.split()) == [
        "docs/migration/routing/CUTOVER_RUNBOOK.md",
        "docs/migration/routing/nginx.conf",
        "docs/migration/routing/routes.json",
    ]
    _, table, _ = await workspace.git(
        repo, "show", f"aif/run/{run_no}:docs/migration/routing/routes.json"
    )
    assert {m["upstream"] for m in json.loads(table)["modules"]} == {"source"}
    [scaffold] = await owner_sql(
        db_urls[1],
        "SELECT spec::text FROM execution_tasks WHERE run_id = :r AND task_key = 'target-scaffold'",
        {"r": run_id},
    )
    assert "This is an incremental migration" in scaffold[0]


PNG = bytes([0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A]) + b"the login page"
HEADER = {
    "tag": "header",
    "text": "Mini Blog",
    "rect": [0, 0, 1280, 42],
    "style": {
        "color": "rgb(255, 255, 255)",
        "background": "rgb(44, 62, 80)",
        "font": "Georgia, serif",
        "size": "16px",
        "weight": "400",
        "radius": "0px",
    },
}


class PhotographsThePages:
    """A gate runner whose source session photographs and measures the pages asked for (P6 UI
    slice 3); nothing is recorded."""

    async def run_source(self, *, pages: list[dict[str, str]] | None = None, **_: Any) -> SourceRun:
        shots: list[dict[str, Any]] = [
            {"key": p["key"], "path": p["path"], "status": 200, "title": "Log in",
             "error": None, "console_errors": [], "png": PNG, "outline": [HEADER]}
            for p in pages or []
        ]  # fmt: skip
        seeded = [
            {"table": "users", "columns": ["id", "email", "password"], "key": ["id"], "total": 1,
             "rows": [{"id": 1, "email": "admin@example.test", "password": "$2y$12$x"}],
             "truncated": False},
            {"table": "posts", "columns": ["id", "slug"], "key": ["id"], "total": 1,
             "rows": [{"id": 1, "slug": "hello"}], "truncated": False},
        ]  # fmt: skip
        return SourceRun(reason="not recorded in this test", shots=shots, snapshot=seeded)


async def test_the_sources_pages_go_to_the_ui_tasks(
    users: Users,
    db_urls: tuple[str, str],
    app_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
    workspace: WorkspaceService,  # noqa: F811
) -> None:
    """P6 UI slice 3: planning photographs and measures the source's pages, commits them under
    docs/migration/screens/ on the run branch, and briefs the UI tasks with them. P6 slice 8: the
    source's seed data, read back in the same session, is kept as a run artifact (never committed)
    and summarised in the report."""
    users.app.state.workspace = workspace
    ctx = JobContext(
        app_sessions=app_sessions,
        services={
            "workspace": workspace,
            "object_store": LocalObjectStore(OBJECT_ROOT),
            "gates": PhotographsThePages(),
        },
    )
    user, project = await org_with_project(users, "migrate@screens.test")
    base = f"/api/v1/projects/{project}"
    data = zipped(FIXTURES / "laravel-mini", "laravel-mini-main")
    accepted = await user.post(
        f"{base}/repository/upload", files={"file": ("app.zip", data, "application/zip")}
    )
    payload = {"source_id": accepted.json()["id"], "project_id": str(project)}
    await source_import(Job(1, user.org_id, "ingestion", IMPORT_JOB, payload, 1, 3, 0), ctx)
    started = await user.post(f"{base}/migrate", json={})
    assert started.status_code == 202, started.text
    run_id, run_no = UUID(started.json()["id"]), started.json()["run_no"]
    async with app_sessions() as s, tenant_transaction(s, user_id=None, org_id=user.org_id):
        assert (await tick(s, run_id)).status == "running"
    await run_plan(Job(1, user.org_id, "agents", "run_plan", {"run_id": str(run_id)}, 1, 5, 0), ctx)
    tree = workspace.run_worktree(user.org_id, project, run_no)
    screens = tree / "docs" / "migration" / "screens"
    assert (screens / "UI-auth-login.png").read_bytes() == PNG
    measured = json.loads((screens / "UI-auth-login.json").read_text(encoding="utf-8"))
    assert (measured["path"], measured["status"], measured["outline"]) == ("/login", 200, [HEADER])
    specs = dict(
        await owner_sql(
            db_urls[1],
            "SELECT task_key, spec::text FROM execution_tasks WHERE run_id = :r "
            "AND task_key IN ('ui-shell', 'screens-auth')",
            {"r": run_id},
        )
    )
    assert "header 42 px tall across the top, background #2c3e50" in specs["ui-shell"]
    assert "docs/migration/screens/UI-auth-login.png" in specs["screens-auth"]
    [(meta_text, inline)] = await owner_sql(
        db_urls[1],
        "SELECT metadata::text, inline_content FROM task_artifacts WHERE run_id = :r "
        "AND type = 'other' AND name = 'source-snapshot.json'",
        {"r": run_id},
    )
    meta = json.loads(meta_text)
    assert (meta["status"], meta["rows"], meta["row_counts"]) == (
        "captured",
        2,
        {"users": 1, "posts": 1},
    )
    assert [t["table"] for t in json.loads(inline)] == ["users", "posts"]
    assert not list(tree.rglob("source-snapshot*"))  # the rows stay on the platform
    [job] = (await user.get(f"{base}/migrations")).json()["items"]
    report = (await user.get(f"{base}/migrations/{job['id']}/report")).json()
    assert report["body"]["database"]["seed"] == meta
    assert f"captured as `{meta['snapshot_id']}`: 2 tables, 2 rows" in report["markdown"]
    assert "$2y$12$x" not in report["markdown"]
