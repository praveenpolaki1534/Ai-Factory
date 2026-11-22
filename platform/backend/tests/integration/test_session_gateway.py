"""Planning on the Claude session (:mod:`aifp.agents.session_gateway`): an organization that builds
with the session gets its task graph from a one-shot session, repair rounds included, and pays no
API credit; one that chose its provider key plans on the provider as before. The usage limit of the
plan pauses the run. No CLI is started (the backend is :class:`ScriptedAnswers`)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from aifp.agents.session import StructuredAnswer
from aifp.agents.session_gateway import PREVIOUS, SessionGateway
from aifp.llm.health import CircuitBreaker
from aifp.llm.types import QuotaExhausted, Usage
from aifp.orchestrator.guards import check_role_tokens, count_call
from tests.integration.test_budget_gateway import (  # noqa: F401 - fixtures
    ByModel,
    app_sessions,
    no_sleep,
    system_sessions,
)
from tests.integration.test_planner import (  # noqa: F401 - fixtures
    MODELS,
    PROMPT,
    World,
    graph,
    world,
)


@dataclass
class ScriptedAnswers:
    answers: list[str | Exception] = field(default_factory=list)
    prompts: list[str] = field(default_factory=list)
    systems: list[str] = field(default_factory=list)
    schemas: list[dict[str, Any]] = field(default_factory=list)
    routes: list[tuple[str | None, str | None]] = field(default_factory=list)  # (tier, effort)

    async def answer(
        self,
        *,
        system: str,
        prompt: str,
        schema: dict[str, Any],
        effort: str | None = None,
        tier: str | None = None,
    ) -> StructuredAnswer:
        self.systems.append(system)
        self.prompts.append(prompt)
        self.schemas.append(schema)
        self.routes.append((tier, effort))
        step = self.answers.pop(0)
        if isinstance(step, Exception):
            raise step
        usage = Usage(input_tokens=10, output_tokens=200, cache_read_input_tokens=3000)
        return StructuredAnswer(step, "claude-opus-5-5", usage, latency_ms=1200)


def on_session(w: World) -> ScriptedAnswers:
    script = ScriptedAnswers()
    w.planner.llm = SessionGateway(
        backend=script,  # type: ignore[arg-type]
        sessions=w.sessions,
        providers=ByModel(dict.fromkeys(MODELS, w.provider)),
        breaker=CircuitBreaker(),
        sleep=no_sleep,
        call_guard=count_call,
        reserve_guard=check_role_tokens,
    )
    return script


async def start(w: World) -> UUID:
    started = await w.user.post(f"{w.base}/execute", json={"prompt": PROMPT})
    assert started.status_code == 202, started.text
    run_id = UUID(started.json()["id"])
    await w.tick(run_id)
    return run_id


async def test_the_planner_plans_on_the_session_with_repair_rounds(world: World) -> None:  # noqa: F811
    w = world
    script = on_session(w)
    run_id = await start(w)
    script.answers = [json.dumps(graph(cycle=True)), json.dumps(graph())]
    await w.plan_job(run_id)

    assert w.provider.calls == 0  # the API key was not used
    assert (await w.run(run_id)).plan_version == 1
    assert "You are the orchestrator agent" in script.systems[0]
    assert PROMPT in script.prompts[0]
    assert script.schemas[0]["type"] == "object"
    # The repair round is one prompt: the request, the rejected answer and what was wrong.
    assert PREVIOUS in script.prompts[1]
    assert "V2 the dependency graph has a cycle" in script.prompts[1]
    # Routed like an API call: planning is t3 work, and the repair round thinks harder.
    assert script.routes == [("t3_reasoning", "medium"), ("t3_reasoning", "high")]

    usage = await w.owner_sql(
        "SELECT provider, cost_usd > 0, settlement_status, metadata->>'billing', "
        "metadata->>'cost_basis', metadata->>'task_type' FROM model_usage ORDER BY created_at"
    )
    # Imputed cost: the answer's tokens at the served model's list price (G-06).
    assert [tuple(u) for u in usage] == [
        ("claude_session", True, "settled", "subscription", "imputed", "generate_task_graph"),
    ] * 2
    [calls] = await w.owner_sql(f"SELECT llm_calls FROM execution_runs WHERE id = '{run_id}'")
    assert calls[0] == 2  # each answer is one model call towards max_llm_calls_per_run
    [project] = await w.owner_sql(
        "SELECT spent_usd = (SELECT sum(cost_usd) FROM model_usage), reserved_usd "
        "FROM budgets WHERE scope_type = 'project'"
    )
    assert tuple(project) == (True, 0)  # the budget spent what the ledger says; nothing held


async def test_an_organization_on_its_api_key_plans_on_the_provider(world: World) -> None:  # noqa: F811
    w = world
    script = on_session(w)
    chosen = await w.user.put(
        f"/api/v1/orgs/{w.user.org_id}/models/session", json={"enabled": False}
    )
    assert chosen.status_code in {200, 409}  # 409: this test app offers no sessions
    if chosen.status_code == 409:
        await w.owner_sql(
            'UPDATE organizations SET settings = settings || \'{"agent_backend": "api"}\''
        )
    run_id = await start(w)
    w.provider.answers = [json.dumps(graph())]
    await w.plan_job(run_id)
    assert w.provider.calls == 1
    assert script.prompts == []
    assert (await w.run(run_id)).plan_version == 1


async def test_the_plans_usage_limit_pauses_the_run(world: World) -> None:  # noqa: F811
    w = world
    script = on_session(w)
    run_id = await start(w)
    script.answers = [
        QuotaExhausted(
            "The Claude account reached its usage limit (five_hour)", provider="claude_session"
        )
    ]
    await w.plan_job(run_id)
    run = await w.run(run_id)
    assert run.status == "paused"
    assert run.paused_reason == "provider_quota"
    assert "usage limit" in json.dumps(run.summary or {})
    assert w.provider.calls == 0
