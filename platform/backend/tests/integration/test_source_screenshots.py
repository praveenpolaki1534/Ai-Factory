"""Screenshots of the imported application's pages (P6 UI slice 2): the source analysis asks
the source's session for the pages a browser can open, stores each picture, lists them in its
report, and the API serves them to the project's members only. The browser itself runs in the
docker test (``test_gates_on_runner.py``); here a stand-in returns its result. Real git,
PostgreSQL and object store; no model call."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.agents.analysis import run_analyze
from aifp.core.db import tenant_transaction
from aifp.core.objectstore import LocalObjectStore
from aifp.gates.runner import SourceRun
from aifp.jobs.queue import Job
from aifp.jobs.worker import JobContext
from aifp.orchestrator.service import ANALYZE_JOB
from aifp.orchestrator.tick import tick
from aifp.sources.service import IMPORT_JOB, source_import
from aifp.workspace.service import WorkspaceService
from tests.integration.conftest import OBJECT_ROOT, Users
from tests.integration.test_agent_runtime import workspace  # noqa: F401 - fixture
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures
    app_sessions,
    gateway,
    org_with_project,
    verify_all,
)
from tests.integration.test_registry import seed
from tests.integration.test_source_analysis import zipped
from tests.integration.test_usage_analytics import JsonAnswer

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures"
PNG = bytes([0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A]) + b"a login page"


class PhotographsTheSource:
    """A gate runner whose source session lists the routes and photographs the pages asked for."""

    def __init__(self) -> None:
        self.pages: list[dict[str, str]] | None = None

    async def run_source(self, *, pages: list[dict[str, str]] | None = None, **_: Any) -> SourceRun:
        self.pages = pages
        shots: list[dict[str, Any]] = [
            {"key": p["key"], "path": p["path"], "status": 200, "title": "Log in", "error": None,
             "console_errors": [], "png": PNG}
            for p in pages or []
        ]  # fmt: skip
        routes = [{"method": "GET|HEAD", "uri": "login", "action": "AuthController@showLogin"}]
        return SourceRun(routes=json.dumps(routes), tool="artisan route:list", shots=shots)


async def test_the_analysis_photographs_the_sources_pages(
    users: Users,
    system_url: str,
    db_urls: tuple[str, str],
    app_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
    workspace: WorkspaceService,  # noqa: F811
) -> None:
    await seed(system_url)
    await verify_all(db_urls[1])
    users.app.state.workspace = workspace
    gates = PhotographsTheSource()
    context = JobContext(
        app_sessions=app_sessions,
        services={
            "workspace": workspace,
            "object_store": LocalObjectStore(OBJECT_ROOT),
            "llm_gateway": gateway(app_sessions, {"claude-haiku-5-5": JsonAnswer()}),
            "gates": gates,
        },
    )
    user, project = await org_with_project(users, "shots@sources.test")
    base = f"/api/v1/projects/{project}"
    data = zipped(FIXTURES / "laravel-mini", "laravel-mini-main")
    accepted = await user.post(
        f"{base}/repository/upload", files={"file": ("app.zip", data, "application/zip")}
    )
    payload = {"source_id": accepted.json()["id"], "project_id": str(project)}
    await source_import(Job(1, user.org_id, "ingestion", IMPORT_JOB, payload, 1, 3, 0), context)
    started = await user.post(f"{base}/analyze", json={"include_repository": True})
    run_id = UUID(started.json()["id"])
    async with app_sessions() as s, tenant_transaction(s, user_id=None, org_id=user.org_id):
        assert (await tick(s, run_id)).status == "running"
    await run_analyze(Job(7, user.org_id, "agents", ANALYZE_JOB, {"run_id": str(run_id)}, 1, 5, 0),
                      context)  # fmt: skip
    async with app_sessions() as s, tenant_transaction(s, user_id=None, org_id=user.org_id):
        await tick(s, run_id)
    run = (await user.get(f"{base}/runs/{run_id}")).json()
    assert run["status"] == "completed", run["summary"]
    # The pages a browser can open as they are: laravel-mini's login page.
    assert gates.pages == [{"key": "UI-auth-login", "path": "/login"}]
    assert run["summary"]["analysis"]["repository"]["screenshots"] == {
        "status": "taken",
        "taken": 1,
    }

    [report] = (await user.get(f"{base}/reports", params={"type": "source_analysis"})).json()[
        "items"
    ]
    content = (await user.get(f"{base}/reports/{report['id']}")).json()["content"]
    [page] = content["screenshots"]["pages"]
    assert (page["key"], page["path"], page["status"], page["title"]) == (
        "UI-auth-login", "/login", 200, "Log in",
    )  # fmt: skip
    picture = await user.get(f"{base}/screenshots/ta_{page['artifact_id']}")
    assert picture.status_code == 200
    assert picture.headers["content-type"] == "image/png"
    assert picture.content == PNG
    # Only screenshots, only this project's, only for its members.
    assert (await user.get(f"{base}/screenshots/{report['id']}")).status_code == 404
    assert (await user.get(f"{base}/screenshots/not-an-id")).status_code == 404
    stranger, other = await org_with_project(users, "stranger@sources.test")
    assert (
        await stranger.get(f"/api/v1/projects/{other}/screenshots/ta_{page['artifact_id']}")
    ).status_code == 404
    assert (await stranger.get(f"{base}/screenshots/ta_{page['artifact_id']}")).status_code in {
        403,
        404,
    }
