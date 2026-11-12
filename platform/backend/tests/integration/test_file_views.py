"""Files, search, diffs and commits through the API (13 §2.15), read from a repository a
scripted agent wrote to. No real model is called.

The same requests run in both deployments: the api reading the workspaces itself, and the api
asking a worker (a real ``Worker`` on the real queue) because it has no workspace volume."""

from __future__ import annotations

import asyncio
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.agents.runtime import Outcome
from aifp.jobs.worker import JobContext, Worker, WorkerConfig
from aifp.workspace.remote import HANDLERS, WorkerReads
from tests.integration.conftest import Users, owner_sql
from tests.integration.test_agent_runtime import (  # noqa: F401 - fixtures
    World,
    plan,
    task,
    workspace,
    world,
)
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures used by `world`
    app_sessions,
    system_sessions,
)
from tests.integration.test_followups import report
from tests.integration.test_run_views import API, base, member, owner


@pytest.mark.parametrize("access", ["local", "worker"])
async def test_the_repository_is_readable_through_the_file_endpoints(
    world: World,  # noqa: F811
    users: Users,
    app_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
    system_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
    access: str,
) -> None:
    w = world
    worker: Worker | None = None
    if access == "local":
        # The api reads the same workspaces as the worker (local development topology).
        users.app.state.workspace = w.executor.workspace
    else:
        # The api has no workspace: a worker with the volume answers its requests.
        users.app.state.workspace = None
        users.app.state.workspace_reads = WorkerReads(app_sessions, timeout_s=30)
        worker = Worker(
            handlers=HANDLERS,
            system_sessions=system_sessions,
            context=JobContext(
                app_sessions=app_sessions, services={"workspace": w.executor.workspace}
            ),
            config=WorkerConfig(concurrency=4, lease_s=60, heartbeat_s=10, poll_interval_s=0.05),
        )
    pump = asyncio.create_task(worker.run()) if worker else None
    try:
        await _read_everything(w, users)
    finally:
        if worker and pump:
            worker.stop()
            await asyncio.wait_for(pump, timeout=60)
    if access == "worker":
        # Every answer was collected, and no request is left behind.
        assert await owner_sql(w.owner_url, "SELECT count(*) FROM workspace_reads") == [(0,)]
        jobs = await owner_sql(
            w.owner_url,
            "SELECT DISTINCT status FROM jobs WHERE job_type = 'workspace_read'",
        )
        assert jobs == [("succeeded",)]
        # Without a worker the api says so, and withdraws its request.
        users.app.state.workspace_reads = WorkerReads(app_sessions, timeout_s=0.5)
        unanswered = await owner(w).get(f"{base(w)}/files", params={"ref": "run:1"})
        assert unanswered.status_code == 503, unanswered.text
        assert await owner_sql(w.owner_url, "SELECT count(*) FROM workspace_reads") == [(0,)]


async def _read_everything(w: World, users: Users) -> None:
    files = f"{base(w)}/files"
    assert (await owner(w).get(files)).status_code == 404  # no repository yet

    await plan(w, task("api", owned_paths=["app/api.py"]), task("docs", owned_paths=["docs/**"]))
    api = await w.task("api")
    w.provider.turns = [
        [("fs.write_new", {"path": "app/api.py", "content": API})],
        [report("The API module.", ["app/api.py"])],
    ]
    assert await w.execute("api") is Outcome.REPORTED
    await w.tick()

    viewer = await member(w, users, "viewer@files.test", "viewer")
    run = {"ref": "run:1"}
    root = await viewer.get(files, params=run)
    assert root.status_code == 200, root.text
    tree = root.json()
    assert (tree["ref"], tree["path"], tree["truncated"]) == ("run:1", "", False)
    assert len(tree["commit_sha"]) == 40
    assert {"path": "app", "type": "dir", "size": None, "language": None} in tree["entries"]

    inside = (await viewer.get(files, params={**run, "path": "app/"})).json()
    [entry] = [e for e in inside["entries"] if e["path"] == "app/api.py"]
    assert (entry["type"], entry["language"], entry["size"]) == ("file", "python", len(API))
    by_sha = (await viewer.get(files, params={"ref": tree["commit_sha"], "depth": 3})).json()
    assert any(e["path"] == "app/api.py" for e in by_sha["entries"])

    content = await viewer.get(f"{files}/content", params={**run, "path": "app/api.py"})
    assert content.status_code == 200, content.text
    body = content.json()
    assert (body["content"], body["binary"], body["truncated"]) == (API, False, False)
    assert content.headers["etag"] == f'"{body["blob_sha"]}"'
    raw = await viewer.get(f"{files}/raw", params={**run, "path": "app/api.py"})
    assert raw.content == API.encode()
    assert raw.headers["content-disposition"].startswith("attachment;")
    assert raw.headers["content-security-policy"] == "sandbox"
    assert raw.headers["x-content-type-options"] == "nosniff"

    found = (await viewer.get(f"{files}/search", params={**run, "q": "items"})).json()
    assert found["mode"] == "text"
    hit = found["items"][0]
    assert (hit["path"], hit["line"]) == ("app/api.py", 1)
    assert "ITEMS" in hit["preview"]
    by_path = (
        await viewer.get(f"{files}/search", params={**run, "q": "API", "mode": "path"})
    ).json()
    assert [h["path"] for h in by_path["items"]] == ["app/api.py"]
    nothing = (await viewer.get(f"{files}/search", params={**run, "q": "zzzz-nowhere"})).json()
    assert (nothing["items"], nothing["truncated"]) == ([], False)

    history = (await viewer.get(f"{base(w)}/commits", params=run)).json()
    newest = history["items"][0]
    assert (newest["author_kind"], newest["task_id"]) == ("agent", str(api.id))
    assert newest["agent_execution_id"] is not None
    assert newest["message"].startswith("[backend_dev]")
    only = (await viewer.get(f"{base(w)}/commits", params={**run, "path": "app/api.py"})).json()
    assert [c["sha"] for c in only["items"]] == [newest["sha"]]

    first = history["items"][-1]["sha"]  # the repository's first commit
    diff = await viewer.get(f"{files}/diff", params={"from": first, "to": "run:1"})
    assert diff.status_code == 200, diff.text
    compared = diff.json()
    assert compared["from"] == {"ref": first, "commit_sha": first}
    assert compared["to"]["ref"] == "run:1"
    changed = {f["path"]: f for f in compared["files"]}
    assert changed["app/api.py"]["status"] == "added"
    assert changed["app/api.py"]["hunks"][0]["lines"][0] == {
        "op": "+",
        "text": "ITEMS: list[str] = []",
    }
    unified = (
        await viewer.get(
            f"{files}/diff",
            params={"from": first, "to": "run:1", "format": "unified", "path": "app/api.py"},
        )
    ).json()
    assert unified["files"] == []
    assert "+ITEMS: list[str] = []" in unified["patch"]

    status = (await viewer.get(f"{files}/status", params=run)).json()
    assert (status["base_ref"], status["base_commit_sha"]) == (None, None)  # no checkpoint yet
    assert {"path": "app/api.py", "status": "added"} in status["items"]
    # ``empty`` compares with nothing, for a project with no earlier checkpoint.
    whole = (await viewer.get(f"{files}/diff", params={"from": "empty", "to": "run:1"})).json()
    assert whole["from"]["ref"] == "empty"
    assert {f["path"]: f["status"] for f in whole["files"]}["app/api.py"] == "added"
    from_nothing = (await viewer.get(f"{files}/status", params={**run, "base": "empty"})).json()
    assert from_nothing["base_ref"] == "empty"
    assert {"path": "app/api.py", "status": "added"} in from_nothing["items"]
    assert (await viewer.get(files, params={"ref": "empty"})).status_code == 404
    since = (await viewer.get(f"{files}/status", params={**run, "base": first})).json()
    assert since["base_commit_sha"] == first
    assert {"path": "app/api.py", "status": "added"} in since["items"]

    # What is not there is 404; what is not a repository path is 422.
    for params in (
        {"ref": "run:9"},
        {"ref": "v7"},
        {"ref": "nonsense"},
        {"ref": "f" * 40},
        {**run, "path": "nope"},
    ):
        assert (await viewer.get(files, params=params)).status_code == 404, params
    missing = await viewer.get(f"{files}/content", params={**run, "path": "app/nope.py"})
    assert missing.status_code == 404
    for path in ("../secrets", "/etc/passwd", ".git/config", "app/../../x"):
        escaped = await viewer.get(f"{files}/content", params={**run, "path": path})
        assert escaped.status_code == 422, path

    stranger = await users.register("stranger@files.test", "Elsewhere")
    for path in ("/files", "/files/content?path=app/api.py", "/commits", "/files/status"):
        assert (await stranger.get(f"{base(w)}{path}")).status_code == 404
    assert (await stranger.get(f"/api/v1/projects/{uuid4()}/files")).status_code == 404
