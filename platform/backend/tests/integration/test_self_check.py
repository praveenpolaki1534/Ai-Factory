"""A task checks its own work before it reports (aifp.scorecard.selfcheck, 04 §10.8): the
readiness findings on the lines it wrote go back to its agent once, in the same attempt. Scripted
agents; no model is called."""

from __future__ import annotations

from aifp.agents.runtime import Outcome
from tests.integration.conftest import owner_sql
from tests.integration.test_agent_runtime import (  # noqa: F401 - fixtures
    World,
    plan,
    task,
    workspace,
    world,
)
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures used by `world`
    app_sessions,
    system_sessions,
)
from tests.integration.test_followups import patch, report

RAW = (
    "export function Lesson({ body }: { body: string }) {\n"
    "  return <div dangerouslySetInnerHTML={{ __html: body }} />;\n"
    "}\n"
)
SAFE = "<div>{body}</div>"
SCREEN = task(
    "lesson",
    role="frontend_dev",
    task_type="implement_frontend",
    owned_paths=["frontend/**"],
)


async def checked(w: World) -> None:
    """The project's default, which the scripted world turns off for the other tests."""
    await owner_sql(
        w.owner_url,
        "UPDATE projects SET settings = settings || CAST(:s AS jsonb) WHERE id = :p",
        {"p": w.project, "s": '{"readiness": {"self_check": true}}'},
    )


async def errors(w: World) -> list[tuple[str, str]]:
    rows = await owner_sql(
        w.owner_url,
        "SELECT tool_name, content->>'error' FROM agent_messages "
        "WHERE type = 'tool_result' AND is_error ORDER BY seq",
    )
    return [(r[0], r[1]) for r in rows]


async def test_a_task_fixes_the_findings_in_its_own_code_before_it_is_done(
    world: World,  # noqa: F811
) -> None:
    w = world
    await checked(w)
    await plan(w, SCREEN)
    w.provider.turns = [
        [("fs.write_new", {"path": "frontend/src/Lesson.tsx", "content": RAW})],
        [report("The lesson screen.", ["frontend/src/Lesson.tsx"])],
        # Told what to fix, where: the agent fixes it and reports again.
        [
            patch(
                "frontend/src/Lesson.tsx",
                RAW,
                "<div dangerouslySetInnerHTML={{ __html: body }} />",
                SAFE,
            )
        ],
        [report("The lesson screen, its text shown as text.", ["frontend/src/Lesson.tsx"])],
    ]
    assert await w.execute("lesson") is Outcome.REPORTED
    assert await errors(w) == [("task.report", "readiness_findings")]
    [told] = await owner_sql(
        w.owner_url,
        "SELECT content->>'message' FROM agent_messages WHERE type = 'tool_result' AND is_error",
    )
    assert "Rich text is sanitized before it is shown (failing)" in told[0]
    assert "Where: frontend/src/Lesson.tsx:2" in told[0]
    assert "Fix: Show rich text through a sanitizer" in told[0]
    lesson = await w.task("lesson")
    assert lesson.status == "completed"


async def test_the_task_is_asked_once(world: World) -> None:  # noqa: F811
    """A finding left as it is (the agent says why) does not hold the task: the check runs once
    per attempt, and the report after it is accepted."""
    w = world
    await checked(w)
    await plan(w, SCREEN)
    w.provider.turns = [
        [("fs.write_new", {"path": "frontend/src/Lesson.tsx", "content": RAW})],
        [report("The lesson screen.", ["frontend/src/Lesson.tsx"])],
        [report("Kept: the body is our own static HTML.", ["frontend/src/Lesson.tsx"])],
    ]
    assert await w.execute("lesson") is Outcome.REPORTED
    assert await errors(w) == [("task.report", "readiness_findings")]


async def test_code_it_did_not_write_is_not_its_problem(world: World) -> None:  # noqa: F811
    """Only the lines the task wrote count: clean code passes at the first report, and a role
    that writes no code is never checked."""
    w = world
    await checked(w)
    clean = "export function Lesson({ body }: { body: string }) {\n  return <p>{body}</p>;\n}\n"
    await plan(w, SCREEN)
    w.provider.turns = [
        [("fs.write_new", {"path": "frontend/src/Lesson.tsx", "content": clean})],
        [report("The lesson screen.", ["frontend/src/Lesson.tsx"])],
    ]
    assert await w.execute("lesson") is Outcome.REPORTED
    assert await errors(w) == []


async def test_a_project_can_turn_the_check_off(world: World) -> None:  # noqa: F811
    """settings.readiness.self_check: false (as the scripted world sets it): reported as is."""
    w = world
    await plan(w, SCREEN)
    w.provider.turns = [
        [("fs.write_new", {"path": "frontend/src/Lesson.tsx", "content": RAW})],
        [report("The lesson screen.", ["frontend/src/Lesson.tsx"])],
    ]
    assert await w.execute("lesson") is Outcome.REPORTED
    assert await errors(w) == []
