"""Budgets during a run (07 §7.6, 08 §A12 ``budget_overrun``, 02 AS-08), end to end with scripted
agents and the real gateway, budget manager and approvals API. No real model is called."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from aifp.agents.runtime import Outcome
from aifp.core.db import tenant_transaction
from aifp.orchestrator import service
from aifp.orchestrator.plan import validate
from tests.integration.conftest import ApiUser, owner_sql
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
from tests.integration.test_followups import report

API = "ITEMS: list[str] = []\n"


def owner(w: World) -> ApiUser:
    assert w.user is not None
    return w.user


def base(w: World) -> str:
    return f"/api/v1/projects/{w.project}"


async def count(w: World, sql: str, **params: Any) -> int:
    return int((await owner_sql(w.owner_url, sql, params))[0][0])


async def use_up(w: World, *, policy: str = "pause_for_approval") -> None:
    """The project budget has nothing left (07 §7.6 at 100%)."""
    await owner_sql(
        w.owner_url,
        "UPDATE budgets SET limit_usd = :l, spent_usd = :l, policy = :p "
        "WHERE scope_type = 'project' AND scope_id = :project",
        {"l": Decimal("0.010000"), "p": policy, "project": w.project},
    )


async def run_row(w: World) -> tuple[Any, ...]:
    rows = await owner_sql(
        w.owner_url,
        "SELECT r.status, r.paused_reason, p.status FROM execution_runs r "
        "JOIN projects p ON p.id = r.project_id WHERE r.id = :r",
        {"r": w.run_id},
    )
    return tuple(rows[0])


async def project_limit(w: World) -> Decimal:
    rows = await owner_sql(
        w.owner_url,
        "SELECT limit_usd FROM budgets WHERE scope_type = 'project' AND scope_id = :p",
        {"p": w.project},
    )
    return Decimal(rows[0][0])


async def test_pause_for_approval_waits_until_a_maintainer_raises_the_budget(world: World) -> None:  # noqa: F811
    w = world
    await plan(w, task("api", owned_paths=["app/api.py"]))
    assert (await w.task("api")).status == "running"
    await use_up(w)
    usage = await count(w, "SELECT count(*) FROM model_usage")

    assert await w.execute("api") is Outcome.BUDGET_DENIED
    api = await w.task("api")
    assert (api.status, api.wait_reason, api.attempt_count) == ("waiting", "approval", 0)
    assert (api.last_error or {})["error_class"] == "budget_denied"
    assert await count(w, "SELECT count(*) FROM model_usage") == usage  # no call was made
    assert await run_row(w) == ("waiting_approval", "budget", "paused")
    states = await owner_sql(w.owner_url, "SELECT status FROM agent_executions")
    assert [s[0] for s in states] == ["budget_denied"]

    [approval] = (await owner(w).get(f"{base(w)}/approvals")).json()["items"]
    assert (approval["kind"], approval["status"], approval["required_role"]) == (
        "budget_overrun", "pending", "maintainer",
    )  # fmt: skip
    details = approval["details"]
    assert (details["scope"], details["policy"], details["limit_usd"], details["spent_usd"]) == (
        "project", "pause_for_approval", "0.010000", "0.010000",
    )  # fmt: skip
    assert details["tasks"] == {"completed": 0, "remaining": 1}
    assert details["suggested_increase_usd"] == "5.000000"
    assert details["estimate_to_completion_usd"] is None
    exhausted = await owner_sql(
        w.owner_url,
        "SELECT payload->>'policy', payload->>'approval_id', payload->>'scope_type' "
        "FROM run_events "
        "WHERE type = 'budget.exhausted'",
    )
    assert [tuple(r) for r in exhausted] == [("pause_for_approval", approval["id"], "project")]

    await w.tick()  # nothing is dispatched while the run waits
    assert (await w.task("api")).status == "waiting"

    url = f"{base(w)}/approvals/{approval['id']}"
    missing = await owner(w).post(f"{url}/approve", json={})
    assert missing.status_code == 422, missing.text
    too_small = await owner(w).post(f"{url}/approve", json={"increase_usd": "0"})
    assert too_small.status_code == 422, too_small.text
    assert (await owner(w).get(url)).json()["status"] == "pending"  # nothing changed
    approved = await owner(w).post(
        f"{url}/approve",
        json={"increase_usd": "10", "payload_sha256": approval["payload_sha256"]},
    )
    assert approved.status_code == 200, approved.text
    assert await project_limit(w) == Decimal("10.010000")
    updates = await owner_sql(
        w.owner_url,
        "SELECT details->>'via', details->>'limit_usd' FROM audit_logs "
        "WHERE action = 'budget.update'",
    )
    assert [tuple(r) for r in updates] == [("budget_overrun", "10.010000")]
    approved_audit = await owner_sql(
        w.owner_url,
        "SELECT details->>'increase_usd' FROM audit_logs WHERE action = 'approval.approved'",
    )
    assert approved_audit[0][0] == "10"
    assert await run_row(w) == ("running", None, "paused")
    assert (await w.task("api")).status == "ready"

    await w.tick()
    api = await w.task("api")
    assert (api.status, api.attempt_count) == ("running", 1)  # the refused attempt was given back
    w.provider.turns = [
        [("fs.write_new", {"path": "app/api.py", "content": API})],
        [report("The API module.", ["app/api.py"])],
    ]
    assert await w.execute("api") is Outcome.REPORTED
    await w.tick()
    assert (await w.task("api")).status == "completed"
    assert (await run_row(w))[0] == "completed"


async def test_stop_exhausts_the_run_until_the_budget_is_raised(world: World) -> None:  # noqa: F811
    w = world
    await plan(w, task("api", owned_paths=["app/api.py"]))
    await use_up(w, policy="stop")

    assert await w.execute("api") is Outcome.BUDGET_DENIED
    api = await w.task("api")
    assert (api.status, api.attempt_count) == ("ready", 0)
    assert await run_row(w) == ("budget_exhausted", "budget", "paused")
    assert await count(w, "SELECT count(*) FROM approvals") == 0
    await w.tick()
    assert (await w.task("api")).status == "ready"  # a suspended run dispatches nothing

    resume = f"{base(w)}/runs/{w.run_id}/resume"
    refused = await owner(w).post(resume)
    assert refused.status_code == 402, refused.text
    assert refused.json()["code"] == "budget_exhausted"
    raised = await owner(w).put(f"{base(w)}/budget", json={"limit_usd": "10"})
    assert raised.status_code == 200, raised.text
    resumed = await owner(w).post(resume)
    assert resumed.status_code == 202, resumed.text
    await w.tick()
    assert (await w.task("api")).status == "running"


async def test_a_used_up_budget_stops_dispatch_and_a_rejection_exhausts_the_run(
    world: World,  # noqa: F811
) -> None:
    w = world
    graph = {"schema_version": 1, "tasks": [task("alpha"), task("beta")], "checkpoints": []}
    async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.org):
        run = await service.get_run(s, w.project, w.run_id, lock=True)
        await service.insert_plan(s, run, validate(graph))
    await use_up(w)
    await w.tick()
    assert await run_row(w) == ("waiting_approval", "budget", "paused")
    assert {(await w.task(k)).status for k in ("alpha", "beta")} <= {"pending", "ready"}
    jobs = "SELECT count(*) FROM jobs WHERE job_type = 'task_execute'"
    assert await count(w, jobs) == 0

    [approval] = (await owner(w).get(f"{base(w)}/approvals")).json()["items"]
    assert approval["details"]["tasks"] == {"completed": 0, "remaining": 2}
    rejected = await owner(w).post(
        f"{base(w)}/approvals/{approval['id']}/reject", json={"note": "Not this month."}
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "rejected"
    increase = await owner(w).post(
        f"{base(w)}/approvals/{approval['id']}/approve", json={"increase_usd": "1"}
    )
    assert increase.status_code == 409  # decided already
    assert await run_row(w) == ("budget_exhausted", "budget", "paused")
    await w.tick()
    assert await count(w, jobs) == 0


async def test_task_and_retry_budgets_block_only_their_task(world: World) -> None:  # noqa: F811
    w = world
    await plan(w, task("alpha", owned_paths=["app/a.py"]), task("beta", owned_paths=["app/b.py"]))
    a, b = await w.task("alpha"), await w.task("beta")
    insert = (
        "INSERT INTO budgets (id, organization_id, project_id, scope_type, scope_id, "
        "parent_budget_id, period, limit_tokens, spent_tokens, retry_spent_tokens, policy) "
        "SELECT gen_random_uuid(), organization_id, project_id, 'task', :t, id, 'lifetime', "
        "400000, :spent, :retry, 'stop' FROM budgets "
        "WHERE scope_type = 'project' AND scope_id = :p"
    )
    await owner_sql(w.owner_url, insert, {"t": a.id, "spent": 400_000, "retry": 0, "p": w.project})
    await owner_sql(w.owner_url, insert, {"t": b.id, "spent": 0, "retry": 120_000, "p": w.project})

    assert await w.execute("alpha") is Outcome.BUDGET_DENIED
    a = await w.task("alpha")
    assert (a.status, a.blocked_reason) == ("blocked", "task_budget_exhausted")

    await owner_sql(  # a second attempt: retries may use 30% of the task budget (07 §7.5)
        w.owner_url, "UPDATE execution_tasks SET attempt_count = 2 WHERE id = :t", {"t": b.id}
    )
    assert await w.execute("beta") is Outcome.BUDGET_DENIED
    b = await w.task("beta")
    assert (b.status, b.blocked_reason) == ("blocked", "retry_budget_exhausted")
    assert (await run_row(w))[0] == "running"  # the run itself still has budget
    assert await count(w, "SELECT count(*) FROM approvals") == 0

    # A person's retry may use the task's whole limit (its limit itself is unchanged).
    retried = await owner(w).post(f"{base(w)}/tasks/{b.id}/retry", json={})
    assert retried.status_code == 202, retried.text
    lifted = (
        "SELECT count(*) FROM budgets WHERE scope_type = 'task' AND scope_id = :t "
        "AND max_retry_budget_pct = 100 AND limit_tokens = 400000"
    )
    assert await count(w, lifted, t=b.id) == 1
    assert await w.execute("beta") is not Outcome.BUDGET_DENIED
