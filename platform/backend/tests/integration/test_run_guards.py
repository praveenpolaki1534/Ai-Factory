"""Loop guards in real attempts (07 §7.7): the in-attempt guards end the attempt as a counted
failure, and the run's model-call limit pauses the run until the limit is raised. Scripted agents,
the real gateway and the API; no real model is called."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from aifp.agents.guards import ATTEMPT_WALL_CLOCK_S
from aifp.agents.runtime import Outcome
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
