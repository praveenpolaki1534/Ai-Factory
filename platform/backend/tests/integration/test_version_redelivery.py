"""Version jobs delivered again after a lost worker (E8.4, P8 slice 7): a checkpoint or restore
whose worker died after its work committed is not done twice, and a restore whose worker died
after git moved ``main`` but before the database committed finishes from where it started,
without a second restore commit. Real PostgreSQL and git."""

from __future__ import annotations

from typing import Any

import pytest

from aifp.context import memory
from aifp.jobs.queue import Job
from aifp.jobs.worker import JobContext
from aifp.orchestrator import versions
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
from tests.integration.test_run_views import base, owner
from tests.integration.test_version_restore import commit


async def queued(w: World, job_type: str) -> Job:
    [row] = await owner_sql(
        w.owner_url,
        "SELECT id, queue, payload, max_attempts FROM jobs WHERE job_type = :t "
        "AND status = 'queued'",
        {"t": job_type},
    )
    await owner_sql(
        w.owner_url, "UPDATE jobs SET status = 'succeeded' WHERE id = :i", {"i": row.id}
    )
    return Job(row.id, w.org, row.queue, job_type, row.payload, 1, row.max_attempts, 0)


async def versions_of(w: World) -> list[Any]:
    return await owner_sql(
        w.owner_url,
        "SELECT id, version_no, kind, commit_sha, stats FROM project_versions "
        "WHERE project_id = :p ORDER BY version_no",
        {"p": w.project},
    )


async def test_a_version_job_delivered_again_is_not_done_twice(
    world: World,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    w = world
    ws = w.executor.workspace
    ctx = JobContext(app_sessions=w.sessions, services={"workspace": ws})
    first = await commit(ws, w, {"app/main.py": "print('v1')\n"}, "First delivery")
    await owner_sql(
        w.owner_url,
        "UPDATE execution_runs SET status = 'cancelled', completed_at = now() WHERE id = :r",
        {"r": w.run_id},
    )
    url = f"{base(w)}/versions"

    # A checkpoint whose worker died after it committed: the next delivery does nothing.
    assert (await owner(w).post(url, json={"label": "One"})).status_code == 202
    job = await queued(w, versions.CHECKPOINT_JOB)
    for _ in range(3):
        await versions.HANDLERS[versions.CHECKPOINT_JOB](job, ctx)
    [one] = await versions_of(w)
    assert (one.version_no, one.commit_sha.strip(), one.stats) == (1, first, {"job_id": job.id})

    # Later work, then a restore of version 1 whose worker died after git moved main and before
    # the database committed (the memory step fails once, after the restore commit).
    second = await commit(ws, w, {"app/main.py": "print('v2')\n"}, "Second delivery")
    restoring = await owner(w).post(f"{url}/{one.id}/restore")
    assert restoring.status_code == 202, restoring.text
    job = await queued(w, versions.RESTORE_JOB)
    real_restore = memory.restore
    calls = {"n": 0}

    async def dies_once(*args: Any, **kwargs: Any) -> dict[str, int]:
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("worker lost")
        return await real_restore(*args, **kwargs)

    monkeypatch.setattr(versions.memory, "restore", dies_once)
    with pytest.raises(RuntimeError, match="worker lost"):
        await versions.HANDLERS[versions.RESTORE_JOB](job, ctx)
    repo = ws.repo_dir(w.org, w.project)
    moved = await ws.rev_parse(repo, "main")
    assert moved not in {first, second}  # git moved; nothing was recorded
    assert len(await versions_of(w)) == 1
    assert await ws.rev_parse(repo, versions.JOB_REF.format(job.id)) == second

    # The next delivery finishes it from where it started, with the same restore commit.
    await versions.HANDLERS[versions.RESTORE_JOB](job, ctx)
    await versions.HANDLERS[versions.RESTORE_JOB](job, ctx)  # and one more does nothing
    _, before, restored = await versions_of(w)
    assert (before.kind, before.commit_sha.strip()) == ("pre_restore", second)
    assert (restored.kind, restored.commit_sha.strip()) == ("manual", moved)
    assert restored.stats["job_id"] == job.id
    assert await ws.rev_parse(repo, "main") == moved
    _, count, _ = await ws.git(repo, "rev-list", "--count", "main")
    assert count.strip() == "4"  # initial, two deliveries, one restore
    assert await ws.rev_parse(repo, versions.JOB_REF.format(job.id)) is None
    _, tags, _ = await ws.git(repo, "tag", "--list", "aif/cp/*")
    assert sorted(tags.split()) == [
        "aif/cp/manual/1", "aif/cp/manual/3", "aif/cp/pre-restore/2"
    ]  # fmt: skip
    created = await owner_sql(
        w.owner_url,
        "SELECT count(*) FROM run_events WHERE project_id = :p "
        "AND type = 'project.checkpoint_created'",
        {"p": w.project},
    )
    assert created[0][0] == 3  # one per version, none for the lost or repeated deliveries
