"""A person's feature request on the scope page (aifp.agents.scope_requests): checked against the
scope and applied. Real PostgreSQL; the analyst's answer is scripted (no model is called)."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.agents import scope_requests as requests
from aifp.agents.scope import parse
from aifp.core.db import tenant_transaction
from aifp.core.objectstore import LocalObjectStore
from aifp.jobs.queue import Job
from aifp.jobs.worker import JobContext
from aifp.requirements import scope
from tests.integration.conftest import OBJECT_ROOT, Users, owner_sql
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures
    app_sessions,
    org_with_project,
    system_sessions,
)
from tests.integration.test_scope import ANSWER


class ScriptedAnalyst:
    """Answers every call with the decision it was given, and keeps the requests."""

    def __init__(self, answer: dict[str, Any]) -> None:
        self.answer = {
            "feature": 0,
            "reason": "",
            "title": "",
            "story": "",
            "description": "",
            "roles": [],
            "acceptance": [],
            "module": "",
            "module_name": "",
            "priority": "should",
            "size": "M",
            **answer,
        }
        self.calls: list[Any] = []

    async def call(self, context: Any, request: Any) -> Any:
        self.calls.append(request)
        return SimpleNamespace(
            response=SimpleNamespace(text=json.dumps(self.answer)), cost_usd=0.01
        )


async def proposed(users: Users, sessions: async_sessionmaker[AsyncSession], email: str) -> Any:
    user, project = await org_with_project(users, email)
    body = (await user.post(f"/api/v1/projects/{project}/scope/propose")).json()
    async with sessions() as s, tenant_transaction(s, user_id=None, org_id=user.org_id):
        await scope.store(
            s,
            organization_id=user.org_id,
            project_id=project,
            scope_id=UUID(body["id"]),
            proposal=parse(ANSWER, {}),
            cost_usd=0.1,
        )
    return user, project, UUID(body["id"])


async def check(
    user: Any, sessions: async_sessionmaker[AsyncSession], request_id: int, analyst: Any
) -> dict[str, Any]:
    """Run the request's job the way the worker would."""
    [row] = await owner_sql_rows(user, request_id)
    job = Job(request_id, user.org_id, "agents", requests.REQUEST_JOB, row, 1, 3, 0)
    ctx = JobContext(
        app_sessions=sessions, services={"object_store": LocalObjectStore(OBJECT_ROOT)}
    )
    return await requests.handle(ctx, analyst, job)


_DB: dict[str, str] = {}


async def owner_sql_rows(user: Any, request_id: int) -> list[dict[str, Any]]:
    rows = await owner_sql(
        _DB["owner"], "SELECT payload FROM jobs WHERE id = :i", {"i": request_id}
    )
    return [r[0] if isinstance(r[0], dict) else json.loads(r[0]) for r in rows]


def items(page: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {i["title"]: i for i in page["items"]}


async def test_a_request_is_checked_and_added_to_the_feature_it_belongs_to(
    users: Users,
    db_urls: tuple[str, str],
    app_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
) -> None:
    _DB["owner"] = db_urls[1]
    user, project, scope_id = await proposed(users, app_sessions, "ask@scope.test")
    base = f"/api/v1/projects/{project}/scope"

    sent = await user.post(
        f"{base}/{scope_id}/requests",
        json={"text": "  Instructors can copy an existing course,\nwith its lessons  "},
    )
    assert sent.status_code == 202, sent.text
    asked = sent.json()
    assert (asked["status"], asked["text"]) == (
        "checking",
        "Instructors can copy an existing course, with its lessons",
    )
    waiting = (await user.get(f"{base}/requests/{asked['id']}")).json()
    assert waiting["status"] == "checking"

    # The analyst finds the related feature: the request is added to it.
    analyst = ScriptedAnalyst(
        {
            "decision": "extend",
            "feature": 1,
            "reason": "Copying a course belongs to Create a course.",
            "title": "Copy a course",
            "description": "An instructor copies a course with its lessons as a new draft.",
            "acceptance": ["The copy has every lesson", "It is listed", "The copy is a draft"],
            "size": "L",
        }
    )
    outcome = await check(user, app_sessions, asked["id"], analyst)
    assert outcome["action"] == "extended"
    [call] = analyst.calls
    sent_text = json.dumps([str(b) for b in call.system]) + str(call.messages)
    assert "Instructors can copy an existing course, with its lessons" in sent_text
    assert "<untrusted_request>" in sent_text
    assert "[1] courses | release 1 | chosen | Create a course" in sent_text

    done = (await user.get(f"{base}/requests/{asked['id']}")).json()
    assert (done["status"], done["action"], done["title"]) == (
        "done",
        "extended",
        "Create a course",
    )
    # Only the criteria the feature did not have yet are added.
    assert done["added_acceptance"] == ["The copy has every lesson", "The copy is a draft"]
    course = items((await user.get(base)).json())["Create a course"]
    assert done["item_id"] == course["id"]
    assert course["acceptance"] == [
        "It is listed",
        "It has a slug",
        "The copy has every lesson",
        "The copy is a draft",
    ]
    assert course["size"] == "L"
    assert course["description"].endswith(
        "Added on request: An instructor copies a course with its lessons as a new draft."
    )

    # A request named exactly like a feature needs no model: the left-out feature is chosen.
    exact = (await user.post(f"{base}/{scope_id}/requests", json={"text": "audit LOG"})).json()
    outcome = await check(user, app_sessions, exact["id"], None)
    assert (outcome["action"], outcome["selected_now"]) == ("exists", True)
    assert items((await user.get(base)).json())["Audit log"]["selected"] is True

    # Not a feature: nothing changes, the reason is shown.
    bug = (await user.post(f"{base}/{scope_id}/requests", json={"text": "the page is slow"})).json()
    reason = "A slow page is a bug to report, not a feature of the product."
    await check(
        user,
        app_sessions,
        bug["id"],
        ScriptedAnalyst({"decision": "not_a_feature", "reason": reason}),
    )
    rejected = (await user.get(f"{base}/requests/{bug['id']}")).json()
    assert (rejected["action"], rejected["reason"]) == ("rejected", reason)
    assert len((await user.get(base)).json()["items"]) == 3

    # An answer that names no listed feature is not applied.
    odd = (await user.post(f"{base}/{scope_id}/requests", json={"text": "gradebook export"})).json()
    await check(
        user, app_sessions, odd["id"], ScriptedAnalyst({"decision": "extend", "feature": 9})
    )
    failed = (await user.get(f"{base}/requests/{odd['id']}")).json()
    assert failed["status"] == "failed"
    assert "names no listed feature" in failed["error"]

    # Another project's member cannot read the outcome.
    stranger = await users.register("stranger@scope.test", "Elsewhere")
    assert (await stranger.get(f"{base}/requests/{asked['id']}")).status_code == 404


async def test_requests_after_approval_respect_what_is_built(
    users: Users,
    db_urls: tuple[str, str],
    app_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
) -> None:
    user, project, scope_id = await proposed(users, app_sessions, "built@scope.test")
    base = f"/api/v1/projects/{project}/scope"
    by_title = items((await user.get(base)).json())
    approved = await user.post(
        f"{base}/{scope_id}/approve",
        json={
            "items": [
                {"id": by_title["Create a course"]["id"], "selected": True},
                {"id": by_title["Audit log"]["id"], "selected": True, "release_no": 2},
                {"id": by_title["AI course outline"]["id"], "selected": False},
            ]
        },
    )
    assert approved.status_code == 200, approved.text
    build = await user.post(
        f"/api/v1/projects/{project}/execute",
        json={"options": {"release": 1, "skip_plan_approval": True}},
    )
    assert build.status_code == 202, build.text
    # A built release is not offered.
    into_built = await user.post(
        f"{base}/{scope_id}/requests", json={"text": "Course tags", "release_no": 1}
    )
    assert into_built.status_code == 422

    async def decide(decision: dict[str, Any], target: str | None = None) -> dict[str, Any]:
        fields = {
            "reason": "",
            "title": "",
            "story": "",
            "description": "",
            "roles": [],
            "acceptance": [],
            "module": "general",
            "module_name": "General",
            "priority": "should",
            "size": "M",
            **decision,
            "target": UUID(by_title[target]["id"]) if target else None,
        }
        async with app_sessions() as s, tenant_transaction(s, user_id=None, org_id=user.org_id):
            return await requests.apply(
                s,
                project_id=project,
                scope_id=scope_id,
                decision=fields,
                wanted_release=None,
                words="asked",
            )

    # A built feature keeps its card: the change is a feature of the next release.
    copied = await decide(
        {
            "decision": "extend",
            "title": "Copy a course",
            "description": "An instructor copies a course",
            "acceptance": ["The copy has every lesson"],
        },
        "Create a course",
    )
    assert (copied["action"], copied["release_no"], copied["title"]) == (
        "extended",
        2,
        "Create a course: Copy a course",
    )
    # A feature no build has delivered grows in place, with its requirement.
    audited = await decide(
        {"decision": "extend", "description": "Exports as CSV", "acceptance": ["CSV export"]},
        "Audit log",
    )
    assert (audited["action"], audited["release_no"], audited["added_acceptance"]) == (
        "extended",
        2,
        ["CSV export"],
    )
    # A new module and feature, in the next release to build.
    paid = await decide(
        {
            "decision": "new",
            "title": "Pay for a course",
            "story": "As a student, I want to pay",
            "acceptance": ["A receipt is sent"],
            "module": "payments",
            "module_name": "Payments",
        }
    )
    assert (paid["action"], paid["release_no"], paid["module_key"]) == ("added", 2, "payments")
    # A left-out feature asked for again is chosen, after the built releases.
    chosen = await decide({"decision": "exists"}, "AI course outline")
    assert (chosen["action"], chosen["selected_now"], chosen["release_no"]) == ("exists", True, 2)

    page = (await user.get(base)).json()
    assert any(m["key"] == "payments" for m in page["modules"])
    after = items(page)
    assert after["Create a course"]["description"].endswith(
        "Extended in release 2: Create a course: Copy a course"
    )
    assert after["Create a course"]["release_no"] == 1
    rows = await owner_sql(
        db_urls[1],
        "SELECT req_key, title, req_status, release_no FROM project_requirements "
        "WHERE project_id = :p ORDER BY req_key",
        {"p": project},
    )
    assert [tuple(r) for r in rows] == [
        ("AC-0001.1", "It is listed", "confirmed", 1),
        ("AC-0001.2", "It has a slug", "confirmed", 1),
        ("AC-0002.1", "Every change is recorded", "confirmed", 2),
        ("AC-0002.2", "CSV export", "confirmed", 2),
        ("AC-0003.1", "The copy has every lesson", "confirmed", 2),
        ("AC-0004.1", "A receipt is sent", "confirmed", 2),
        ("REQ-0001", "Create a course", "confirmed", 1),
        ("REQ-0002", "Audit log", "confirmed", 2),
        ("REQ-0003", "Create a course: Copy a course", "confirmed", 2),
        ("REQ-0004", "Pay for a course", "confirmed", 2),
        ("REQ-0005", "AI course outline", "confirmed", 2),
    ]
    audit_description = await owner_sql(
        db_urls[1],
        "SELECT description FROM project_requirements WHERE project_id = :p "
        "AND title = 'Audit log'",
        {"p": project},
    )
    assert audit_description[0][0].endswith("Added on request: Exports as CSV")
