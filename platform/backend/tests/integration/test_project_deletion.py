"""Deleting a project stops what it has going (05 §11 step 1, P9 slice 3): its active run is asked
to cancel and its preview is stopped in the deleting transaction; no run starts on a deleted
project, whoever asks; a restored project takes new runs again. Real PostgreSQL through the API."""

from __future__ import annotations

from uuid import uuid4

import pytest

from aifp.core.db import tenant_transaction
from aifp.core.errors import ProblemError
from aifp.orchestrator import service
from aifp.preview.service import STOP_JOB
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


async def start_run(w: World) -> None:
    async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.org):
        await service.create_run(
            s, organization_id=w.org, project_id=w.project, kind="build", trigger="system"
        )


async def test_deleting_a_project_stops_its_run_and_preview(world: World) -> None:  # noqa: F811
    w = world
    preview_id = uuid4()
    await owner_sql(
        w.owner_url,
        "INSERT INTO preview_sessions (id, organization_id, project_id, public_id, commit_sha, "
        "source_ref, services, status, token_hash, expires_at) VALUES (:id, :o, :p, :pub, :sha, "
        "'checkpoint', '[]', 'ready', :hash, now() + interval '1 hour')",
        {"id": preview_id, "o": w.org, "p": w.project, "pub": "abcdefghijklmnopqrstuvwxyz",
         "sha": "a" * 40, "hash": b"x" * 32},
    )  # fmt: skip

    deleted = await owner(w).delete(base(w))
    assert deleted.status_code == 202, deleted.text

    [run] = await owner_sql(
        w.owner_url,
        "SELECT status, cancel_requested_at, cancel_reason FROM execution_runs WHERE id = :r",
        {"r": w.run_id},
    )
    assert run.cancel_requested_at is not None
    assert run.cancel_reason == "project_deleted"
    [preview] = await owner_sql(
        w.owner_url,
        "SELECT status, stop_reason FROM preview_sessions WHERE id = :id",
        {"id": preview_id},
    )
    assert (preview.status, preview.stop_reason) == ("stopped", "project_deleted")
    [stop] = await owner_sql(
        w.owner_url,
        "SELECT count(*) FROM jobs WHERE job_type = :t AND status = 'queued'",
        {"t": STOP_JOB},
    )
    assert stop[0] == 1
    events = {
        r.type
        for r in await owner_sql(
            w.owner_url, "SELECT type FROM run_events WHERE project_id = :p", {"p": w.project}
        )
    }
    assert {"run.cancel_requested", "preview.stopped"} <= events

    # No run starts on a deleted project, not even one the platform starts itself.
    with pytest.raises(ProblemError) as refused:
        await start_run(w)
    assert refused.value.problem.status == 404

    # Restored, it takes a new run once the cancelled one has ended.
    restored = await owner(w).post(f"{base(w)}/restore")
    assert restored.status_code == 200, restored.text
    await owner_sql(
        w.owner_url,
        "UPDATE execution_runs SET status = 'cancelled', completed_at = now() WHERE id = :r",
        {"r": w.run_id},
    )
    await start_run(w)
