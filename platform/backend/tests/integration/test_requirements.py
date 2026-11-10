"""The requirements store and its API (13 §2.14, 05 §4.3): stable keys per kind, children and
links, filters and paging, user edits with versions and audit, conflict resolution, roles and
tenant isolation. Real PostgreSQL."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.core.db import tenant_transaction
from aifp.core.ids import uuid7
from aifp.requirements import service
from tests.integration.conftest import ApiUser, Users, add_org_member, owner_sql
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures
    app_sessions,
    org_with_project,
    system_sessions,
)


async def post(user: ApiUser, project: UUID, **body: Any) -> dict[str, Any]:
    response = await user.post(f"/api/v1/projects/{project}/requirements", json=body)
    assert response.status_code == 201, response.text
    created: dict[str, Any] = response.json()
    return created


async def test_requirements_keys_edits_and_isolation(
    users: Users,
    db_urls: tuple[str, str],
    app_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
) -> None:
    owner_url = db_urls[1]
    user, project = await org_with_project(users, "reqs@spec.test")
    base = f"/api/v1/projects/{project}/requirements"

    # Keys are stable and per kind; acceptance criteria hang off their parent's number.
    login = await post(user, project, title="Users can sign in", priority="must")
    story = await post(user, project, kind="user_story", title="As a user I reset my password")
    nfr = await post(user, project, kind="non_functional", title="p95 under 300 ms")
    ac1 = await post(
        user, project, kind="acceptance_criterion", title="Link expires", parent_id=story["id"]
    )
    ac2 = await post(
        user,
        project,
        kind="acceptance_criterion",
        title="Old password stops",
        parent_id=story["id"],
    )
    loose = await post(user, project, kind="acceptance_criterion", title="No parent")
    assert [r["req_key"] for r in (login, story, nfr, ac1, ac2, loose)] == [
        "REQ-0001",
        "US-0001",
        "REQ-0002",
        "AC-0001.1",
        "AC-0001.2",
        "AC-0001",
    ]
    assert (login["req_status"], login["impl_status"], login["version"], login["created_by"]) == (
        "draft",
        "not_implemented",
        1,
        "user",
    )
    nested = await user.post(
        base, json={"kind": "acceptance_criterion", "title": "x", "parent_id": ac1["id"]}
    )
    assert nested.status_code == 422

    # Agents write through the service, with their sources as traceability links.
    chunk_id = uuid7()
    async with app_sessions() as s, tenant_transaction(s, user_id=None, org_id=user.org_id):
        derived = await service.create(
            s,
            organization_id=user.org_id,
            project_id=project,
            kind="functional",
            title="List items",
            description="GET /items returns the items.",
            source_refs=[{"document_id": str(uuid7()), "chunk_id": str(chunk_id), "quote": "GET"}],
        )
        await service.add_link(
            s,
            organization_id=user.org_id,
            project_id=project,
            requirement_id=derived.id,
            relation="implemented_by",
            target_kind="file",
            target_ref="app/items.py@abc",
        )
        again = await service.add_link(
            s,
            organization_id=user.org_id,
            project_id=project,
            requirement_id=derived.id,
            relation="implemented_by",
            target_kind="file",
            target_ref="app/items.py@abc",
        )
    assert derived.req_key == "REQ-0003"
    detail = (await user.get(f"{base}/{derived.id}")).json()
    assert [(link["relation"], link["target_kind"]) for link in detail["links"]] == [
        ("derived_from", "document_chunk"),
        ("implemented_by", "file"),  # the same link is stored once
    ]
    assert detail["links"][0]["target_id"] == str(chunk_id)
    assert again is not None
    story_detail = (await user.get(f"{base}/{story['id']}")).json()
    assert [c["req_key"] for c in story_detail["children"]] == ["AC-0001.1", "AC-0001.2"]

    # Filters and paging by key.
    listed = (await user.get(base)).json()
    assert [r["req_key"] for r in listed["items"]] == [
        "AC-0001",
        "AC-0001.1",
        "AC-0001.2",
        "REQ-0001",
        "REQ-0002",
        "REQ-0003",
        "US-0001",
    ]
    must = (await user.get(base, params={"priority": "must"})).json()["items"]
    assert [r["req_key"] for r in must] == ["REQ-0001"]
    kinds = (await user.get(base, params={"kind": ["user_story", "non_functional"]})).json()
    assert [r["req_key"] for r in kinds["items"]] == ["REQ-0002", "US-0001"]
    found = (await user.get(base, params={"q": "password"})).json()["items"]
    assert [r["req_key"] for r in found] == ["AC-0001.2", "US-0001"]
    page = (await user.get(base, params={"limit": 3})).json()
    assert (len(page["items"]), page["next_cursor"]) == (3, "AC-0001.2")
    rest = (await user.get(base, params={"limit": 10, "cursor": page["next_cursor"]})).json()
    assert next(r["req_key"] for r in rest["items"]) == "REQ-0001"
    assert rest["next_cursor"] is None

    # A user edit increments the version and is audited; impl_status is not writable.
    edited = await user.patch(
        f"{base}/{login['id']}",
        json={"title": "Users sign in with email", "req_status": "confirmed"},
    )
    assert edited.status_code == 200, edited.text
    assert (edited.json()["title"], edited.json()["req_status"], edited.json()["version"]) == (
        "Users sign in with email",
        "confirmed",
        2,
    )
    same = await user.patch(f"{base}/{login['id']}", json={"title": "Users sign in with email"})
    assert same.json()["version"] == 2  # nothing changed
    assert (
        await user.patch(f"{base}/{login['id']}", json={"impl_status": "implemented"})
    ).status_code == 422
    assert (
        await user.patch(f"{base}/{login['id']}", json={"req_status": "duplicate"})
    ).status_code == 422
    [audit] = await owner_sql(
        owner_url, "SELECT details FROM audit_logs WHERE action = 'requirement.update'"
    )
    assert audit[0] == {"req_key": "REQ-0001", "changed": ["req_status", "title"]}

    # A conflict is resolved by keeping one requirement of its group.
    group = uuid7()
    await owner_sql(
        owner_url,
        "UPDATE project_requirements SET conflict_group_id = :g, req_status = 'conflicting' "
        "WHERE id IN (:a, :b)",
        {"g": group, "a": nfr["id"], "b": derived.id},
    )
    not_in_group = await user.patch(
        f"{base}/{login['id']}", json={"conflict_resolution": {"keep_id": login["id"]}}
    )
    assert not_in_group.status_code == 409
    wrong = await user.patch(
        f"{base}/{nfr['id']}", json={"conflict_resolution": {"keep_id": str(derived.id)}}
    )
    assert wrong.status_code == 422
    kept = await user.patch(
        f"{base}/{nfr['id']}", json={"conflict_resolution": {"keep_id": nfr["id"]}}
    )
    assert kept.json()["req_status"] == "confirmed"
    assert (await user.get(f"{base}/{derived.id}")).json()["req_status"] == "rejected"

    # Viewers read; they cannot write. Another tenant sees nothing.
    viewer = await users.register("viewer@spec.test", "Viewer Org")
    await add_org_member(owner_url, user.org_id, viewer.id, "member")
    granted = await user.put(
        f"/api/v1/projects/{project}/members/{viewer.id}", json={"role": "viewer"}
    )
    assert granted.status_code in {200, 201}, granted.text
    assert (await viewer.get(base)).status_code == 200
    assert (await viewer.post(base, json={"title": "nope"})).status_code == 403
    assert (
        await viewer.patch(f"{base}/{login['id']}", json={"priority": "could"})
    ).status_code == 403
    other, other_project = await org_with_project(users, "other@spec.test")
    assert (await other.get(base)).status_code == 404
    assert (await other.get(f"/api/v1/projects/{other_project}/requirements")).json()["items"] == []
    events = await owner_sql(
        owner_url,
        "SELECT type, count(*) FROM run_events WHERE type LIKE 'requirement.%' GROUP BY type "
        "ORDER BY type",
    )
    assert [tuple(e) for e in events] == [("requirement.created", 7), ("requirement.updated", 2)]
