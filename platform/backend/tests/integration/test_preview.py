"""Preview sessions (13 §2.18, 08 Part D): the project's checkpoint is checked out, its server
is started in a preview sandbox and answers, a restart replaces it, a stop ends it, and an
application that does not start is reported with the end of its output.

Real git, PostgreSQL and a real server process (the local development sandbox). Reaching the
application through the preview gateway is not part of this."""

from __future__ import annotations

import io
import zipfile
from typing import Any
from uuid import UUID

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.core.objectstore import LocalObjectStore
from aifp.jobs.queue import Job
from aifp.jobs.worker import JobContext
from aifp.preview.service import HANDLERS, PreviewManager
from aifp.sandbox.client import LocalProcessSandbox
from aifp.sandbox.service import SandboxService
from aifp.sources.service import IMPORT_JOB, source_import
from aifp.workspace.service import WorkspaceService
from tests.integration.conftest import OBJECT_ROOT, ApiUser, Users, owner_sql
from tests.integration.test_agent_runtime import workspace  # noqa: F401 - fixture
from tests.integration.test_budget_gateway import app_sessions  # noqa: F401 - fixture
from tests.integration.test_gates_runtime import APP

BROKEN = "raise RuntimeError('the application cannot start: missing SETTING')\n"


def archive(entries: dict[str, str]) -> bytes:
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as bundle:
        for name, content in entries.items():
            bundle.writestr(name, content)
    return data.getvalue()


class Harness:
    """A project whose code came from a ZIP, and the worker's preview jobs run in-process."""

    def __init__(
        self,
        user: ApiUser,
        project: str,
        sessions: async_sessionmaker[AsyncSession],
        ws: WorkspaceService,
        owner_url: str,
    ) -> None:
        self.user = user
        self.project = project
        self.base = f"/api/v1/projects/{project}"
        self.owner_url = owner_url
        self.ws = ws
        manager = PreviewManager(
            sessions=sessions,
            sandboxes=SandboxService(sessions, LocalProcessSandbox()),
            workspace=ws,
            probe_timeout_s=60,
        )
        self.manager = manager
        self.ctx = JobContext(
            app_sessions=sessions,
            services={
                "workspace": ws,
                "object_store": LocalObjectStore(OBJECT_ROOT),
                "previews": manager,
            },
        )

    async def import_zip(self, entries: dict[str, str]) -> None:
        sent = await self.user.post(
            f"{self.base}/repository/upload",
            files={"file": ("app.zip", archive(entries), "application/zip")},
        )
        assert sent.status_code == 202, sent.text
        payload = {"source_id": sent.json()["id"], "project_id": self.project}
        await source_import(
            Job(1, self.user.org_id, "ingestion", IMPORT_JOB, payload, 1, 3, 0), self.ctx
        )

    async def pump(self) -> list[str]:
        """Run the queued preview jobs, oldest first, as the worker would."""
        rows = await owner_sql(
            self.owner_url,
            "UPDATE jobs SET status = 'succeeded', finished_at = now() WHERE status = 'queued' "
            "AND job_type LIKE 'preview_%' RETURNING id, job_type, payload",
        )
        ran: list[str] = []
        for job_id, job_type, payload in sorted(rows):
            job = Job(job_id, self.user.org_id, "sandbox", job_type, payload, 1, 1, 0)
            await HANDLERS[job_type](job, self.ctx)
            ran.append(job_type)
        return ran

    async def state(self) -> dict[str, Any]:
        answer = await self.user.get(f"{self.base}/preview")
        assert answer.status_code == 200, answer.text
        body: dict[str, Any] = answer.json()
        return body


@pytest.fixture
async def harness(
    users: Users,
    db_urls: tuple[str, str],
    app_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
    workspace: WorkspaceService,  # noqa: F811
) -> Harness:
    user = await users.register("previewer@preview.test", "Preview Co")
    created = await user.post("/api/v1/projects", json={"name": "Shop", "mode": "build"})
    return Harness(user, created.json()["id"], app_sessions, workspace, db_urls[1])


async def answers(port: int, path: str = "/health") -> int | None:
    try:
        async with httpx.AsyncClient(timeout=3) as client:
            return (await client.get(f"http://127.0.0.1:{port}{path}")).status_code
    except httpx.HTTPError:
        return None


async def test_a_preview_starts_answers_restarts_and_stops(harness: Harness, users: Users) -> None:
    h = harness
    assert await h.state() == {
        "preview_id": None,
        "status": None,
        "commit_sha": None,
        "stop_reason": None,
        "error": None,
        "expires_at": None,
        "created_at": None,
        "sandbox": None,
        "sessions": [],
    }
    early = await h.user.post(f"{h.base}/preview/start", json={"ref": "head", "services": None})
    assert early.status_code == 409, early.text  # nothing to preview yet
    await h.import_zip({"app/__init__.py": "", "app/main.py": APP, "requirements.txt": "fastapi\n"})

    started = await h.user.post(f"{h.base}/preview/start", json={"ref": "head", "services": None})
    assert started.status_code == 202, started.text
    body = started.json()
    assert (body["status"], body["sessions"]) == ("starting", [])
    assert body["sandbox"] == {"id": None, "status": "provisioning", "image": None}
    assert len(body["preview_id"]) == 26
    again = await h.user.post(f"{h.base}/preview/start")
    assert again.json()["preview_id"] == body["preview_id"]  # the same preview, not a second one

    # --- the worker checks the code out and starts the server
    assert await h.pump() == ["preview_start"]
    ready = await h.state()
    assert (ready["status"], ready["error"]) == ("ready", None)
    [backend] = ready["sessions"]
    assert backend["id"] == f"{body['preview_id']}--backend"
    assert (backend["service_name"], backend["status"], backend["url"]) == (
        "backend",
        "ready",
        None,
    )
    port = backend["container_port"]
    assert await answers(port) == 200  # the application really runs
    assert ready["sandbox"]["status"] == "ready"
    tree = h.ws.preview_worktree(h.user.org_id, UUID(h.project))
    assert (tree / "app" / "main.py").read_text(encoding="utf-8") == APP
    [sandbox] = (await h.user.get(f"{h.base}/sandboxes", params={"kind": "preview"})).json()[
        "items"
    ]
    execs = (await h.user.get(f"{h.base}/sandboxes/{sandbox['id']}/execs")).json()["items"]
    assert [(e["origin"], e["status"]) for e in execs] == [("preview", "running")]

    # --- a restart replaces the server
    restart = await h.user.post(f"{h.base}/preview/restart", json={"service": "backend"})
    assert (restart.status_code, restart.json()["status"]) == (202, "starting")
    assert await h.pump() == ["preview_restart"]
    after = await h.state()
    [backend] = after["sessions"]
    assert (after["status"], backend["status"]) == ("ready", "ready")
    assert await answers(backend["container_port"]) == 200
    assert backend["container_port"] != port
    assert await answers(port) is None  # the old server is gone
    unknown = await h.user.post(f"{h.base}/preview/restart", json={"service": "frontend"})
    assert (unknown.status_code, unknown.json()["code"]) == (409, "preview_not_running")

    # --- who may do what
    stranger = await users.register("stranger@preview.test", "Elsewhere")
    for method, path in (("get", ""), ("post", "/start"), ("post", "/stop"), ("post", "/restart")):
        call = getattr(stranger, method)
        assert (await call(f"{h.base}/preview{path}")).status_code == 404, path

    # --- a stop ends the server, the sandbox and the worktree
    stopped = await h.user.post(f"{h.base}/preview/stop")
    assert (stopped.status_code, stopped.json()["status"]) == (202, "stopped")
    assert stopped.json()["stop_reason"] == "user"
    assert await h.pump() == ["preview_stop"]
    assert await answers(backend["container_port"]) is None
    final = await h.state()
    assert [s["status"] for s in final["sessions"]] == ["stopped"]
    assert not tree.exists()
    ended = (await h.user.get(f"{h.base}/sandboxes/{sandbox['id']}/execs")).json()["items"]
    assert {e["status"] for e in ended} == {"killed"}
    assert (await h.user.post(f"{h.base}/preview/stop")).json()["status"] == "stopped"  # no-op
    nothing = await h.user.post(f"{h.base}/preview/restart")
    assert nothing.status_code == 409
    events = await owner_sql(
        h.owner_url,
        "SELECT type FROM run_events WHERE project_id = :p AND type LIKE 'preview.%' ORDER BY id",
        {"p": UUID(h.project)},
    )
    assert [e[0] for e in events] == [
        "preview.starting",
        "preview.ready",
        "preview.starting",
        "preview.ready",
        "preview.stopped",
    ]


async def test_an_application_that_does_not_start_is_reported(harness: Harness) -> None:
    h = harness
    await h.import_zip(
        {"app/__init__.py": "", "app/main.py": BROKEN, "requirements.txt": "fastapi\n"}
    )
    assert (await h.user.post(f"{h.base}/preview/start")).status_code == 202
    assert await h.pump() == ["preview_start"]
    failed = await h.state()
    assert (failed["status"], failed["error"]) == ("error", "The backend did not start")
    [backend] = failed["sessions"]
    assert backend["status"] == "error"
    assert "missing SETTING" in backend["error"]  # the end of the server's output

    # Starting again replaces the failed preview with a new one.
    retry = await h.user.post(f"{h.base}/preview/start")
    assert retry.status_code == 202, retry.text
    assert retry.json()["preview_id"] != failed["preview_id"]
    assert sorted(await h.pump()) == ["preview_start", "preview_stop"]
    rows = await owner_sql(
        h.owner_url,
        "SELECT status, stop_reason FROM preview_sessions WHERE project_id = :p "
        "ORDER BY created_at",
        {"p": UUID(h.project)},
    )
    assert [tuple(r) for r in rows] == [("stopped", "error"), ("error", None)]
