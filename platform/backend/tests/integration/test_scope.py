"""Product scope: propose, review, approve, build a release. Real PostgreSQL; the analyst's
answer is stored directly (the model call is covered by the unit tests of its parser)."""

from __future__ import annotations

import asyncio
import json
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.agents import scope as analyst
from aifp.agents.scope import parse
from aifp.core.db import tenant_transaction
from aifp.jobs.worker import JobContext
from aifp.requirements import scope
from tests.integration.conftest import Users, owner_sql
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures
    app_sessions,
    org_with_project,
    system_sessions,
)
from tests.integration.test_usage_analytics import upload

ANSWER = """{
  "domain": "Learning management", "summary": "An LMS for schools.",
  "roles": [{"name": "Instructor", "description": "teaches"},
            {"name": "Administrator", "description": "runs the platform"}],
  "modules": [{"key": "courses", "name": "Courses", "purpose": "catalogue"},
              {"key": "admin", "name": "Administration", "purpose": "operations"}],
  "features": [
    {"module": "courses", "title": "Create a course", "story": "As an instructor...",
     "description": "", "roles": ["Instructor"], "acceptance": ["It is listed", "It has a slug"],
     "tier": "prd", "priority": "must", "size": "M", "rationale": "PRD 2.1", "sources": []},
    {"module": "admin", "title": "Audit log", "story": "As an administrator...",
     "description": "", "roles": ["Administrator"], "acceptance": ["Every change is recorded"],
     "tier": "standard", "priority": "should", "size": "S", "rationale": "Production apps",
     "sources": []},
    {"module": "courses", "title": "AI course outline", "story": "As an instructor...",
     "description": "", "roles": ["Instructor"], "acceptance": [], "tier": "extra",
     "priority": "could", "size": "L", "rationale": "Stand out", "sources": []}
  ]
}"""


async def test_a_scope_is_proposed_approved_and_built_by_release(
    users: Users,
    db_urls: tuple[str, str],
    app_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
) -> None:
    user, project = await org_with_project(users, "scope@product.test")
    base = f"/api/v1/projects/{project}/scope"

    empty = (await user.get(base)).json()
    assert (empty["id"], empty["items"]) == (None, [])
    started = await user.post(f"{base}/propose")
    assert started.status_code == 202, started.text
    body = started.json()
    assert (body["status"], body["version"]) == ("proposing", 1)
    again = (await user.post(f"{base}/propose")).json()
    assert again["id"] == body["id"]  # an open proposal is not started twice
    jobs = await owner_sql(
        db_urls[1], "SELECT payload ->> 'scope_id' FROM jobs WHERE job_type = 'propose_scope'"
    )
    assert [r[0] for r in jobs] == [body["id"]]

    # The worker's analyst answers (what propose() stores after its model call).
    async with app_sessions() as s, tenant_transaction(s, user_id=None, org_id=user.org_id):
        await scope.store(
            s,
            organization_id=user.org_id,
            project_id=project,
            scope_id=UUID(body["id"]),
            proposal=parse(ANSWER, {}),
            cost_usd=0.42,
        )
    proposed = (await user.get(base)).json()
    assert (proposed["status"], proposed["domain"], proposed["cost_usd"]) == (
        "proposed",
        "Learning management",
        "0.420000",
    )
    by_title = {i["title"]: i for i in proposed["items"]}
    assert [(i["tier"], i["selected"], i["release_no"]) for i in proposed["items"]] == [
        ("prd", True, 1),
        ("standard", False, 3),  # a standard "should" waits for a later release
        ("extra", False, 3),
    ]
    assert proposed["releases"] == {"1": {"features": 1, "tasks": 2, "cost_usd": 2.5}}

    # Building before approval names the missing step.
    early = await user.post(f"/api/v1/projects/{project}/execute", json={"options": {"release": 1}})
    assert early.status_code == 422, early.text

    choices: list[dict[str, Any]] = [
        {"id": by_title["Create a course"]["id"], "selected": True},
        {"id": by_title["Audit log"]["id"], "selected": True, "release_no": 1, "priority": "must"},
        {"id": by_title["AI course outline"]["id"], "selected": True, "release_no": 2},
    ]
    approved = await user.post(f"{base}/{body['id']}/approve", json={"items": choices})
    assert approved.status_code == 200, approved.text
    result = approved.json()
    assert result["status"] == "approved"
    assert all(i["requirement_id"] for i in result["items"])
    assert result["releases"] == {
        "1": {"features": 2, "tasks": 3, "cost_usd": 3.5},
        "2": {"features": 1, "tasks": 4, "cost_usd": 6.0},
    }
    twice = await user.post(f"{base}/{body['id']}/approve", json={"items": choices})
    assert twice.status_code == 409  # an approved scope is final; propose a new version

    rows = await owner_sql(
        db_urls[1],
        "SELECT req_key, kind, title, req_status, release_no, module_key FROM project_requirements "
        "WHERE project_id = :p ORDER BY req_key",
        {"p": project},
    )
    assert [tuple(r) for r in rows] == [
        ("AC-0001.1", "acceptance_criterion", "It is listed", "confirmed", 1, "courses"),
        ("AC-0001.2", "acceptance_criterion", "It has a slug", "confirmed", 1, "courses"),
        ("AC-0002.1", "acceptance_criterion", "Every change is recorded", "confirmed", 1, "admin"),
        ("REQ-0001", "functional", "Create a course", "confirmed", 1, "courses"),
        ("REQ-0002", "functional", "Audit log", "confirmed", 1, "admin"),
        ("REQ-0003", "functional", "AI course outline", "confirmed", 2, "courses"),
    ]

    # Release 1 is the request of the build; release 2 adds to it.
    async with app_sessions() as s, tenant_transaction(s, user_id=None, org_id=user.org_id):
        first = await scope.release_brief(s, project, 1)
        second = await scope.release_brief(s, project, 2)
        assert await scope.approved_releases(s, project) == [1, 2]
    assert first is not None
    assert "- REQ-0001 [courses] Create a course (must)" in first
    assert "- REQ-0002 [admin] Audit log (must)" in first
    assert "REQ-0003" not in first
    assert "Roles: Instructor, Administrator" in first
    assert second is not None
    assert "- REQ-0003 [courses] AI course outline (could)" in second
    assert "delivered 2 features already" in second

    build = await user.post(
        f"/api/v1/projects/{project}/execute",
        json={"options": {"release": 1, "skip_plan_approval": True}},
    )
    assert build.status_code == 202, build.text
    run = await owner_sql(
        db_urls[1],
        "SELECT params ->> 'release', params ->> 'prompt' FROM execution_runs WHERE id = :r",
        {"r": build.json()["id"]},
    )
    release, prompt = run[0]
    assert release == "1"
    assert prompt.startswith("Build release 1 of the approved product scope (Learning management)")


async def test_releases_no_build_has_started_can_be_planned_after_approval(
    users: Users,
    db_urls: tuple[str, str],
    app_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
) -> None:
    user, project = await org_with_project(users, "phases@product.test")
    base = f"/api/v1/projects/{project}/scope"
    body = (await user.post(f"{base}/propose")).json()
    async with app_sessions() as s, tenant_transaction(s, user_id=None, org_id=user.org_id):
        await scope.store(
            s,
            organization_id=user.org_id,
            project_id=project,
            scope_id=UUID(body["id"]),
            proposal=parse(ANSWER, {}),
            cost_usd=0.1,
        )
    by_title = {i["title"]: i for i in (await user.get(base)).json()["items"]}
    course, audit, ai = (
        by_title[t]["id"] for t in ("Create a course", "Audit log", "AI course outline")
    )
    approved = await user.post(
        f"{base}/{body['id']}/approve",
        json={
            "items": [
                {"id": course, "selected": True},
                {"id": audit, "selected": True, "release_no": 2},
                {"id": ai, "selected": False},
            ]
        },
    )
    assert approved.json()["built_through"] == 0
    plan = f"{base}/{body['id']}/releases"

    # The complex feature that was left out joins this phase; the audit log waits for release 3.
    moved = await user.post(
        plan, json={"items": [{"id": ai, "release_no": 1}, {"id": audit, "release_no": 3}]}
    )
    assert moved.status_code == 200, moved.text
    result = moved.json()
    assert [(i["title"], i["selected"], i["release_no"]) for i in result["items"]] == [
        ("Create a course", True, 1),
        ("Audit log", True, 3),
        ("AI course outline", True, 1),
    ]
    assert result["releases"] == {
        "1": {"features": 2, "tasks": 6, "cost_usd": 8.5},
        "3": {"features": 1, "tasks": 1, "cost_usd": 1.0},
    }
    rows = await owner_sql(
        db_urls[1],
        "SELECT req_key, title, req_status, release_no FROM project_requirements "
        "WHERE project_id = :p ORDER BY req_key",
        {"p": project},
    )
    assert [tuple(r) for r in rows] == [
        ("AC-0001.1", "It is listed", "confirmed", 1),
        ("AC-0001.2", "It has a slug", "confirmed", 1),
        ("AC-0002.1", "Every change is recorded", "confirmed", 3),  # moves with its feature
        ("REQ-0001", "Create a course", "confirmed", 1),
        ("REQ-0002", "Audit log", "confirmed", 3),
        ("REQ-0003", "AI course outline", "confirmed", 1),
    ]

    # Once release 1 is being built, it is fixed: nothing moves into it or out of it.
    build = await user.post(
        f"/api/v1/projects/{project}/execute",
        json={"options": {"release": 1, "skip_plan_approval": True}},
    )
    assert build.status_code == 202, build.text
    assert (await user.get(base)).json()["built_through"] == 1
    into_built = await user.post(plan, json={"items": [{"id": audit, "release_no": 1}]})
    assert into_built.status_code == 422
    assert "Release 1 is built or being built" in into_built.text
    out_of_built = await user.post(plan, json={"items": [{"id": course, "release_no": 2}]})
    assert out_of_built.status_code == 422
    assert "Create a course is in release 1" in out_of_built.text
    later = await user.post(plan, json={"items": [{"id": audit, "release_no": 2}]})
    assert later.status_code == 200, later.text
    assert {i["title"]: i["release_no"] for i in later.json()["items"]}["Audit log"] == 2


async def test_the_analyst_waits_for_the_documents_still_being_read(
    users: Users,
    db_urls: tuple[str, str],
    app_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A project created with its PRD asks for the scope at once: the proposal waits until the
    PRD is read (ingested, failed or rejected alike), and for no longer than its limit."""
    user, project = await org_with_project(users, "scope-wait@product.test")
    document = await upload(user, project, "prd.md", b"# Shop\n\nOrders.\n", "text/markdown")
    started = (await user.post(f"/api/v1/projects/{project}/scope/propose")).json()
    scope_id = UUID(started["id"])
    ctx = JobContext(app_sessions=app_sessions)
    monkeypatch.setattr(analyst, "INGEST_POLL_S", 0.01)

    async def mark(status: str) -> None:
        await owner_sql(
            db_urls[1],
            "UPDATE project_documents SET status = :s WHERE id = :d",
            {"s": status, "d": document},
        )

    await mark("extracting")
    assert await analyst._ingesting(ctx, user.org_id, scope_id) == 1

    async def read_soon() -> None:
        await asyncio.sleep(0.05)
        await mark("ingested")

    reading = asyncio.create_task(read_soon())
    await asyncio.wait_for(analyst.wait_for_documents(ctx, user.org_id, scope_id), timeout=10)
    await reading
    assert await analyst._ingesting(ctx, user.org_id, scope_id) == 0

    # A document that never finishes does not hold the proposal past the limit.
    await mark("indexing")
    monkeypatch.setattr(analyst, "INGEST_WAIT_S", 0.05)
    await asyncio.wait_for(analyst.wait_for_documents(ctx, user.org_id, scope_id), timeout=10)
    assert await analyst._ingesting(ctx, user.org_id, scope_id) == 1


async def test_a_large_proposal_gets_phases_of_a_sensible_size(
    users: Users,
    app_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
) -> None:
    """A phase the analyst made too large becomes consecutive phases in build order, the
    foundation first, and the later phases move up (aifp.requirements.phases)."""
    user, project = await org_with_project(users, "scope-phases@product.test")
    base = f"/api/v1/projects/{project}/scope"
    body = (await user.post(f"{base}/propose")).json()
    modules = [
        {"key": "boards", "name": "Boards", "purpose": "work", "release": 1},
        {"key": "accounts", "name": "Accounts", "purpose": "sign in", "release": 1},
        {"key": "reports", "name": "Reports", "purpose": "insight", "release": 2},
    ]

    def feature(title: str, module: str, release: int) -> dict[str, Any]:
        return {
            "module": module, "title": title, "story": f"As a user, I want {title}.",
            "description": "", "roles": [], "acceptance": [f"{title} works"], "tier": "prd",
            "priority": "must", "size": "S", "rationale": "PRD", "sources": [],
            "release": release,
        }  # fmt: skip

    features = [feature(f"Board feature {n:02d}", "boards", 1) for n in range(1, 31)]
    features += [feature("Sign in", "accounts", 1), feature("Reset a password", "accounts", 1)]
    features += [feature(f"Report {n}", "reports", 2) for n in range(1, 4)]
    answer = {
        "domain": "Boards",
        "summary": "Kanban boards.",
        "roles": [],
        "modules": modules,
        "features": features,
    }
    async with app_sessions() as s, tenant_transaction(s, user_id=None, org_id=user.org_id):
        await scope.store(
            s,
            organization_id=user.org_id,
            project_id=project,
            scope_id=UUID(body["id"]),
            proposal=parse(json.dumps(answer), {}),
            cost_usd=0.1,
        )
    proposed = (await user.get(base)).json()
    assert proposed["max_phase_features"] == 25
    phase_of = {i["title"]: i["release_no"] for i in proposed["items"]}
    assert (phase_of["Sign in"], phase_of["Reset a password"]) == (1, 1)  # the foundation first
    assert phase_of["Board feature 23"] == 1
    assert phase_of["Board feature 24"] == 2  # past the cap, in order
    assert {phase_of[f"Report {n}"] for n in range(1, 4)} == {3}  # the later phase moved up
    assert {r: v["features"] for r, v in proposed["releases"].items()} == {
        "1": 25,
        "2": 7,
        "3": 3,
    }
    assert [m["release"] for m in proposed["modules"]] == [1, 1, 3]
    assert len(proposed["items"]) == 35  # no feature lost or split


async def test_the_ranked_essentials_start_selected_with_their_fields(
    users: Users,
    app_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
) -> None:
    """A person who approves the default gets the PRD plus the few essentials the analyst
    ranked, in their module's first phase; the other standard and extra features are offered."""
    user, project = await org_with_project(users, "scope-essentials@product.test")
    base = f"/api/v1/projects/{project}/scope"
    body = (await user.post(f"{base}/propose")).json()

    def feature(title: str, tier: str, size: str, essential: int, **extra: Any) -> dict[str, Any]:
        return {
            "module": "patients", "title": title, "story": f"As a receptionist, I want {title}.",
            "description": f"{title}.", "roles": ["Receptionist"], "acceptance": [f"{title} works"],
            "tier": tier, "priority": "should", "size": size, "rationale": "Clinics need it",
            "sources": [], "release": 3 if tier != "prd" else 1, "essential": essential,
            "fields": [], **extra,
        }  # fmt: skip

    answer = {
        "domain": "Clinic appointments",
        "summary": "Appointments for a clinic.",
        "roles": [{"name": "Receptionist", "description": "books"}],
        "modules": [{"key": "patients", "name": "Patients", "purpose": "records", "release": 1}],
        "essentials": [{"module": "patients", "title": "Patient search", "why": "found fast"}],
        "features": [
            feature(
                "Register a patient", "prd", "M", 0,
                fields=["Full name (text, required)", "Mobile number (phone, required, +91)"],
            ),
            feature("Patient search", "standard", "S", 1),
            feature("Activity history", "standard", "S", 2),
            feature("Bulk SMS", "standard", "L", 3),  # too large to start selected
            feature("CSV import", "standard", "M", 0),
            feature("AI triage", "extra", "L", 0),
        ],
    }  # fmt: skip
    async with app_sessions() as s, tenant_transaction(s, user_id=None, org_id=user.org_id):
        await scope.store(
            s,
            organization_id=user.org_id,
            project_id=project,
            scope_id=UUID(body["id"]),
            proposal=parse(json.dumps(answer), {}),
            cost_usd=0.1,
        )
    proposed = (await user.get(base)).json()
    assert [(i["title"], i["selected"], i["release_no"]) for i in proposed["items"]] == [
        ("Register a patient", True, 1),
        ("Patient search", True, 1),
        ("Activity history", True, 1),
        ("Bulk SMS", False, 3),
        ("CSV import", False, 3),
        ("AI triage", False, 3),
    ]
    by_title = {i["title"]: i for i in proposed["items"]}
    assert by_title["Patient search"]["rationale"] == "Recommended essential 1: Clinics need it"
    assert by_title["Register a patient"]["description"] == (
        "Register a patient.\n\nFields: Full name (text, required); "
        "Mobile number (phone, required, +91)"
    )
    assert proposed["releases"] == {"1": {"features": 3, "tasks": 4, "cost_usd": 4.5}}
