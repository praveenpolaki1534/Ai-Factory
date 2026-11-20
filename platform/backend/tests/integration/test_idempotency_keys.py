"""Idempotency keys when the api dies mid-request (13 §1.7, E8.4, P8 slice 10).

The api keeps nothing between requests, so its death leaves a request either uncommitted or
committed with its answer lost. Both are reproduced here on the job-creating endpoints: an answer
the client never got is replayed without a second job; a request that failed before committing is
processed again as new; two requests with one key at once make one job; a key reused for another
request is ``409`` (keys are per user); an expired key is new again and the worker
removes old keys. Real PostgreSQL through the API."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.iam import idempotency
from aifp.orchestrator import versions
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
from tests.integration.test_run_views import base, owner
from tests.integration.test_version_restore import commit

KEY = {"Idempotency-Key": "checkpoint-0001"}


async def jobs_of(w: World, job_type: str) -> int:
    [row] = await owner_sql(
        w.owner_url, "SELECT count(*) FROM jobs WHERE job_type = :t", {"t": job_type}
    )
    return int(row[0])


async def test_a_repeated_request_is_answered_once(
    world: World,  # noqa: F811
    users: Users,
    system_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    w = world
    ws = w.executor.workspace
    await commit(ws, w, {"app/main.py": "print('v1')\n"}, "First delivery")
    await owner_sql(
        w.owner_url,
        "UPDATE execution_runs SET status = 'cancelled', completed_at = now() WHERE id = :r",
        {"r": w.run_id},
    )
    url = f"{base(w)}/versions"
    body = {"label": "Before the refactor"}

    # The api failed before its transaction committed: nothing was kept, not even the key, so
    # the repeated request is processed as new.
    real = versions.request_checkpoint
    calls = {"n": 0}

    async def dies_once(*args: Any, **kwargs: Any) -> None:
        calls["n"] += 1
        await real(*args, **kwargs)
        if calls["n"] == 1:
            raise RuntimeError("api lost")

    monkeypatch.setattr(versions, "request_checkpoint", dies_once)
    lost = await owner(w).post(url, json=body, headers=KEY)
    assert lost.status_code == 500, lost.text  # the transaction rolled back
    assert await jobs_of(w, versions.CHECKPOINT_JOB) == 0
    first = await owner(w).post(url, json=body, headers=KEY)
    assert first.status_code == 202, first.text
    assert "Idempotent-Replayed" not in first.headers
    monkeypatch.undo()

    # It committed and the answer was lost: the repeat gets the same answer, no second job.
    again = await owner(w).post(url, json=body, headers=KEY)
    assert (again.status_code, again.json()) == (202, first.json())
    assert again.headers["Idempotent-Replayed"] == "true"
    assert await jobs_of(w, versions.CHECKPOINT_JOB) == 1

    # The same key for another request is refused; without a key nothing changes.
    other = await owner(w).post(url, json={"label": "Something else"}, headers=KEY)
    assert (other.status_code, other.json()["code"]) == (409, "idempotency_conflict")
    elsewhere = await owner(w).post(f"{base(w)}/versions/{w.run_id}/restore", headers=KEY)
    assert elsewhere.status_code == 409
    short = await owner(w).post(url, json=body, headers={"Idempotency-Key": "short"})
    assert short.status_code == 422

    # Two requests with one key at the same time: one job, the other answer is a replay.
    await owner_sql(w.owner_url, "UPDATE jobs SET status = 'succeeded'")
    both = {"Idempotency-Key": "checkpoint-0002"}
    answers = await asyncio.gather(
        owner(w).post(url, json={"label": "Twice"}, headers=both),
        owner(w).post(url, json={"label": "Twice"}, headers=both),
    )
    assert [a.status_code for a in answers] == [202, 202]
    assert sorted(a.headers.get("Idempotent-Replayed", "") for a in answers) == ["", "true"]
    assert await jobs_of(w, versions.CHECKPOINT_JOB) == 2

    # A restore: the repeat is answered, not refused as a second restore in progress.
    [v] = await owner_sql(
        w.owner_url,
        "INSERT INTO project_versions (id, organization_id, project_id, version_no, kind, "
        "git_ref, commit_sha, label) SELECT gen_random_uuid(), :o, :p, 1, 'manual', "
        "'aif/cp/manual/1', repeat('a', 40), 'v1' RETURNING id",
        {"o": w.org, "p": w.project},
    )
    restore = f"{base(w)}/versions/{v.id}/restore"
    restore_key = {"Idempotency-Key": "restore-000001"}
    queued = await owner(w).post(restore, headers=restore_key)
    assert queued.status_code == 202, queued.text
    assert (await owner(w).post(restore)).status_code == 409  # no key: already in progress
    replay = await owner(w).post(restore, headers=restore_key)
    assert (replay.status_code, replay.json()) == (202, queued.json())
    assert await jobs_of(w, versions.RESTORE_JOB) == 1

    # An export: the repeat gets the same export (and where to find it), no second one.
    await owner_sql(
        w.owner_url,
        "UPDATE projects SET current_version_id = :v WHERE id = :p",
        {"v": v.id, "p": w.project},
    )
    export_key = {"Idempotency-Key": "export-0000001"}
    exported = await owner(w).post(f"{base(w)}/exports", json={}, headers=export_key)
    assert exported.status_code == 202, exported.text
    repeat = await owner(w).post(f"{base(w)}/exports", json={}, headers=export_key)
    assert (repeat.status_code, repeat.json()) == (202, exported.json())
    assert repeat.headers["Idempotent-Replayed"] == "true"
    assert repeat.headers["Location"] == exported.headers["Location"]
    [made_exports] = await owner_sql(w.owner_url, "SELECT count(*) FROM export_jobs")
    assert made_exports[0] == 1
    await owner_sql(w.owner_url, "DELETE FROM idempotency_keys WHERE key = 'export-0000001'")

    # Stored for 24 hours; an expired key is new again, and the worker removes old ones.
    stored = await owner_sql(
        w.owner_url,
        "SELECT key, response_status, response_body, expires_at - created_at AS ttl "
        "FROM idempotency_keys ORDER BY created_at",
    )
    assert [(r.key, r.response_status) for r in stored] == [
        ("checkpoint-0001", 202), ("checkpoint-0002", 202), ("restore-000001", 202)
    ]  # fmt: skip
    assert stored[2].response_body == queued.json()
    assert stored[0].ttl == idempotency.TTL
    await owner_sql(w.owner_url, "UPDATE jobs SET status = 'succeeded'")
    await owner_sql(
        w.owner_url,
        "UPDATE idempotency_keys SET expires_at = now() - interval '1 minute' "
        "WHERE key = 'checkpoint-0001'",
    )
    renewed = await owner(w).post(url, json={"label": "A new day"}, headers=KEY)
    assert renewed.status_code == 202, renewed.text
    assert "Idempotent-Replayed" not in renewed.headers
    await owner_sql(
        w.owner_url,
        "UPDATE idempotency_keys SET expires_at = now() - interval '1 minute' "
        "WHERE key <> 'restore-000001'",
    )
    async with system_sessions() as s, s.begin():
        assert await idempotency.delete_expired(s) == 2
    left = await owner_sql(w.owner_url, "SELECT key FROM idempotency_keys")
    assert [r.key for r in left] == ["restore-000001"]

    # Keys are per user: another person may use the same key string for their own request.
    stranger = await users.register("stranger@idempotency.test", "Elsewhere")
    made = await stranger.post("/api/v1/projects", json={"name": "Theirs", "mode": "build"})
    assert made.status_code == 201, made.text
    theirs = await stranger.post(
        f"/api/v1/projects/{made.json()['id']}/versions", json=body, headers=KEY
    )
    assert theirs.status_code == 202, theirs.text
    assert "Idempotent-Replayed" not in theirs.headers
