"""Tenant isolation: RLS catalog check, raw RLS behaviour, and TS-Q at the API level (09 SC-08,
SC-09, SC-13; 11 TS-Q; roadmap P1 exit criteria 2 and 3)."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from tests.integration.conftest import ApiUser, Users, add_org_member, owner_sql


async def test_rls_enabled_and_forced_on_all_tenant_tables(db_urls: tuple[str, str]) -> None:
    """05 §2: every table with organization_id has RLS enabled and forced (+ a policy)."""
    rows = await owner_sql(
        db_urls[1],
        """
        SELECT c.relname, c.relkind, c.relispartition, c.relrowsecurity, c.relforcerowsecurity,
               (SELECT count(*) FROM pg_policy p WHERE p.polrelid = c.oid) AS policies
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        JOIN pg_attribute a
          ON a.attrelid = c.oid AND a.attname = 'organization_id' AND NOT a.attisdropped
        WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
        ORDER BY c.relname
        """,
    )
    tables = {row[0] for row in rows}
    assert {
        "projects",
        "project_members",
        "api_tokens",
        "organization_members",
        "audit_logs",
        "jobs",
        "run_events",
        "document_chunks",
        "model_providers",
        "provider_credentials",
        "budgets",
        "model_usage",
        "project_memory",
        "execution_runs",
        "execution_tasks",
        "task_dependencies",
        "agent_executions",
        "agent_messages",
        "task_artifacts",
        "approvals",
        "human_questions",
        "file_leases",
        "agent_definitions",
        "sandbox_environments",
        "sandbox_execs",
        "test_runs",
        "test_results",
        "quality_gate_results",
        "codebase_indexes",
        "code_files",
        "code_symbols",
        "code_edges",
        "embeddings",
        "project_requirements",
        "requirement_links",
        "project_architectures",
        "project_modules",
    } <= tables
    problems = [
        name
        for name, _kind, is_partition, enabled, forced, policies in rows
        if not (enabled and forced) or (not is_partition and policies == 0)
    ]
    assert problems == [], f"tables without enforced RLS: {problems}"


async def _seed_two_orgs(owner_url: str) -> tuple[str, str]:
    await owner_sql(
        owner_url,
        "INSERT INTO organizations (id, name, slug) VALUES "
        "('00000000-0000-7000-8000-0000000000a1', 'Org A', 'org-a'), "
        "('00000000-0000-7000-8000-0000000000b1', 'Org B', 'org-b')",
    )
    await owner_sql(
        owner_url,
        "INSERT INTO projects (id, organization_id, name, slug, mode) VALUES "
        "('00000000-0000-7000-8000-0000000000a2', '00000000-0000-7000-8000-0000000000a1', "
        "'A1', 'a1', 'build'), "
        "('00000000-0000-7000-8000-0000000000b2', '00000000-0000-7000-8000-0000000000b1', "
        "'B1', 'b1', 'build')",
    )
    return "00000000-0000-7000-8000-0000000000a1", "00000000-0000-7000-8000-0000000000b1"


async def test_rls_scopes_raw_sql_for_the_app_role(db_urls: tuple[str, str]) -> None:
    """09 §8.4: raw SQL as aifp_app with app.org_id = A cannot see B; unset sees nothing."""
    app_url, owner_url = db_urls
    org_a, org_b = await _seed_two_orgs(owner_url)
    engine = create_async_engine(app_url, pool_size=1, max_overflow=0)
    try:
        async with engine.connect() as conn:
            async with conn.begin():
                await conn.execute(text("SELECT set_config('app.org_id', :o, true)"), {"o": org_a})
                visible = (await conn.execute(text("SELECT name FROM projects"))).scalars().all()
                assert visible == ["A1"]
                with pytest.raises(Exception, match="row-level security"):
                    await conn.execute(
                        text(
                            "INSERT INTO projects (id, organization_id, name, slug, mode) VALUES "
                            "('00000000-0000-7000-8000-0000000000c2', :b, "
                            "'Sneaky', 'sneaky', 'build')"
                        ),
                        {"b": org_b},
                    )
            # Same pooled connection, new transaction: the GUC now reads '' (not NULL).
            async with conn.begin():
                stale = (
                    await conn.execute(text("SELECT current_setting('app.org_id', true)"))
                ).scalar()
                assert stale in ("", None)
                assert (await conn.execute(text("SELECT count(*) FROM projects"))).scalar() == 0
                assert (await conn.execute(text("SELECT count(*) FROM audit_logs"))).scalar() == 0
    finally:
        await engine.dispose()


async def test_project_org_resolver_reveals_only_the_org_id(db_urls: tuple[str, str]) -> None:
    app_url, owner_url = db_urls
    org_a, _ = await _seed_two_orgs(owner_url)
    engine = create_async_engine(app_url)
    try:
        async with engine.begin() as conn:
            org = await conn.scalar(
                text("SELECT aifp_project_org('00000000-0000-7000-8000-0000000000a2')")
            )
            assert str(org) == org_a
            missing = await conn.scalar(
                text("SELECT aifp_project_org('00000000-0000-7000-8000-00000000ffff')")
            )
            assert missing is None
    finally:
        await engine.dispose()


async def _project(user: ApiUser, name: str, **extra: object) -> dict[str, object]:
    response = await user.post("/api/v1/projects", json={"name": name, "mode": "build", **extra})
    assert response.status_code == 201, response.text
    body: dict[str, object] = response.json()
    return body


async def test_ts_q_cross_tenant_access_is_404(users: Users) -> None:
    """TS-Q [P1]: another organization's resources are invisible (404, never 403)."""
    alice = await users.register("alice@tsq.test", "Alpha")
    mallory = await users.register("mallory@tsq.test", "Mallet")
    project = await _project(alice, "Secret Shop")
    pid, org = project["id"], alice.org["id"]

    attempts = [
        await mallory.get(f"/api/v1/projects/{pid}"),
        await mallory.patch(f"/api/v1/projects/{pid}", json={"name": "pwned"}),
        await mallory.delete(f"/api/v1/projects/{pid}"),
        await mallory.post(f"/api/v1/projects/{pid}/restore"),
        await mallory.get(f"/api/v1/projects/{pid}/members"),
        await mallory.put(
            f"/api/v1/projects/{pid}/members/{mallory.id}", json={"role": "maintainer"}
        ),
        await mallory.get(f"/api/v1/orgs/{org}"),
        await mallory.patch(f"/api/v1/orgs/{org}", json={"name": "pwned"}),
        await mallory.get(f"/api/v1/orgs/{org}/members"),
        await mallory.patch(f"/api/v1/orgs/{org}/members/{alice.id}", json={"role": "viewer"}),
        await mallory.delete(f"/api/v1/orgs/{org}/members/{alice.id}"),
        await mallory.get("/api/v1/projects", params={"org_id": org}),
        await mallory.post(
            "/api/v1/projects", json={"organization_id": org, "name": "x", "mode": "build"}
        ),
    ]
    assert [r.status_code for r in attempts] == [404] * len(attempts)

    still = await alice.get(f"/api/v1/projects/{pid}")
    assert still.status_code == 200
    assert still.json()["name"] == "Secret Shop"
    mine = await mallory.get("/api/v1/projects")
    assert mine.json()["items"] == []


async def test_roles_inside_one_org(users: Users, db_urls: tuple[str, str]) -> None:
    """13 §1.3 effective roles and SC-07 permissions through the API."""
    owner = await users.register("owner@roles.test", "Roles Inc")
    viewer = await users.register("viewer@roles.test")
    member = await users.register("member@roles.test")
    for user, role in ((viewer, "viewer"), (member, "member")):
        await add_org_member(db_urls[1], owner.org_id, user.id, role)

    private = await _project(owner, "Private One")
    shared = await _project(owner, "Shared One", visibility="organization")

    # Org viewer: sees only organization-visible projects, read-only, cannot create.
    listed = await viewer.get("/api/v1/projects", params={"org_id": str(owner.org_id)})
    assert [p["name"] for p in listed.json()["items"]] == ["Shared One"]
    assert (await viewer.get(f"/api/v1/projects/{private['id']}")).status_code == 404
    as_viewer = await viewer.get(f"/api/v1/projects/{shared['id']}")
    assert as_viewer.json()["my_role"] == "viewer"
    assert (
        await viewer.patch(f"/api/v1/projects/{shared['id']}", json={"name": "x"})
    ).status_code == 403
    created = await viewer.post(
        "/api/v1/projects",
        json={"organization_id": str(owner.org_id), "name": "n", "mode": "build"},
    )
    assert created.status_code == 403

    # Explicit editor grant on the private project: visible, but PATCH needs maintainer.
    grant = await owner.put(
        f"/api/v1/projects/{private['id']}/members/{member.id}", json={"role": "editor"}
    )
    assert grant.status_code == 200
    as_editor = await member.get(f"/api/v1/projects/{private['id']}")
    assert as_editor.json()["my_role"] == "editor"
    assert (
        await member.patch(f"/api/v1/projects/{private['id']}", json={"name": "x"})
    ).status_code == 403

    # An org viewer with an explicit maintainer grant is still capped at viewer.
    await owner.put(
        f"/api/v1/projects/{private['id']}/members/{viewer.id}", json={"role": "maintainer"}
    )
    capped = await viewer.get(f"/api/v1/projects/{private['id']}")
    assert capped.json()["my_role"] == "viewer"

    members = await owner.get(f"/api/v1/projects/{private['id']}/members")
    roles = {m["user"]["email"]: (m["role"], m["implicit"]) for m in members.json()["items"]}
    assert roles["owner@roles.test"] == ("maintainer", False)
    assert roles["member@roles.test"] == ("editor", False)


async def test_org_member_role_rules(users: Users, db_urls: tuple[str, str]) -> None:
    owner = await users.register("own@members.test", "Members Co")
    admin = await users.register("adm@members.test")
    member = await users.register("mem@members.test")
    await add_org_member(db_urls[1], owner.org_id, admin.id, "admin")
    await add_org_member(db_urls[1], owner.org_id, member.id, "member")
    base = f"/api/v1/orgs/{owner.org_id}/members"

    # Admins manage roles below admin, but cannot create admins (SC-07).
    assert (await admin.patch(f"{base}/{member.id}", json={"role": "viewer"})).status_code == 200
    assert (await admin.patch(f"{base}/{member.id}", json={"role": "admin"})).status_code == 403
    assert (await owner.patch(f"{base}/{member.id}", json={"role": "admin"})).status_code == 200
    # Members cannot manage members at all.
    assert (await member.patch(f"{base}/{admin.id}", json={"role": "viewer"})).status_code == 403
    # The last owner can neither be demoted nor removed.
    assert (await owner.patch(f"{base}/{owner.id}", json={"role": "admin"})).status_code == 409
    assert (await owner.delete(f"{base}/{owner.id}")).status_code == 409
    # Anyone may leave.
    assert (await member.delete(f"{base}/{member.id}")).status_code == 204
    listed = await owner.get(base)
    assert {m["user"]["email"] for m in listed.json()["items"]} == {
        "own@members.test",
        "adm@members.test",
    }
