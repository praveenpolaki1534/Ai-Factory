"""Loop guards in real attempts (07 §7.7): the in-attempt guards end the attempt as a counted
failure, and the run's model-call limit pauses the run until the limit is raised. The task's total
time across attempts (08 §A9) fails the task, and an agent role's tokens for the run (07 §7.2)
pause it. Scripted agents, the real gateway and the API; no real model is called."""

from __future__ import annotations

import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.agents.runtime import Outcome
from aifp.agents.session import limit_message
from aifp.core.db import tenant_transaction
from aifp.llm.types import LLMRequest, QuotaExhausted
from aifp.orchestrator import quota_resume, service
from aifp.orchestrator.plan import validate
from aifp.orchestrator.tasktime import ATTEMPT_WALL_CLOCK_S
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


async def execution(w: World) -> tuple[Any, ...]:
    rows = await owner_sql(
        w.owner_url,
        "SELECT status, error_class, error->>'message' FROM agent_executions "
        "ORDER BY started_at DESC LIMIT 1",
    )
    return tuple(rows[0])


async def test_a_repeated_call_ends_the_attempt_as_a_counted_failure(world: World) -> None:  # noqa: F811
    w = world
    await plan(w, task("api", owned_paths=["app/api.py"]))
    listing = ("fs.list", {"path": "app"})
    w.provider.turns = [[listing], [listing], [listing]]
    assert await w.execute("api") is Outcome.FAILED
    status, error_class, message = await execution(w)
    assert (status, error_class) == ("failed", "repetition")
    assert "fs.list was called 3 times" in message
    api = await w.task("api")
    assert (api.status, api.attempt_count) == ("retrying", 1)  # counted (04 §12)
    assert (api.last_error or {})["error_class"] == "repetition"


async def test_an_attempt_past_its_wall_clock_stops_before_the_next_call(world: World) -> None:  # noqa: F811
    w = world
    await plan(w, task("api", owned_paths=["app/api.py"]))
    times: Iterator[float] = iter([0.0, 0.0, float(ATTEMPT_WALL_CLOCK_S)])
    w.executor.runtime.clock = lambda: next(times, float(ATTEMPT_WALL_CLOCK_S))
    w.provider.turns = [[("fs.write_new", {"path": "app/api.py", "content": API})]]
    assert await w.execute("api") is Outcome.FAILED
    assert len(w.provider.requests) == 1  # the second model call was not made
    assert (await execution(w))[:2] == ("failed", "attempt_timeout")
    assert (await w.task("api")).status == "retrying"


async def test_the_run_pauses_at_its_call_limit_until_the_limit_is_raised(world: World) -> None:  # noqa: F811
    w = world
    limited = await owner(w).patch(base(w), json={"settings": {"max_llm_calls_per_run": 2}})
    assert limited.status_code == 200, limited.text
    await plan(w, task("api", owned_paths=["app/api.py"]))
    w.provider.turns = [
        [("fs.write_new", {"path": "app/api.py", "content": API})],
        [("fs.list", {"path": "app"})],
        [report("The API module.", ["app/api.py"])],
    ]
    assert await w.execute("api") is Outcome.CALL_LIMIT
    assert len(w.provider.requests) == 2  # the third call was refused before the provider
    status, error_class, message = await execution(w)
    assert (status, error_class) == ("cancelled", "cancelled")
    assert message.startswith("call_limit:")
    api = await w.task("api")
    assert (api.status, api.attempt_count) == ("ready", 0)  # given back, not counted
    run = (await owner(w).get(f"{base(w)}/runs/{w.run_id}")).json()
    assert (run["status"], run["paused_reason"], run["llm_calls"]) == ("paused", "call_limit", 2)

    await w.tick()
    assert (await w.task("api")).status == "ready"  # a paused run dispatches nothing
    resume = f"{base(w)}/runs/{w.run_id}/resume"
    refused = await owner(w).post(resume)
    assert refused.status_code == 409, refused.text
    assert "max_llm_calls_per_run" in refused.json()["detail"]
    raised = await owner(w).patch(base(w), json={"settings": {"max_llm_calls_per_run": 10}})
    assert raised.status_code == 200, raised.text
    resumed = await owner(w).post(resume)
    assert resumed.status_code == 202, resumed.text
    assert resumed.json()["paused_reason"] is None

    await w.tick()
    w.provider.turns = [
        [("fs.write_new", {"path": "app/api.py", "content": API})],
        [report("The API module.", ["app/api.py"])],
    ]
    assert await w.execute("api") is Outcome.REPORTED
    await w.tick()
    assert (await w.task("api")).status == "completed"
    run = (await owner(w).get(f"{base(w)}/runs/{w.run_id}")).json()
    assert (run["status"], run["llm_calls"]) == ("completed", 4)


async def test_a_provider_account_with_no_usage_left_pauses_the_run(world: World) -> None:  # noqa: F811
    w = world
    await plan(w, task("api", owned_paths=["app/api.py"]))

    def spent(_request: LLMRequest) -> Any:
        msg = "You have reached your specified API usage limits. You will regain access soon."
        raise QuotaExhausted(msg, http_status=400)

    w.provider.turns = [spent] * 4  # every model of the fallback chain is on the spent account
    assert await w.execute("api") is Outcome.PROVIDER_QUOTA
    status, error_class, message = await execution(w)
    assert (status, error_class) == ("cancelled", "cancelled")
    assert "usage limits" in message
    api = await w.task("api")
    assert (api.status, api.attempt_count) == ("ready", 0)  # given back, not counted
    run = (await owner(w).get(f"{base(w)}/runs/{w.run_id}")).json()
    assert (run["status"], run["paused_reason"]) == ("paused", "provider_quota")
    assert "usage limits" in run["summary"]["paused_limit"]["message"]

    await w.tick()
    assert (await w.task("api")).status == "ready"  # a paused run dispatches nothing
    # Once the account's owner raised the limit, a resume carries on.
    resumed = await owner(w).post(f"{base(w)}/runs/{w.run_id}/resume")
    assert resumed.status_code == 202, resumed.text
    await w.tick()
    w.provider.turns = [
        [("fs.write_new", {"path": "app/api.py", "content": API})],
        [report("The API module.", ["app/api.py"])],
    ]
    assert await w.execute("api") is Outcome.REPORTED
    await w.tick()
    assert (await w.task("api")).status == "completed"


async def test_a_quota_pause_ends_by_itself_at_the_reset_time_or_on_another_account(
    world: World,  # noqa: F811
    system_sessions: async_sessionmaker[AsyncSession],  # noqa: F811
) -> None:
    w = world
    await plan(w, task("api", owned_paths=["app/api.py"]))
    resets = datetime(2026, 11, 17, 9, 50, tzinfo=UTC)

    def spent(_request: LLMRequest) -> Any:
        raise QuotaExhausted(limit_message("five_hour", int(resets.timestamp())), http_status=429)

    async def status() -> tuple[str, dict[str, Any]]:
        run = (await owner(w).get(f"{base(w)}/runs/{w.run_id}")).json()
        return run["status"], run["summary"].get("paused_limit") or {}

    async def resume_due(now: datetime, account: str | None) -> int:
        async def signed_in() -> str | None:
            return account

        async with system_sessions() as s, s.begin():
            return await quota_resume.resume_due(s, account=signed_in, now=now)

    w.provider.turns = [spent] * 4
    assert await w.execute("api") is Outcome.PROVIDER_QUOTA
    assert (await status())[0] == "paused"

    # Before the reset, on the account that hit the limit: it stays paused and notes both.
    assert await resume_due(resets - timedelta(minutes=30), "first@example.test") == 0
    state, limit = await status()
    assert state == "paused"
    assert limit["resets_at"] == resets.isoformat()
    assert "@" not in limit["account"]
    assert await resume_due(resets - timedelta(minutes=29), "first@example.test") == 0

    # The CLI is signed in with another account: the run carries on without a person.
    assert await resume_due(resets - timedelta(minutes=28), "second@example.test") == 1
    assert (await status())[0] == "running"

    # The second account runs out too; nobody switches, and the reset time passes.
    await w.tick()
    w.provider.turns = [spent] * 4
    assert await w.execute("api") is Outcome.PROVIDER_QUOTA
    assert await resume_due(resets, "second@example.test") == 0  # not before the grace minute
    assert await resume_due(resets + timedelta(minutes=2), "second@example.test") == 1
    state, limit = await status()
    assert (state, limit) == ("running", {})
    assert await resume_due(resets + timedelta(minutes=3), "second@example.test") == 0


# --- the task's total time across attempts (08 §A9) -------------------------------------------


async def set_timeout(w: World, key: str, seconds: int) -> None:
    await owner_sql(
        w.owner_url,
        "UPDATE execution_tasks SET timeout_s = :s WHERE run_id = :r AND task_key = :k",
        {"s": seconds, "r": w.run_id, "k": key},
    )


async def test_an_attempt_stops_when_its_task_runs_out_of_total_time(world: World) -> None:  # noqa: F811
    w = world
    await plan(w, task("api", owned_paths=["app/api.py"]))
    await set_timeout(w, "api", 600)  # 10 minutes for the task, less than an attempt's 45
    times: Iterator[float] = iter([0.0, 0.0, 600.0])
    w.executor.runtime.clock = lambda: next(times, 600.0)
    w.provider.turns = [[("fs.write_new", {"path": "app/api.py", "content": API})]]
    assert await w.execute("api") is Outcome.FAILED
    assert len(w.provider.requests) == 1  # stopped before the second model call
    assert (await execution(w))[:2] == ("failed", "task_timeout")
    api = await w.task("api")
    assert (api.status, api.attempt_count) == ("failed", 1)  # terminal: no retry
    assert (api.last_error or {})["error_class"] == "task_timeout"


async def test_a_failure_past_the_task_total_fails_and_a_retry_gives_it_time(world: World) -> None:  # noqa: F811
    w = world
    await plan(w, task("api", owned_paths=["app/api.py"]))
    await set_timeout(w, "api", 1)
    w.executor.runtime.clock = lambda: 0.0  # the in-attempt guard never fires: the outcome does
    listing = ("fs.list", {"path": "app"})

    def slow(_req: Any) -> list[tuple[str, dict[str, Any]]]:
        time.sleep(1.2)  # the attempt outlasts the task's 1 second
        return [listing]

    w.provider.turns = [[listing], [listing], slow]
    assert await w.execute("api") is Outcome.FAILED
    assert (await execution(w))[:2] == ("failed", "repetition")  # the attempt's own failure
    api = await w.task("api")
    assert (api.status, api.attempt_count) == ("failed", 1)  # it would have retried
    error = api.last_error or {}
    assert error["error_class"] == "task_timeout"
    assert error["last_attempt"]["error_class"] == "repetition"

    # A manual retry gives the task one attempt's time beyond what it used.
    retried = await owner(w).post(f"{base(w)}/tasks/{api.id}/retry", json={})
    assert retried.status_code == 202, retried.text
    api = await w.task("api")
    assert api.status == "ready"
    assert api.timeout_s >= ATTEMPT_WALL_CLOCK_S + 1

    # Time used before the retry (here: an attempt three hours long) leaves it none: the task
    # fails at its claim without another attempt or model call.
    await owner_sql(
        w.owner_url,
        "UPDATE agent_executions SET started_at = started_at - interval '3 hours' "
        "WHERE task_id = :t",
        {"t": api.id},
    )
    await w.tick()
    calls = len(w.provider.requests)
    assert await w.execute("api") is Outcome.FAILED
    assert len(w.provider.requests) == calls
    rows = await owner_sql(
        w.owner_url, "SELECT count(*) FROM agent_executions WHERE task_id = :t", {"t": api.id}
    )
    assert rows[0][0] == 1  # no second execution
    api = await w.task("api")
    assert api.status == "failed"
    assert (api.last_error or {})["error_class"] == "task_timeout"


# --- tokens per agent role (07 §7.2) ----------------------------------------------------------


async def test_a_role_over_its_tokens_pauses_the_run_until_raised(world: World) -> None:  # noqa: F811
    w = world
    limited = await owner(w).patch(
        base(w), json={"settings": {"max_tokens_per_agent_role": {"backend_dev": 10_000}}}
    )
    assert limited.status_code == 200, limited.text
    await plan(w, task("api", owned_paths=["app/api.py"]))
    w.provider.turns = [[("fs.write_new", {"path": "app/api.py", "content": API})]]
    assert await w.execute("api") is Outcome.ROLE_LIMIT
    assert w.provider.requests == []  # refused at its reservation, before the provider
    status, error_class, message = await execution(w)
    assert (status, error_class) == ("cancelled", "cancelled")
    assert message.startswith("role_token_limit:")
    reserved = await owner_sql(
        w.owner_url,
        "SELECT coalesce(sum(reserved_tokens), 0) FROM budgets WHERE project_id = :p",
        {"p": w.project},
    )
    assert reserved[0][0] == 0  # the refused reservation rolled back
    api = await w.task("api")
    assert (api.status, api.attempt_count) == ("ready", 0)  # given back, not counted
    run = (await owner(w).get(f"{base(w)}/runs/{w.run_id}")).json()
    assert (run["status"], run["paused_reason"]) == ("paused", "role_token_limit")
    paused = run["summary"]["paused_limit"]
    assert (paused["role"], paused["limit_tokens"]) == ("backend_dev", 10_000)
    assert paused["needed_tokens"] > 10_000

    resume = f"{base(w)}/runs/{w.run_id}/resume"
    refused = await owner(w).post(resume)
    assert refused.status_code == 409, refused.text
    assert "max_tokens_per_agent_role.backend_dev" in refused.json()["detail"]
    raised = await owner(w).patch(
        base(w), json={"settings": {"max_tokens_per_agent_role": {"backend_dev": 2_000_000}}}
    )
    assert raised.status_code == 200, raised.text
    resumed = await owner(w).post(resume)
    assert resumed.status_code == 202, resumed.text
    assert "paused_limit" not in resumed.json()["summary"]

    await w.tick()
    w.provider.turns = [
        [("fs.write_new", {"path": "app/api.py", "content": API})],
        [report("The API module.", ["app/api.py"])],
    ]
    assert await w.execute("api") is Outcome.REPORTED
    await w.tick()
    assert (await w.task("api")).status == "completed"


async def test_the_tick_holds_back_a_role_that_used_its_tokens(world: World) -> None:  # noqa: F811
    w = world
    limited = await owner(w).patch(
        base(w), json={"settings": {"max_tokens_per_agent_role": {"backend_dev": 20_000}}}
    )
    assert limited.status_code == 200, limited.text
    graph = {
        "schema_version": 1,
        "tasks": [
            task("api", owned_paths=["app/api.py"]),
            task("docs", role="documentation", task_type="generate_docs", owned_paths=["docs/**"]),
        ],
        "checkpoints": [],
    }
    async with w.sessions() as s, tenant_transaction(s, user_id=None, org_id=w.org):
        run = await service.get_run(s, w.project, w.run_id, lock=True)
        await service.insert_plan(s, run, validate(graph))
    # The api task already spent the tokens its role may use in this run.
    await owner_sql(
        w.owner_url,
        "INSERT INTO budgets (id, organization_id, project_id, scope_type, scope_id, period, "
        "limit_tokens, policy, spent_tokens) SELECT gen_random_uuid(), organization_id, "
        "project_id, 'task', id, 'lifetime', 400000, 'stop', 20000 FROM execution_tasks "
        "WHERE run_id = :r AND task_key = 'api'",
        {"r": w.run_id},
    )
    await w.tick()
    assert ((await w.task("api")).status, (await w.task("docs")).status) == ("ready", "ready")
    run = (await owner(w).get(f"{base(w)}/runs/{w.run_id}")).json()
    assert (run["status"], run["paused_reason"]) == ("paused", "role_token_limit")
    assert run["summary"]["paused_limit"]["needed_tokens"] == 20_001

    raised = await owner(w).patch(
        base(w), json={"settings": {"max_tokens_per_agent_role": {"backend_dev": 500_000}}}
    )
    assert raised.status_code == 200, raised.text
    resumed = await owner(w).post(f"{base(w)}/runs/{w.run_id}/resume")
    assert resumed.status_code == 202, resumed.text
    await w.tick()
    assert ((await w.task("api")).status, (await w.task("docs")).status) == ("running", "running")


async def test_max_tokens_per_task_sets_new_task_budgets(world: World) -> None:  # noqa: F811
    w = world
    limited = await owner(w).patch(base(w), json={"settings": {"max_tokens_per_task": 250_000}})
    assert limited.status_code == 200, limited.text
    await plan(w, task("api", owned_paths=["app/api.py"]))
    w.provider.turns = [
        [("fs.write_new", {"path": "app/api.py", "content": API})],
        [report("The API module.", ["app/api.py"])],
    ]
    assert await w.execute("api") is Outcome.REPORTED
    rows = await owner_sql(
        w.owner_url,
        "SELECT limit_tokens FROM budgets WHERE scope_type = 'task' AND project_id = :p",
        {"p": w.project},
    )
    assert [r[0] for r in rows] == [250_000]
