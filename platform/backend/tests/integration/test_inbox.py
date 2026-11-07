"""The project inbox (13 §2.13): human questions (04 §9.4) and plan approvals (08 §A12), end to end
through the API with scripted agents. No real model is called."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.agents.planner import apply_plan
from aifp.agents.runtime import Outcome
from aifp.core.db import tenant_transaction
from aifp.orchestrator import approvals
from aifp.orchestrator.models import ExecutionRun
from aifp.orchestrator.plan import validate
from tests.integration.conftest import ApiUser, Users, add_org_member, owner_sql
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
from tests.integration.test_followups import report, request_text


def ask(question: str, *, default: str | None = None) -> tuple[str, dict[str, Any]]:
    body: dict[str, Any] = {
        "question": question,
        "options": [{"id": "pg", "label": "PostgreSQL"}, {"id": "lite", "label": "SQLite"}],
        "impact": "Changes the database layer.",
    }
    if default is not None:
        body["default_option"] = default
    return ("human.ask", body)


def owner(w: World) -> ApiUser:
    assert w.user is not None
    return w.user


def base(w: World) -> str:
    return f"/api/v1/projects/{w.project}"


async def count(w: World, sql: str, **params: Any) -> int:
    return int((await owner_sql(w.owner_url, sql, params))[0][0])


async def test_a_question_is_answered_and_the_task_resumes_with_it(world: World) -> None:  # noqa: F811
    w = world
    await plan(w, task("db", owned_paths=["app/db.py"]))
    w.provider.turns = [[ask("PostgreSQL or SQLite?", default="lite")]]
    assert await w.execute("db") is Outcome.NEEDS_HUMAN_INPUT
    listed = await owner(w).get(f"{base(w)}/questions", params={"status": "open"})
    assert listed.status_code == 200, listed.text
    [question] = listed.json()["items"]
    assert (question["task_key"], question["default_option"], question["impact"]) == (
        "db", "lite", "Changes the database layer.",
    )  # fmt: skip
    assert [o["id"] for o in question["options"]] == ["pg", "lite"]
    url = f"{base(w)}/questions/{question['id']}/answer"

    unknown = await owner(w).post(url, json={"option_id": "mysql"})
    assert unknown.status_code == 422, unknown.text
    assert (await owner(w).post(url, json={})).status_code == 422
    answered = await owner(w).post(url, json={"option_id": "pg", "text": "Use the managed one."})
    assert answered.status_code == 200, answered.text
    assert answered.json()["status"] == "answered"
    assert answered.json()["answer"] == {
        "option_id": "pg", "text": "Use the managed one.", "by_default": False,
    }  # fmt: skip
    assert (await owner(w).post(url, json={"option_id": "pg"})).status_code == 409

    db = await w.task("db")
    assert (db.status, db.max_attempts) == ("ready", 4)  # the next attempt is not counted
    events = "SELECT count(*) FROM run_events WHERE type IN ('question.asked', 'question.answered')"
    assert await count(w, events) == 2
    assert await count(w, "SELECT count(*) FROM audit_logs WHERE action = 'question.answered'") == 1

    await w.tick()
    first = len(w.provider.requests)
    w.provider.turns = [
        [("fs.write_new", {"path": "app/db.py", "content": "ENGINE = 'postgresql'\n"})],
        [report("Database.", ["app/db.py"])],
    ]
    assert await w.execute("db") is Outcome.REPORTED
    seen = request_text(w.provider.requests[first])
    assert "Answers to your questions (04 §9.4):" in seen
    assert "- Q: PostgreSQL or SQLite?" in seen
    assert "  A: PostgreSQL — Use the managed one." in seen
    await w.tick()
    assert (await w.task("db")).status == "completed"


async def test_defaults_answer_beyond_the_limit_and_questions_expire(world: World) -> None:  # noqa: F811
    w = world
    await plan(w, *(task(f"t{i}", owned_paths=[f"app/t{i}.py"]) for i in range(4)))
    for i in range(3):  # three open questions: the run's limit
        w.provider.turns = [[ask(f"Question {i}?")]]
        assert await w.execute(f"t{i}") is Outcome.NEEDS_HUMAN_INPUT
    w.provider.turns = [[ask("Which database for t3?", default="lite")]]
    assert await w.execute("t3") is Outcome.NEEDS_HUMAN_INPUT
    t3 = await w.task("t3")
    assert t3.status == "ready"  # answered with its default at once
    assert t3.spec["answers"][0] | {"question": ""} == {
        "question": "", "option_id": "lite", "label": "SQLite", "text": None, "by": "default",
    }  # fmt: skip
    decision = await owner_sql(
        w.owner_url, "SELECT content FROM project_memory WHERE kind = 'decision' AND is_current"
    )
    assert '"title":"Which database for t3?"' in decision[0][0].replace(": ", ":")
    by_default = await owner_sql(
        w.owner_url, "SELECT answer->>'by_default' FROM human_questions WHERE status = 'answered'"
    )
    assert by_default[0][0] == "true"

    t0 = await w.task("t0")
    await owner_sql(
        w.owner_url,
        "UPDATE human_questions SET expires_at = now() - interval '1 minute' WHERE task_id = :t",
        {"t": t0.id},
    )
    await w.tick()
    t0 = await w.task("t0")
    assert (t0.status, t0.blocked_reason) == ("blocked", "question_timeout")
    states = await owner_sql(
        w.owner_url, "SELECT status FROM human_questions WHERE task_id = :t", {"t": t0.id}
    )
    assert states[0][0] == "expired"


async def apply(w: World) -> ExecutionRun:
    """What the planner job does with a validated plan for this build run."""
    graph = {"schema_version": 1, "tasks": [task("items")], "checkpoints": []}
    async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.org):
        run = await s.scalar(
            select(ExecutionRun).where(ExecutionRun.id == w.run_id).with_for_update()
        )
        assert run is not None
        await apply_plan(s, run, validate(graph), [])
        return run


async def require_approval(w: World) -> None:
    await owner_sql(
        w.owner_url,
        "UPDATE projects SET settings = '{\"require_plan_approval\": true}' WHERE id = :p",
        {"p": w.project},
    )


async def test_a_plan_waits_for_approval_then_runs(world: World, users: Users) -> None:  # noqa: F811
    w = world
    async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.org):
        run = await s.scalar(select(ExecutionRun).where(ExecutionRun.id == w.run_id))
        assert run is not None
        assert not await approvals.plan_approval_required(s, run)  # off for build by default
    await require_approval(w)
    assert (await apply(w)).status == "waiting_approval"
    await w.tick()
    assert (await w.task("items")).status == "pending"  # nothing is dispatched while waiting
    project = await owner_sql(w.owner_url, "SELECT status FROM projects WHERE id = :p",
                              {"p": w.project})  # fmt: skip
    assert project[0][0] == "paused"

    [approval] = (await owner(w).get(f"{base(w)}/approvals")).json()["items"]
    assert (approval["kind"], approval["status"], approval["required_role"]) == (
        "plan", "pending", "editor",
    )  # fmt: skip
    assert [t["key"] for t in approval["details"]["tasks"]] == ["items"]
    assert len(approval["payload_sha256"]) == 64
    url = f"{base(w)}/approvals/{approval['id']}"

    viewer = await users.register("viewer@inbox.test", "Elsewhere")
    await add_org_member(w.owner_url, w.org, viewer.id, "member")
    granted = await owner(w).put(f"{base(w)}/members/{viewer.id}", json={"role": "viewer"})
    assert granted.status_code in {200, 201}, granted.text
    assert (await viewer.get(url)).status_code == 200
    assert (await viewer.post(f"{url}/approve", json={})).status_code == 403
    assert (await viewer.post(f"{base(w)}/questions/{approval['id']}/answer",
                              json={"text": "x"})).status_code == 403  # fmt: skip

    stale = await owner(w).post(f"{url}/approve", json={"payload_sha256": "0" * 64})
    assert stale.status_code == 409, stale.text
    approved = await owner(w).post(
        f"{url}/approve", json={"payload_sha256": approval["payload_sha256"], "note": "Looks good."}
    )
    assert approved.status_code == 200, approved.text
    body = approved.json()
    assert (body["status"], body["decided_by"], body["decision_note"]) == (
        "approved", str(owner(w).id), "Looks good.",
    )  # fmt: skip
    assert (await owner(w).post(f"{url}/reject", json={})).status_code == 409  # decided already

    await w.tick()
    assert (await w.task("items")).status == "running"
    assert await count(w, "SELECT count(*) FROM audit_logs WHERE action = 'approval.approved'") == 1
    decided = "SELECT count(*) FROM run_events WHERE type = 'approval.decided'"
    assert await count(w, decided) == 1


async def test_a_rejected_plan_cancels_the_run(world: World) -> None:  # noqa: F811
    w = world
    await require_approval(w)
    await apply(w)
    [approval] = (await owner(w).get(f"{base(w)}/approvals")).json()["items"]
    rejected = await owner(w).post(
        f"{base(w)}/approvals/{approval['id']}/reject", json={"note": "Wrong scope."}
    )
    assert rejected.status_code == 200, rejected.text
    await w.tick()
    rows = await owner_sql(w.owner_url, "SELECT status, cancel_reason FROM execution_runs")
    assert tuple(rows[0]) == ("cancelled", "plan_rejected")
    assert (await w.task("items")).status == "cancelled"


async def test_an_expired_approval_counts_as_a_rejection(
    world: World,  # noqa: F811
    system_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
) -> None:
    w = world
    await require_approval(w)
    await apply(w)
    await owner_sql(w.owner_url, "UPDATE approvals SET expires_at = now() - interval '1 minute'")
    async with system_sessions() as s, s.begin():
        assert await approvals.expire(s) == 1  # the worker's maintenance task
    await w.tick()
    rows = await owner_sql(
        w.owner_url,
        "SELECT r.status, r.cancel_reason, a.status FROM execution_runs r "
        "JOIN approvals a ON a.run_id = r.id",
    )
    assert tuple(rows[0]) == ("cancelled", "plan_approval_expired", "expired")
