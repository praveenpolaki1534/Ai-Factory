"""An agent reads the features its task builds: each requirement the task names, in full, with
its acceptance criteria (they define done). The keys alone told it nothing."""

from __future__ import annotations

from typing import Any

from aifp.core.ids import uuid7
from tests.integration.conftest import owner_sql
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

INSERT = (
    "INSERT INTO project_requirements (id, organization_id, project_id, req_key, kind, title, "
    "description, priority, module_key, req_status, parent_id) VALUES (:id, :o, :p, :key, :kind, "
    ":title, :description, 'must', 'courses', :status, :parent)"
)


async def test_an_agent_reads_the_features_of_its_task(world: World) -> None:  # noqa: F811
    w = world
    feature, rejected = uuid7(), uuid7()
    rows = [
        (feature, "REQ-0001", "functional", "Create a course",
         "As an instructor, I want to create a course so that students can enrol.", "confirmed",
         None),
        (uuid7(), "AC-0001.1", "acceptance_criterion", "It is listed in the catalogue", "",
         "confirmed", feature),
        (uuid7(), "AC-0001.2", "acceptance_criterion", "Its slug is unique", "", "confirmed",
         feature),
        (rejected, "REQ-0002", "functional", "Rejected idea", "", "rejected", None),
    ]  # fmt: skip
    for id_, key, kind, title, description, status, parent in rows:
        await owner_sql(
            w.owner_url,
            INSERT,
            {
                "id": id_,
                "o": w.org,
                "p": w.project,
                "key": key,
                "kind": kind,
                "title": title,
                "description": description,
                "status": status,
                "parent": parent,
            },
        )
    await plan(w, task("courses", requirements=["REQ-0001", "REQ-0002"]))
    await w.execute("courses")  # the scripted model never reports: only its context matters

    first = w.provider.requests[0]
    seen = "\n".join(
        [*(b.text or "" for b in first.system), *(b.text or "" for b in first.messages[0].content)]
    )
    assert "Requirements: REQ-0001, REQ-0002" in seen
    assert "- REQ-0001 Create a course (priority must, module courses)" in seen
    assert "  As an instructor, I want to create a course so that students can enrol." in seen
    assert "  - AC-0001.1 It is listed in the catalogue" in seen
    assert "  - AC-0001.2 Its slug is unique" in seen
    assert "Rejected idea" not in seen  # a rejected requirement is not built
    assert '@pytest.mark.req("REQ-0012")' in seen


def _context(request: Any) -> str:
    """The system prompt and the first message a recorded model request carried."""
    return "\n".join(
        [
            *(b.text or "" for b in request.system),
            *(b.text or "" for b in request.messages[0].content),
        ]
    )


async def test_the_roles_that_build_screens_get_the_chosen_look(world: World) -> None:  # noqa: F811
    w = world
    await owner_sql(
        w.owner_url,
        "INSERT INTO project_brands (organization_id, project_id, app_name, theme_key) "
        "VALUES (:o, :p, 'Academy', 'scholar')",
        {"o": w.org, "p": w.project},
    )
    await plan(
        w,
        task("screens", role="frontend_dev", task_type="implement_frontend"),
        task("api", owned_paths=["api/**"]),
    )
    await w.execute("screens")
    screens = _context(w.provider.requests[0])
    assert "The application's look (chosen on the platform's Look and feel page):" in screens
    assert "- Theme: Royal Scholar." in screens
    assert "Source Serif 4 for headings, Lexend for body text" in screens
    assert "never hard-code a colour" in screens

    asked = len(w.provider.requests)
    await w.execute("api")
    assert "The application's look" not in _context(w.provider.requests[asked])
