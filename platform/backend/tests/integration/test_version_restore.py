"""Manual checkpoints and restore through the API (13 §2.16, 08 §A15.5, E9.4, P9 slice 1): refused
while a run is active and to the wrong roles; a checkpoint tags ``main``; a restore keeps the
current state as a ``pre_restore`` checkpoint, then adds a new commit with the old version's
files, authored by the person, that becomes the current version; history is kept; a run started
before the worker gets to the job makes it fail with the reason. Real PostgreSQL and git."""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID, uuid4

import pytest

from aifp.context import memory
from aifp.context.memory import MemoryKind
from aifp.core.db import tenant_transaction
from aifp.jobs.queue import Job
from aifp.jobs.worker import JobContext, PermanentJobError
from aifp.orchestrator import service, versions
from aifp.workspace.service import WorkspaceService
from tests.integration.conftest import Users, owner_sql
from tests.integration.test_agent_runtime import (  # noqa: F401 - fixtures
    World,
    workspace,
    world,
)
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures used by `world`
    app_sessions,
    system_sessions,
)
from tests.integration.test_run_views import base, member, owner


async def commit(ws: WorkspaceService, w: World, files: dict[str, str | None], msg: str) -> str:
    """A commit on ``main``, as a completed run leaves it (``None`` deletes the file)."""
    repo = await ws.ensure_repo(w.org, w.project)
    for path, content in files.items():
        target = repo / path
        if content is None:
            target.unlink()
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
    await ws.git(repo, "add", "--all")
    await ws.git(repo, "commit", "--quiet", "-m", msg, author="integrator")
    head = await ws.rev_parse(repo, "main")
    assert head is not None
    return head


async def run_jobs(w: World, ws: WorkspaceService, job_type: str) -> None:
    """Run the queued jobs of ``job_type`` as the worker would, then mark them done."""
    rows = await owner_sql(
        w.owner_url,
        "SELECT id, queue, payload, max_attempts FROM jobs WHERE job_type = :t "
        "AND status = 'queued' ORDER BY id",
        {"t": job_type},
    )
    assert rows, f"no {job_type} job queued"
    ctx = JobContext(app_sessions=w.sessions, services={"workspace": ws})
    for row in rows:
        job = Job(row.id, w.org, row.queue, job_type, row.payload, 1, row.max_attempts, 0)
        try:
            await versions.HANDLERS[job_type](job, ctx)
        finally:
            await owner_sql(
                w.owner_url, "UPDATE jobs SET status = 'succeeded' WHERE id = :id", {"id": row.id}
            )


async def events_of(w: World, kind: str) -> list[dict[str, Any]]:
    rows = await owner_sql(
        w.owner_url,
        "SELECT payload FROM run_events WHERE project_id = :p AND type = :t ORDER BY id",
        {"p": w.project, "t": kind},
    )
    return [dict(r.payload) for r in rows]


async def test_a_checkpoint_and_a_restore_keep_the_history(
    world: World,  # noqa: F811
    users: Users,
) -> None:
    w = world
    ws = w.executor.workspace
    users.app.state.workspace = ws  # the local development topology (compare reads the repo)
    versions_url = f"{base(w)}/versions"

    # Version 1: what a first run delivered, with the gates it passed. Then a later run's work.
    first = await commit(ws, w, {"app/main.py": "print('v1')\n"}, "First delivery")
    await ws.tag(w.org, w.project, "aif/cp/1/final", first, "Run 1 final")
    # The memory in effect at version 1: a decision and a known issue.
    async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.org):
        for kind, scope, content in (
            (MemoryKind.DECISION, "storage", "Use SQLite."),
            (MemoryKind.KNOWN_ISSUE, "slow-list", "The list is slow."),
        ):
            await memory.put(s, organization_id=w.org, project_id=w.project, kind=kind,
                             scope_key=scope, content=content)  # fmt: skip
        at_v1 = await memory.snapshot(s, w.project)
    v1 = str(uuid4())
    await owner_sql(
        w.owner_url,
        "INSERT INTO project_versions (id, organization_id, project_id, version_no, kind, "
        "git_ref, commit_sha, run_id, label, gate_summary, memory_snapshot) VALUES (:id, :o, :p, "
        "1, 'run_final', 'aif/cp/1/final', :sha, :r, 'Run 1', CAST(:g AS jsonb), "
        "CAST(:m AS jsonb))",
        {"id": v1, "o": w.org, "p": w.project, "sha": first, "r": w.run_id,
         "g": '{"compile": "pass"}', "m": json.dumps(at_v1)},
    )  # fmt: skip
    # A later run changes the decision and adds a convention.
    async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.org):
        await memory.put(
            s,
            organization_id=w.org,
            project_id=w.project,
            kind=MemoryKind.DECISION,
            scope_key="storage",
            content="Use PostgreSQL.",
        )
        await memory.put(
            s,
            organization_id=w.org,
            project_id=w.project,
            kind=MemoryKind.CONVENTION,
            scope_key="naming",
            content="snake_case",
        )
    await owner_sql(
        w.owner_url, "UPDATE projects SET current_version_id = :v WHERE id = :p",
        {"v": v1, "p": w.project},
    )  # fmt: skip
    second = await commit(
        ws, w, {"app/main.py": "print('v2')\n", "app/extra.py": "EXTRA = 1\n"}, "Second delivery"
    )

    # While the run is active, main must not move: both are refused.
    busy = await owner(w).post(versions_url, json={"label": "Before the refactor"})
    assert busy.status_code == 409, busy.text
    assert busy.json()["code"] == "run_already_active"
    busy = await owner(w).post(f"{versions_url}/{v1}/restore")
    assert busy.status_code == 409, busy.text
    await owner_sql(
        w.owner_url,
        "UPDATE execution_runs SET status = 'cancelled', completed_at = now() WHERE id = :r",
        {"r": w.run_id},
    )

    # Roles: a viewer cannot checkpoint, an editor cannot restore; unknown versions are 404.
    viewer = await member(w, users, "viewer@restore.test", "viewer")
    editor = await member(w, users, "editor@restore.test", "editor")
    assert (await viewer.post(versions_url, json={"label": "x"})).status_code == 403
    assert (await editor.post(f"{versions_url}/{v1}/restore")).status_code == 403
    assert (await owner(w).post(f"{versions_url}/{uuid4()}/restore")).status_code == 404
    assert (await editor.post(versions_url, json={"label": ""})).status_code == 422

    # A manual checkpoint of main.
    queued = await editor.post(
        versions_url, json={"label": "Before the refactor", "description": "Safe point"}
    )
    assert queued.status_code == 202, queued.text
    assert queued.json() == {"status": "queued", "restoring_version_no": None}
    await run_jobs(w, ws, versions.CHECKPOINT_JOB)
    [manual, _] = (await viewer.get(versions_url)).json()["items"]
    assert (manual["version_no"], manual["kind"], manual["git_ref"]) == (
        2, "manual", "aif/cp/manual/2"
    )  # fmt: skip
    assert (manual["commit_sha"], manual["label"], manual["description"]) == (
        second, "Before the refactor", "Safe point"
    )  # fmt: skip
    assert (manual["created_by"], manual["parent_version_id"]) == (str(editor.id), v1)
    assert manual["is_current"] is False

    # Restore version 1.
    restoring = await owner(w).post(f"{versions_url}/{v1}/restore")
    assert restoring.status_code == 202, restoring.text
    assert restoring.json() == {"status": "queued", "restoring_version_no": 1}
    again = await owner(w).post(f"{versions_url}/{v1}/restore")
    assert again.status_code == 409, again.text  # one restore of a project at a time
    await run_jobs(w, ws, versions.RESTORE_JOB)

    items = (await viewer.get(versions_url)).json()["items"]
    restored, before = items[0], items[1]
    assert (before["version_no"], before["kind"], before["git_ref"], before["commit_sha"]) == (
        3, "pre_restore", "aif/cp/pre-restore/3", second
    )  # fmt: skip
    assert before["label"] == "before restoring v1"
    assert (restored["version_no"], restored["kind"], restored["git_ref"]) == (
        4, "manual", "aif/cp/manual/4"
    )  # fmt: skip
    assert (restored["label"], restored["is_current"], restored["parent_version_id"]) == (
        "restored from v1", True, v1
    )  # fmt: skip
    assert restored["gate_summary"] == {"compile": "pass"}  # the same files passed them
    assert restored["stats"]["restored_from"] == {"version_id": v1, "version_no": 1}
    assert restored["stats"]["pre_restore_version_id"] == before["id"]

    # The memory came back too (FR-MEM-05): version 1's decision as a new version, the
    # convention added later retired, the known issue untouched. Nothing is rewritten.
    assert restored["stats"]["memory"] == {"restored": 1, "retired": 1, "unchanged": 1}
    async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.org):
        decisions = await memory.history(s, w.project, MemoryKind.DECISION, "storage")
        current = await memory.snapshot(s, w.project)
    assert [(d.version, d.content, d.is_current) for d in decisions] == [
        (3, "Use SQLite.", True), (2, "Use PostgreSQL.", False), (1, "Use SQLite.", False)
    ]  # fmt: skip
    assert set(current) == {"decision:storage", "known_issue:slow-list"}
    assert current["known_issue:slow-list"] == at_v1["known_issue:slow-list"]
    assert current["decision:storage"] == str(decisions[0].id)

    # The new commit sits on top of the old history, with version 1's files, by the person.
    repo = ws.repo_dir(w.org, w.project)
    head = await ws.rev_parse(repo, "main")
    assert head == restored["commit_sha"]
    assert head not in {first, second}
    _, parent, _ = await ws.git(repo, "rev-parse", "main^")
    assert parent.strip() == second
    _, trees, _ = await ws.git(repo, "rev-parse", f"{first}^{{tree}}", "main^{tree}")
    assert len(set(trees.split())) == 1
    _, author, _ = await ws.git(repo, "log", "-1", "--format=%an|%s", "main")
    assert author.strip() == "agent|Restore v1"  # the owner's display name
    assert (repo / "app" / "main.py").read_text(encoding="utf-8") == "print('v1')\n"
    assert not (repo / "app" / "extra.py").exists()
    _, count, _ = await ws.git(repo, "rev-list", "--count", "main")
    assert count.strip() == "4"  # initial, two deliveries, the restore: nothing rewritten
    compared = await viewer.get(f"{versions_url}/compare", params={"from": "v1", "to": "head"})
    assert compared.status_code == 200, compared.text
    assert compared.json()["files"] == []
    # The memory is version 1's again: the decision is a new version with the same text, which
    # is no change (14 §11).
    assert compared.json()["memory"] == {
        "added": 0, "removed": 0, "changed": 0, "unchanged": 2, "changes": [], "truncated": False
    }  # fmt: skip
    # Between version 1 and the manual checkpoint the decision changed and a convention came.
    later = await viewer.get(f"{versions_url}/compare", params={"from": v1, "to": "v2"})
    assert later.status_code == 200, later.text
    remembered = later.json()["memory"]
    assert (remembered["added"], remembered["changed"], remembered["unchanged"]) == (1, 1, 1)
    convention, decision = remembered["changes"]
    assert (convention["kind"], convention["scope_key"], convention["status"]) == (
        "convention", "naming", "added"
    )  # fmt: skip
    assert convention["before"] is None
    assert convention["after"]["content"] == "snake_case"
    assert (decision["kind"], decision["status"]) == ("decision", "changed")
    assert (decision["before"]["version"], decision["before"]["content"]) == (1, "Use SQLite.")
    assert (decision["after"]["version"], decision["after"]["content"]) == (2, "Use PostgreSQL.")
    from_nothing = await viewer.get(f"{versions_url}/compare", params={"from": "empty", "to": "v2"})
    assert from_nothing.json()["memory"]["added"] == 3
    # A bare commit has no memory of its own: unknown, not empty.
    unknown = await viewer.get(f"{versions_url}/compare", params={"from": first, "to": "v2"})
    assert unknown.status_code == 200, unknown.text
    assert unknown.json()["memory"] is None
    kinds = [e["kind"] for e in await events_of(w, "project.checkpoint_created")]
    assert kinds == ["manual", "pre_restore", "manual"]

    # A run that starts before the worker gets to the job: the job fails with the reason.
    assert (await editor.post(versions_url, json={"label": "Late"})).status_code == 202
    async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.org):
        await service.create_run(s, organization_id=w.org, project_id=w.project, kind="build")
    with pytest.raises(PermanentJobError, match="started before it could be done"):
        await run_jobs(w, ws, versions.CHECKPOINT_JOB)
    [failed] = await events_of(w, "project.checkpoint_failed")
    assert failed["action"] == "checkpoint"
    assert "started before it could be done" in failed["reason"]
    assert len((await viewer.get(versions_url)).json()["items"]) == 4
    audit = await owner_sql(
        w.owner_url,
        "SELECT action FROM audit_logs WHERE project_id = :p AND action LIKE 'project.%_request' "
        "ORDER BY id",
        {"p": w.project},
    )
    assert [r.action for r in audit] == [
        "project.checkpoint_request", "project.restore_request", "project.checkpoint_request"
    ]  # fmt: skip
    assert isinstance(UUID(restored["id"]), UUID)
