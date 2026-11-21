"""Organization deletion and purge (05 §11 step 4, E9.8, P9 slice 9): only the owner deletes;
at once its runs are cancelled and nobody reaches it, its projects or a new run; a platform admin
restores it within 30 days; past that it is queued once and purged: every project with its
objects and repository, every row that names it, its jobs and the organization; its audit
entries stay, anonymised. Other organizations are untouched. Real PostgreSQL, git and the local
object store."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.core.db import tenant_transaction
from aifp.core.errors import ProblemError
from aifp.core.objectstore import LocalObjectStore, project_key
from aifp.iam import audit_retention
from aifp.jobs.queue import Job
from aifp.jobs.worker import JobContext
from aifp.orchestrator import lifecycle, service
from tests.integration.conftest import Users, add_org_member, owner_sql
from tests.integration.test_agent_runtime import (  # noqa: F401 - fixtures
    World,
    workspace,
    world,
)
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures used by `world`
    app_sessions,
    system_sessions,
)
from tests.integration.test_recovery_invites import RecordingMailer
from tests.integration.test_run_views import owner


async def count(w: World, sql: str, params: dict[str, Any]) -> int:
    [row] = await owner_sql(w.owner_url, sql, params)
    return int(row[0])


async def org_purges(w: World, sessions: async_sessionmaker[AsyncSession]) -> list[Any]:
    async with sessions() as s, s.begin():
        await lifecycle.queue_due(s)
    return await owner_sql(
        w.owner_url,
        "SELECT id, payload FROM jobs WHERE job_type = :t AND status = 'queued' ORDER BY id",
        {"t": lifecycle.ORG_PURGE_JOB},
    )


async def deleted_days_ago(w: World, days: int) -> None:
    await owner_sql(
        w.owner_url,
        "UPDATE organizations SET deleted_at = now() - make_interval(days => :d) WHERE id = :o",
        {"d": days, "o": w.org},
    )


async def test_an_organization_is_deleted_restored_and_purged(
    world: World,  # noqa: F811
    users: Users,
    system_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
    tmp_path: Path,
) -> None:
    w = world
    ws = w.executor.workspace
    store = LocalObjectStore(tmp_path / "objects")
    org_url = f"/api/v1/orgs/{w.org}"

    # What the organization holds: two projects with objects and a repository, a member.
    made = await owner(w).post("/api/v1/projects", json={"name": "Second shop", "mode": "build"})
    assert made.status_code == 201, made.text
    second = UUID(made.json()["id"])
    for project in (w.project, second):
        source = tmp_path / f"{project}.txt"
        source.write_text("spec", encoding="utf-8")
        await store.put_file(
            project_key(w.org, project, "documents", "spec.txt"), source, content_type="text/plain"
        )
    repo = await ws.ensure_repo(w.org, w.project)
    (repo / "README.md").write_text("Shop\n", encoding="utf-8")
    await ws.git(repo, "add", "--all")
    await ws.git(repo, "commit", "--quiet", "-m", "Shop", author="integrator")
    colleague = await users.register("colleague@orgdelete.test", "Colleague's own")
    await add_org_member(w.owner_url, w.org, colleague.id, "admin")
    # A pending invitation (written as the invitation service stores one).
    await owner_sql(
        w.owner_url,
        "INSERT INTO user_tokens (id, purpose, token_hash, payload, expires_at) VALUES "
        "(gen_random_uuid(), 'org_invite', decode(md5(random()::text), 'hex'), CAST(:p AS jsonb), "
        "now() + interval '7 days')",
        {"p": json.dumps({"organization_id": str(w.org), "email": "new@orgdelete.test",
                          "role": "member"})},
    )  # fmt: skip
    admin = await users.register("root@orgdelete.test", "Operators")
    await owner_sql(
        w.owner_url, "UPDATE users SET is_platform_admin = true WHERE id = :u", {"u": admin.id}
    )

    # Only the owner deletes.
    assert (await colleague.delete(org_url)).status_code == 403
    outbox = RecordingMailer()
    mailer_before = users.app.state.mailer
    users.app.state.mailer = outbox
    deleted = await owner(w).delete(org_url)
    users.app.state.mailer = mailer_before  # later deletions run without a mail backend
    assert deleted.status_code == 202, deleted.text
    # Every member is told (P10 slice 2): the owner and the colleague, nobody else.
    told = sorted(m.to for m in outbox.sent)
    assert told == sorted([owner(w).user["email"], "colleague@orgdelete.test"])
    message = outbox.sent[0]
    assert "was deleted on AI Factory" in message.subject
    assert "restore it until" in message.text
    body = deleted.json()
    assert (body["projects"], body["runs_cancelled"], body["previews_stopped"]) == (2, 1, 0)
    [run] = await owner_sql(
        w.owner_url, "SELECT cancel_reason FROM execution_runs WHERE id = :r", {"r": w.run_id}
    )
    assert run.cancel_reason == "organization_deleted"

    # Nobody reaches it any more: not the organization, its projects or a new run.
    for user in (owner(w), colleague):
        assert (await user.get(org_url)).status_code == 404
        assert (await user.get(f"/api/v1/projects/{second}")).status_code == 404
        listed = (await user.get("/api/v1/orgs")).json()["items"]
        assert str(w.org) not in {o["id"] for o in listed}
    with pytest.raises(ProblemError):
        async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.org):
            await service.create_run(s, organization_id=w.org, project_id=second, kind="build")

    # A platform admin restores it inside the window; nobody else can.
    deleted_list = "/api/v1/admin/orgs/deleted"
    assert (await colleague.get(deleted_list)).status_code == 403
    assert (await colleague.post(f"/api/v1/admin/orgs/{w.org}/restore")).status_code == 403
    listed = (await admin.get(deleted_list)).json()["items"]
    assert [o["id"] for o in listed] == [str(w.org)]
    restored = await admin.post(f"/api/v1/admin/orgs/{w.org}/restore")
    assert restored.status_code == 200, restored.text
    assert (await owner(w).get(org_url)).status_code == 200
    assert (await admin.post(f"/api/v1/admin/orgs/{w.org}/restore")).status_code == 409

    # Deleted again: queued only once its 30 days have passed, and once; then not restorable.
    assert (await owner(w).delete(org_url)).status_code == 202
    await deleted_days_ago(w, 29)
    assert await org_purges(w, system_sessions) == []
    await deleted_days_ago(w, 31)
    [job_row] = await org_purges(w, system_sessions)
    assert len(await org_purges(w, system_sessions)) == 1
    assert job_row.payload == {"organization_id": str(w.org)}
    assert (await admin.post(f"/api/v1/admin/orgs/{w.org}/restore")).status_code == 404
    assert (await admin.get(deleted_list)).json()["items"] == []

    ctx = JobContext(
        app_sessions=w.sessions,
        services={"object_store": store, "workspace": ws},
        system_sessions=system_sessions,
    )
    # An audit export of the organization, as retention writes them (09 SC-43): it holds names.
    exported = tmp_path / "audit.jsonl.gz"
    exported.write_bytes(b"retained entries")
    await store.put_file(
        audit_retention.export_key(w.org, 1, 1), exported, content_type="application/gzip"
    )
    job = Job(job_row.id, w.org, "maintenance", lifecycle.ORG_PURGE_JOB, job_row.payload, 1, 5, 0)
    await lifecycle.purge_organization(job, ctx)
    await lifecycle.purge_organization(job, ctx)  # a second run finds nothing to do

    # Nothing names the organization any more, except the purge job itself.
    assert await count(w, "SELECT count(*) FROM organizations WHERE id = :o", {"o": w.org}) == 0
    tables = await owner_sql(
        w.owner_url,
        "SELECT c.relname FROM pg_class c JOIN pg_attribute a ON a.attrelid = c.oid "
        "AND a.attname = 'organization_id' AND NOT a.attisdropped JOIN pg_namespace n "
        "ON n.oid = c.relnamespace AND n.nspname = 'public' "
        "WHERE c.relkind IN ('r', 'p') AND NOT c.relispartition",
        {},
    )
    left = {}
    for (table,) in tables:
        sql = f"SELECT count(*) FROM {table} WHERE organization_id = :o"
        left[table] = await count(w, sql, {"o": w.org})
    assert left.pop("jobs") == 1
    assert {t: n for t, n in left.items() if n} == {}
    assert not (ws.root / str(w.org)).exists()
    left_objects = (tmp_path / "objects" / "objects" / str(w.org)).rglob("*")
    assert not [p for p in left_objects if p.is_file()]  # the local store may keep empty folders

    # Its audit entries stay, without the organization, the addresses or any names.
    entries = await owner_sql(
        w.owner_url,
        "SELECT action, ip, user_agent, details FROM audit_logs WHERE details ? 'anonymised' "
        "ORDER BY id",
        {},
    )
    actions = [e.action for e in entries]
    assert {"org.create", "project.create", "org.delete", "admin.org_restore"} <= set(actions)
    assert actions.count("project.purge") == 2
    for entry in entries:
        assert (entry.ip, entry.user_agent) == (None, None)
        strings = [v for v in entry.details.values() if isinstance(v, str)]
        assert all(len(v) == 36 for v in strings), entry  # identifiers only
    created = next(e for e in entries if e.action == "org.create")
    assert created.details == {"anonymised": True}  # its name and slug are gone
    gone = next(e for e in entries if e.action == "org.delete")
    assert gone.details == {"projects": 2, "runs_cancelled": 1, "previews_stopped": 0,
                            "anonymised": True}  # fmt: skip
    [purge] = await owner_sql(
        w.owner_url,
        "SELECT organization_id, actor_type, target_id, details FROM audit_logs "
        "WHERE action = 'org.purge'",
        {},
    )
    assert (purge.organization_id, purge.actor_type, purge.target_id) == (
        None, "system", str(w.org)
    )  # fmt: skip
    assert purge.details["projects"] == 2
    assert purge.details["objects"] == 2
    assert purge.details["audit_exports"] == 1
    assert purge.details["audit_anonymised"] == len(entries)
    # Where its audit chain ended (09 SC-43): every anonymised entry, still verifiable.
    assert purge.details["audit_chain"]["seq"] == len(entries)
    assert purge.details["invitations_dropped"] == 1
    invites = "SELECT count(*) FROM user_tokens WHERE payload->>'organization_id' = :o"
    assert await count(w, invites, {"o": str(w.org)}) == 0

    # Other organizations, and the people, are untouched.
    for user in (colleague, admin):
        assert len((await user.get("/api/v1/orgs")).json()["items"]) == 1
    assert (await owner(w).get("/api/v1/auth/me")).status_code == 200
