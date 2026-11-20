"""The purge of deleted projects (05 §11 step 3, E9.8, P9 slice 2): a deleted project is queued
only once its 7-day restore window has passed, and once; its purge removes its objects, its
repository, its rows (batched children and cascades) and the project, keeps its usage in the
organization's history and writes the audit entry; a project restored in time, another project's
objects and a second run of the job are left alone. Real PostgreSQL, git and the local object
store."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.core.objectstore import LocalObjectStore, project_key
from aifp.jobs.queue import Job
from aifp.jobs.worker import JobContext
from aifp.orchestrator import lifecycle as purge
from tests.integration.conftest import owner_sql
from tests.integration.test_agent_runtime import (  # noqa: F401 - fixtures
    World,
    workspace,
    world,
)
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures used by `world`
    app_sessions,
    system_sessions,
)
from tests.integration.test_run_views import owner


async def count(w: World, sql: str, params: dict[str, Any]) -> int:
    [row] = await owner_sql(w.owner_url, sql, params)
    return int(row[0])


async def new_project(w: World, name: str) -> UUID:
    made = await owner(w).post("/api/v1/projects", json={"name": name, "mode": "build"})
    assert made.status_code == 201, made.text
    return UUID(made.json()["id"])


async def delete(w: World, project: UUID, *, days_ago: int) -> None:
    deleted = await owner(w).delete(f"/api/v1/projects/{project}")
    assert deleted.status_code == 202, deleted.text
    await owner_sql(
        w.owner_url,
        "UPDATE projects SET deleted_at = now() - make_interval(days => :d) WHERE id = :p",
        {"d": days_ago, "p": project},
    )


async def queued(w: World, sessions: async_sessionmaker[AsyncSession]) -> list[Any]:
    async with sessions() as s, s.begin():
        await purge.queue_due(s)
    return await owner_sql(
        w.owner_url,
        "SELECT id, payload FROM jobs WHERE job_type = :t AND status = 'queued' ORDER BY id",
        {"t": purge.PURGE_JOB},
    )


async def test_a_deleted_project_is_purged_after_its_window(
    world: World,  # noqa: F811
    system_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
    tmp_path: Path,
) -> None:
    w = world
    ws = w.executor.workspace
    store = LocalObjectStore(tmp_path / "objects")
    ctx = JobContext(
        app_sessions=w.sessions,
        services={"object_store": store, "workspace": ws},
        system_sessions=system_sessions,
    )

    # What the project has: objects, a repository, usage (ledger and rollup) and its run's events.
    other = await new_project(w, "Kept")
    for project, name in ((w.project, "a.txt"), (w.project, "b.txt"), (other, "c.txt")):
        source = tmp_path / name
        source.write_text(name, encoding="utf-8")
        await store.put_file(
            project_key(w.org, project, "documents", name), source, content_type="text/plain"
        )
    repo = await ws.ensure_repo(w.org, w.project)
    (repo / "README.md").write_text("Shop\n", encoding="utf-8")
    await ws.git(repo, "add", "--all")
    await ws.git(repo, "commit", "--quiet", "-m", "Shop", author="integrator")
    [model] = await owner_sql(
        w.owner_url,
        "SELECT id FROM model_configurations WHERE model_id = 'claude-haiku-5-5' LIMIT 1",
        {},
    )
    await owner_sql(
        w.owner_url,
        "INSERT INTO model_usage (id, organization_id, project_id, model_config_id, provider, "
        "model, tier, status) VALUES (gen_random_uuid(), :o, :p, :m, 'anthropic', 'x', "
        "'t1_light', 'success')",
        {"o": w.org, "p": w.project, "m": model.id},
    )
    usage = (
        "INSERT INTO token_usage (id, organization_id, project_id, run_id, day, model_config_id, "
        "agent_role, tier, calls, cost_usd) VALUES (gen_random_uuid(), :o, :p, :r, "
        "current_date - 9, :m, 'backend_dev', 't1_light', :calls, :cost)"
    )
    rows: list[tuple[UUID | None, UUID | None, int, float]] = [
        (None, None, 2, 0.5),  # the organization's own (no project): the purged one joins it
        (w.project, None, 3, 1.25),
        (w.project, w.run_id, 4, 2.0),
    ]
    for owner_id, run, calls, cost in rows:
        await owner_sql(
            w.owner_url,
            usage,
            {"o": w.org, "p": owner_id, "r": run, "m": model.id, "calls": calls, "cost": cost},
        )
    assert await count(w, "SELECT count(*) FROM run_events WHERE project_id = :p", {"p": w.project})

    # Deleted today: restorable, not queued. Eight days ago: queued, once.
    await delete(w, w.project, days_ago=0)
    assert await queued(w, system_sessions) == []
    await owner_sql(
        w.owner_url,
        "UPDATE projects SET deleted_at = now() - interval '8 days' WHERE id = :p",
        {"p": w.project},
    )
    restored = await new_project(w, "Restored")
    await delete(w, restored, days_ago=8)
    [first, second] = await queued(w, system_sessions)
    assert len(await queued(w, system_sessions)) == 2  # one job per project at a time
    # The second was restored before its purge ran (as an operator might do in the database).
    await owner_sql(
        w.owner_url, "UPDATE projects SET deleted_at = NULL WHERE id = :p", {"p": restored}
    )

    for row in (first, second):
        job = Job(row.id, w.org, "maintenance", purge.PURGE_JOB, row.payload, 1, 5, 0)
        await purge.purge_project(job, ctx)
        await purge.purge_project(job, ctx)  # a second run finds nothing to do

    # The deleted project is gone, with everything it held.
    by_project = {"p": w.project}
    assert await count(w, "SELECT count(*) FROM projects WHERE id = :p", by_project) == 0
    for table in ("run_events", "execution_runs", "model_usage", "project_members"):
        sql = f"SELECT count(*) FROM {table} WHERE project_id = :p"
        assert await count(w, sql, by_project) == 0, table
    assert not ws.project_dir(w.org, w.project).exists()
    assert not (tmp_path / "objects" / "objects" / str(w.org) / str(w.project)).exists()
    assert await store.exists(project_key(w.org, other, "documents", "c.txt"))

    # Its usage stays in the organization's history, without the project.
    kept = await owner_sql(
        w.owner_url,
        "SELECT project_id, run_id, calls, cost_usd FROM token_usage WHERE organization_id = :o "
        "ORDER BY run_id NULLS FIRST",
        {"o": w.org},
    )
    assert [(r.project_id, r.run_id, r.calls, float(r.cost_usd)) for r in kept] == [
        (None, None, 5, 1.75),
        (None, w.run_id, 4, 2.0),
    ]

    # The restored project and the other one are untouched; the purge is audited.
    assert await count(w, "SELECT count(*) FROM projects WHERE id IN (:a, :b)",
                       {"a": restored, "b": other}) == 2  # fmt: skip
    [audit] = await owner_sql(
        w.owner_url,
        "SELECT actor_type, target_id, details FROM audit_logs WHERE action = 'project.purge'",
        {},
    )
    assert (audit.actor_type, audit.target_id) == ("system", str(w.project))
    assert audit.details["objects"] == 2
    assert audit.details["repository"] is True
    assert audit.details["rows"]["model_usage"] == 1
    assert audit.details["rows"]["run_events"] >= 1
    assert audit.details["usage_rows_kept"] == 2
