"""Run triage and re-planning (04 §10.1 rows 3-5) end to end: the tick asks for a triage, a
scripted orchestrator answers through the real LLM gateway, the re-plan is applied under the run
lock, and the reopened or new tasks run with scripted agents. No real model is called."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select

from aifp.agents.runtime import Outcome
from aifp.agents.triage import Triager
from aifp.core.db import tenant_transaction
from aifp.orchestrator import approvals, replan
from aifp.orchestrator.models import ExecutionRun
from aifp.orchestrator.tick import tick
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
from tests.integration.test_followups import dependencies, report, request_text

NO_REPORT = {"error_class": "no_report", "message": "the model stopped calling tools"}


async def fail(w: World, key: str, attempts: int = 3) -> None:
    """The task's attempts ran out (the executor's path is covered elsewhere)."""
    params = {"r": w.run_id, "k": key, "a": attempts, "e": json.dumps(NO_REPORT)}
    await owner_sql(
        w.owner_url,
        "UPDATE execution_tasks SET status = 'failed', attempt_count = :a, completed_at = now(), "
        "last_error = CAST(:e AS jsonb) WHERE run_id = :r AND task_key = :k",
        params,
    )
    await owner_sql(
        w.owner_url,
        "UPDATE file_leases SET released_at = now() WHERE released_at IS NULL AND task_id = "
        "(SELECT id FROM execution_tasks WHERE run_id = :r AND task_key = :k)",
        {"r": w.run_id, "k": key},
    )


async def run_of(w: World) -> ExecutionRun:
    async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.org):
        run = await s.scalar(select(ExecutionRun).where(ExecutionRun.id == w.run_id))
        assert run is not None
        return run


async def triage(w: World, round_no: int = 1) -> str:
    """What the ``run_triage`` job does: ask, then settle under the run lock."""
    triager = Triager(sessions=w.sessions, llm=w.executor.runtime.llm)
    answer, problems, current = await triager.triage(w.org, w.run_id, round_no)
    assert current
    async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.org):
        return await replan.settle(s, w.run_id, round_no, answer, problems)


def answer(decision: str = "replan", **diff: Any) -> str:
    body = {"decision": decision, "summary": "Triage summary.", "diagnosis": [], "add": [],
            "modify": [], "remove": [], **diff}  # fmt: skip
    return json.dumps(body)


def new(key: str, **overrides: Any) -> dict[str, Any]:
    values = task(key, **overrides)
    values["spec"] = f"Build {key}."
    return values


async def test_a_stuck_run_is_triaged_and_the_reopened_task_completes(world: World) -> None:  # noqa: F811
    w = world
    await plan(
        w,
        task("api", owned_paths=["app/api/**"]),
        task("client", owned_paths=["app/client/**"], depends_on=["api"]),
    )
    await fail(w, "api")
    await w.tick()
    client = await w.task("client")
    assert (client.status, client.blocked_reason) == ("blocked", "dependency_failed:api")
    run = await run_of(w)
    assert run.status == "running"  # not all_blocked: a triage round is pending
    pending = run.summary["triage"]["pending"]
    assert (pending["round"], pending["cause"], pending["tasks"]) == (
        1, "blocked_run", ["api", "client"],
    )  # fmt: skip
    jobs = await owner_sql(w.owner_url, "SELECT dedupe_key FROM jobs WHERE job_type = 'run_triage'")
    assert [j[0] for j in jobs] == [f"triage:{w.run_id}:1"]
    await w.tick()  # still waiting; no second round
    assert (await run_of(w)).summary["triage"]["rounds"] == 1

    w.provider.turns = [
        answer(
            summary="The API task was too broad.",
            diagnosis=[{"task": "api", "cause": "Too broad: build only the items list."}],
            modify=[{"key": "api", "spec": "Only add app/api/items.py with ITEMS."}],
        )
    ]
    assert await triage(w) == "applied"
    seen = request_text(w.provider.requests[-1])
    assert "Triage round 1 of 2" in seen
    assert "- api [failed] backend_dev/implement_backend, attempts 3/3" in seen
    assert "last error: no_report: the model stopped calling tools" in seen
    api, client = await w.task("api"), await w.task("client")
    assert (api.status, api.max_attempts, api.spec["goal"]) == (
        "pending", 6, "Only add app/api/items.py with ITEMS.",
    )  # fmt: skip
    assert api.spec["replan_note"] == "Too broad: build only the items list."
    assert client.status == "pending"
    run = await run_of(w)
    assert run.plan_version == 2
    last = run.summary["triage"]["last"]
    assert (last["decision"], last["plan_version"], run.summary["triage"]["pending"]) == (
        "applied", 2, None,
    )  # fmt: skip
    artifacts = await owner_sql(
        w.owner_url,
        "SELECT type, name FROM task_artifacts WHERE run_id = :r AND type IN "
        "('triage_report', 'replan_diff') ORDER BY type",
        {"r": w.run_id},
    )
    assert [tuple(a) for a in artifacts] == [
        ("replan_diff", "replan-v2.json"), ("triage_report", "triage-r1-1.json"),
    ]  # fmt: skip

    await w.tick()  # the reopened task is dispatched again
    assert ((await w.task("api")).status, (await w.task("api")).attempt_count) == ("running", 4)
    first = len(w.provider.requests)
    w.provider.turns = [
        [("fs.write_new", {"path": "app/api/items.py", "content": "ITEMS = []\n"})],
        [report("Items.", ["app/api/items.py"])],
    ]
    assert await w.execute("api") is Outcome.REPORTED
    assert "The plan was changed after a triage" in request_text(w.provider.requests[first])
    await w.tick()  # api completes; client is dispatched
    w.provider.turns = [
        [("fs.write_new", {"path": "app/client/items.py", "content": "C = 1\n"})],
        [report("Client.", ["app/client/items.py"])],
    ]
    assert await w.execute("client") is Outcome.REPORTED
    await w.tick()
    assert (await run_of(w)).status == "completed"


async def test_layer_failures_are_triaged_while_other_work_runs(world: World) -> None:  # noqa: F811
    w = world
    await plan(
        w,
        task("api", owned_paths=["app/api/**"]),
        task("worker", owned_paths=["app/worker/**"]),
        task("client", owned_paths=["app/client/**"], depends_on=["api"]),
    )
    await fail(w, "api")
    await w.tick()
    run = await run_of(w)
    assert run.summary["triage"]["pending"]["cause"] == "layer_failures"  # 1 of 2 at depth 0
    assert (await w.task("worker")).status == "running"  # independent work goes on

    replace: dict[str, Any] = {
        "remove": ["api"],
        "add": [
            new("api-core", owned_paths=["app/api/core.py"]),
            new("api-routes", owned_paths=["app/api/routes.py"], depends_on=["api-core"]),
        ],
        "modify": [{"key": "client", "depends_on": ["api-routes"]}],
    }
    w.provider.turns = [answer(remove=["api"]), answer(**replace)]  # the first is repaired
    assert await triage(w) == "applied"
    feedback = w.provider.requests[-1].messages[-1].content[0].text or ""
    assert "R6 client stays blocked: change it to try again, or remove it" in feedback

    api, client = await w.task("api"), await w.task("client")
    assert (api.status, api.is_mandatory) == ("failed", False)  # history is kept
    assert client.status == "pending"
    assert await dependencies(w, "client") == ["api-routes"]
    assert await dependencies(w, "api-routes") == ["api-core"]
    routes = await w.task("api-routes")
    assert (routes.inserted_cause, routes.status, routes.spec["goal"]) == (
        "replan", "pending", "Build api-routes.",
    )  # fmt: skip
    plan_doc = (await run_of(w)).plan
    assert plan_doc is not None
    assert [t["key"] for t in plan_doc["tasks"]] == ["worker", "client", "api-core", "api-routes"]
    assert plan_doc["notes"][-1] == "re-plan v2: Triage summary."
    assert (await w.task("worker")).status == "running"  # untouched
    events = await owner_sql(
        w.owner_url,
        "SELECT payload FROM run_events WHERE run_id = :r AND type = 'run.replanned'",
        {"r": w.run_id},
    )
    payload = events[0][0]
    assert (payload["added"], payload["removed"], payload["reopened"]) == (
        ["api-core", "api-routes"], ["api"], ["client"],
    )  # fmt: skip

    await w.tick()  # api-core is ready and dispatched next to the running worker
    assert (await w.task("api-core")).status == "running"


async def test_no_replan_ends_the_run_with_the_triage_on_record(world: World) -> None:  # noqa: F811
    w = world
    await plan(w, task("api"))
    await fail(w, "api")
    await w.tick()
    w.provider.turns = [answer("no_replan", summary="The request needs a paid API we lack.")]
    assert await triage(w) == "no_replan"
    assert (await w.task("api")).status == "failed"
    await w.tick()
    run = await run_of(w)
    assert (run.status, run.failure_reason) == ("failed", "all_blocked")
    assert run.error is not None
    assert (run.error["triage"]["decision"], run.error["triage"]["summary"]) == (
        "no_replan", "The request needs a paid API we lack.",
    )  # fmt: skip


async def test_unanswered_rounds_time_out_and_rounds_are_limited(world: World) -> None:  # noqa: F811
    w = world
    await plan(w, task("api"), task("worker", owned_paths=["app/worker/**"]))
    await fail(w, "api")
    await w.tick()
    assert (await run_of(w)).summary["triage"]["pending"]["round"] == 1

    later = datetime.now(UTC) + timedelta(minutes=16)
    async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.org):
        await tick(s, w.run_id, now=later)
    state = (await run_of(w)).summary["triage"]
    assert (state["pending"], state["last"]["decision"], state["rounds"]) == (
        None, "timed_out", 1,
    )  # fmt: skip
    async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.org):
        assert await replan.settle(s, w.run_id, 1, None, ["late"]) == "stale"

    await fail(w, "worker")  # a new failure: the second and last round
    await w.tick()
    state = (await run_of(w)).summary["triage"]
    assert (state["pending"]["round"], state["pending"]["tasks"]) == (2, ["worker"])
    w.provider.turns = ["not json", "still not json", answer("bad")]
    assert await triage(w, 2) == "rejected"  # three invalid answers: no re-plan
    await w.tick()
    run = await run_of(w)
    assert (run.status, run.failure_reason) == ("failed", "all_blocked")
    assert [h["decision"] for h in run.summary["triage"]["history"]] == ["timed_out", "rejected"]
    assert run.error is not None
    assert run.error["triage"]["problems"][0].startswith("decision: Input should be")


async def held(w: World, round_no: int = 1) -> str:
    """The ``run_triage`` job as the worker runs it: a re-plan may wait for plan approval."""
    triager = Triager(sessions=w.sessions, llm=w.executor.runtime.llm)
    report_, problems, current = await triager.triage(w.org, w.run_id, round_no)
    assert current
    async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.org):
        return await replan.settle(
            s, w.run_id, round_no, report_, problems, hold=approvals.hold_replan
        )


async def require_plan_approval(w: World) -> None:
    await owner_sql(
        w.owner_url,
        "UPDATE projects SET settings = '{\"require_plan_approval\": true}' WHERE id = :p",
        {"p": w.project},
    )


def owner(w: World) -> ApiUser:
    assert w.user is not None
    return w.user


async def test_a_re_plan_waits_for_plan_approval_then_applies(world: World) -> None:  # noqa: F811
    w = world
    await require_plan_approval(w)
    await plan(
        w,
        task("api", owned_paths=["app/api/**"]),
        task("client", owned_paths=["app/client/**"], depends_on=["api"]),
    )
    await fail(w, "api")
    await w.tick()
    w.provider.turns = [
        answer(summary="Narrow the API.", modify=[{"key": "api", "spec": "Only the list."}])
    ]
    assert await held(w) == "awaiting_approval"
    run = await run_of(w)
    assert (run.status, run.plan_version) == ("waiting_approval", 1)  # nothing applied yet
    assert run.summary["triage"]["last"]["decision"] == "awaiting_approval"
    assert (await w.task("api")).status == "failed"

    base = f"/api/v1/projects/{w.project}"
    [approval] = (await owner(w).get(f"{base}/approvals")).json()["items"]
    details = approval["details"]
    assert (approval["kind"], details["replan"], details["round"]) == ("plan", True, 1)
    assert details["diff"]["modify"] == [{"key": "api", "spec": "Only the list."}]
    approved = await owner(w).post(f"{base}/approvals/{approval['id']}/approve",
                                   json={"payload_sha256": approval["payload_sha256"]})  # fmt: skip
    assert approved.status_code == 200, approved.text
    run = await run_of(w)
    assert (run.status, run.plan_version) == ("running", 2)
    last = run.summary["triage"]["last"]
    assert (last["decision"], last["approved"]) == ("applied", True)
    assert (await w.task("api")).status == "pending"
    await w.tick()
    assert (await w.task("api")).status == "running"


async def test_a_stale_re_plan_is_refused_and_a_rejection_goes_on_without_it(
    world: World,  # noqa: F811
) -> None:
    w = world
    await require_plan_approval(w)
    await plan(
        w,
        task("api", owned_paths=["app/api/**"]),
        task("client", owned_paths=["app/client/**"], depends_on=["api"]),
        task("docs", owned_paths=["docs/**"]),
    )
    await fail(w, "api")
    await w.tick()
    w.provider.turns = [answer(modify=[{"key": "api", "spec": "Only the list."}])]
    assert await held(w) == "awaiting_approval"
    await fail(w, "docs")  # failed while the run waited: the diff no longer covers it (R6)

    base = f"/api/v1/projects/{w.project}"
    [approval] = (await owner(w).get(f"{base}/approvals")).json()["items"]
    url = f"{base}/approvals/{approval['id']}"
    stale = await owner(w).post(f"{url}/approve", json={})
    assert stale.status_code == 409, stale.text
    assert "no longer fits" in stale.json()["detail"]
    assert (await run_of(w)).plan_version == 1  # nothing half applied

    rejected = await owner(w).post(f"{url}/reject", json={"note": "Not like this."})
    assert rejected.status_code == 200, rejected.text
    run = await run_of(w)
    assert run.status == "running"  # a rejected re-plan does not cancel the run
    assert run.summary["triage"]["last"]["decision"] == "replan_rejected"
    await w.tick()  # docs failed since the last round: a second round is asked for
    pending = (await run_of(w)).summary["triage"]["pending"]
    assert (pending["round"], pending["tasks"]) == (2, ["docs"])
