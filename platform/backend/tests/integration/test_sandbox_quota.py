"""SC-21's sandbox quota (09 §7.6, FR-SEC-12, P8 slice 3): an organisation's sandboxes running at
once are bounded; an ``open`` beyond the limit waits for one to close and, if none does in time,
fails with the reason; an expired sandbox (a crashed worker's) stops counting; other
organisations are not affected. Real PostgreSQL, the local process sandbox."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.sandbox.client import LocalProcessSandbox, SandboxUnavailableError
from aifp.sandbox.service import SandboxRef, SandboxService
from tests.integration.conftest import ApiUser, Users, owner_sql
from tests.integration.test_agent_runtime import (  # noqa: F401 - fixtures
    World,
    plan,
    task,
    workspace,
    world,
)
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures
    app_sessions,
    system_sessions,
)


async def project(user: ApiUser) -> UUID:
    made = await user.post("/api/v1/projects", json={"name": "Shop", "mode": "build"})
    assert made.status_code == 201, made.text
    return UUID(made.json()["id"])


async def test_an_organisations_sandboxes_are_bounded(
    users: Users,
    db_urls: tuple[str, str],
    app_sessions: async_sessionmaker[AsyncSession],  # noqa: F811 - fixture
    tmp_path: Path,
) -> None:
    user = await users.register("quota@sandboxes.test", "Sandbox Co")
    other = await users.register("other@sandboxes.test", "Other Co")
    mine, theirs = await project(user), await project(other)
    service = SandboxService(
        app_sessions, LocalProcessSandbox(), max_per_org=2, wait_s=1.0, poll_s=0.1
    )

    async def open_(org: UUID, project_id: UUID) -> SandboxRef:
        return await service.open(
            organization_id=org, project_id=project_id, workdir=tmp_path, kind="gate"
        )

    first, second = await open_(user.org_id, mine), await open_(user.org_id, mine)
    # Another organisation has its own quota.
    await service.close(await open_(other.org_id, theirs))

    # A third waits for a slot, and gets the one the first leaves.
    async def close_later() -> None:
        await asyncio.sleep(0.3)
        await service.close(first)

    started = time.monotonic()
    third, _ = await asyncio.gather(open_(user.org_id, mine), close_later())
    # It waited for the close. Getting a sandbox at all means a slot came within the 1 s wait
    # (else it raises, below), so there is no upper bound on the clock: on a loaded machine the
    # database's own latency took it past 1 s once (the full run of 2026-11-23).
    assert time.monotonic() - started >= 0.25

    # Nothing closes: the wait ends with the reason.
    started = time.monotonic()
    with pytest.raises(SandboxUnavailableError, match=r"already has 2 sandboxes running \(the "
                       r"limit is 2\) and none closed within 1 s"):  # fmt: skip
        await open_(user.org_id, mine)
    assert time.monotonic() - started >= 1.0

    # A sandbox a crashed worker never closed stops counting when it expires.
    await owner_sql(
        db_urls[1],
        "UPDATE sandbox_environments SET expires_at = now() - interval '1 minute' WHERE id = :id",
        {"id": second.id},
    )
    fourth = await open_(user.org_id, mine)

    # So does one a stopped worker left behind: a gate's older than any gate takes.
    await owner_sql(
        db_urls[1],
        "UPDATE sandbox_environments SET created_at = now() - interval '2 hours' WHERE id = :id",
        {"id": third.id},
    )
    fifth = await open_(user.org_id, mine)
    for ref in (second, third, fourth, fifth):
        await service.close(ref)

    # Without a quota (every service but the worker's), nothing is counted or waited for.
    free = SandboxService(app_sessions, LocalProcessSandbox())
    refs = [await free.open(organization_id=user.org_id, project_id=mine, workdir=tmp_path,
                            kind="gate") for _ in range(3)]  # fmt: skip
    assert len(refs) == 3


async def test_a_task_sandbox_stops_counting_when_its_task_is_no_longer_running(
    world: World,  # noqa: F811 - fixture
    tmp_path: Path,
) -> None:
    """A worker that stopped mid-task never closed the task's sandbox; once the task is no
    longer running (failed over, cancelled, retried elsewhere) the record holds no slot."""
    w = world
    await plan(w, task("items"))
    item = await w.task("items")
    await owner_sql(w.owner_url, "UPDATE execution_tasks SET status = 'running' WHERE id = :id",
                    {"id": item.id})  # fmt: skip
    service = SandboxService(w.sessions, LocalProcessSandbox(), max_per_org=1, wait_s=0.5,
                             poll_s=0.1)  # fmt: skip
    held = await service.open(organization_id=w.org, project_id=w.project, workdir=tmp_path,
                              kind="task", run_id=w.run_id, task_id=item.id)  # fmt: skip
    with pytest.raises(SandboxUnavailableError, match="already has 1 sandboxes running"):
        await service.open(organization_id=w.org, project_id=w.project, workdir=tmp_path,
                           kind="gate", run_id=w.run_id)  # fmt: skip

    await owner_sql(w.owner_url, "UPDATE execution_tasks SET status = 'failed' WHERE id = :id",
                    {"id": item.id})  # fmt: skip
    freed = await service.open(organization_id=w.org, project_id=w.project, workdir=tmp_path,
                               kind="gate", run_id=w.run_id)  # fmt: skip
    for ref in (held, freed):
        await service.close(ref)
