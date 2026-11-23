"""Model router (06 §6): defaults, escalation, filters, preferences, fallbacks, budget gate."""

from __future__ import annotations

import dataclasses
import uuid
from decimal import Decimal
from typing import Any

import pytest

from aifp.llm.adapters.anthropic import CLAUDE_CAPABILITIES
from aifp.llm.pricing import ModelPricing, Rates
from aifp.llm.router import (
    LATENCY_STEP_MS,
    AttemptCtx,
    BudgetView,
    Candidate,
    CapabilityNeeds,
    TaskCtx,
    latency_rank,
    select,
    simulate,
)
from aifp.llm.routing_rules import EffectiveRules, OrgRules, TaskOverride, effective
from aifp.llm.seed.loader import load_routing_seed
from aifp.llm.types import BudgetDenied, NoRouteAvailable

D = Decimal
PRICES = {
    "claude-haiku-5-5": ("0.10", "0.50"),
    "claude-sonnet-5-5": ("2.00", "10.00"),
    "claude-opus-5-5": ("4.00", "20.00"),
    "claude-fable-5-1": ("10.00", "50.00"),
}
TIERS = {
    "claude-haiku-5-5": ("t1_light",),
    "claude-sonnet-5-5": ("t2_balanced",),
    "claude-opus-5-5": ("t3_reasoning",),
    "claude-fable-5-1": ("t3_reasoning",),
}


def candidate(model_id: str, **overrides: Any) -> Candidate:
    price_in, price_out = PRICES.get(model_id, ("1.00", "5.00"))
    values: dict[str, Any] = {
        "model_config_id": uuid.uuid5(uuid.NAMESPACE_URL, model_id),
        "model_id": model_id,
        "provider_key": "anthropic",
        "tiers": TIERS.get(model_id, ("t2_balanced",)),
        "enabled": model_id != "claude-fable-5-1",
        "availability_status": "available",
        "pricing_status": "verified",
        "pricing_kind": "api",
        "pricing": ModelPricing(base=Rates(D(price_in), D(price_out), D(price_in) / 10)),
        "capabilities": CLAUDE_CAPABILITIES.get(model_id, CLAUDE_CAPABILITIES["claude-sonnet-5-5"]),
        "effort_levels_allowed": ("low", "medium", "high", "xhigh", "max"),
        "max_input_tokens": 1_000_000,
        "max_output_tokens": 128_000,
        "requires_retention_days": 30 if model_id == "claude-fable-5-1" else None,
        "priority": 90 if model_id == "claude-fable-5-1" else 10,
    }
    values.update(overrides)
    return Candidate(**values)


SEEDED = [candidate(m) for m in PRICES]


def rules(**org: Any) -> EffectiveRules:
    return effective(load_routing_seed().rules, OrgRules(**org) if org else None)


def task(task_type: str = "implement_backend", **kw: Any) -> TaskCtx:
    return TaskCtx(task_type=task_type, est_context_tokens=20_000, **kw)


def test_default_route_effort_by_complexity_and_fallback_chain() -> None:
    plan = select(task(), AttemptCtx(), rules(), SEEDED)
    d = plan.decision
    assert (d.model_id, d.tier, d.effort, d.max_tokens) == (
        "claude-sonnet-5-5",
        "t2_balanced",
        "medium",
        32_000,
    )
    assert d.reason_codes == ("default:implement_backend", "complexity:low")
    assert d.routing_reason == "default"
    # Next tier up (Opus) is the fallback; Fable is disabled; never a tier down.
    names = {c.model_config_id: c.model_id for c in SEEDED}
    assert [names[i] for i in d.fallback_chain] == ["claude-opus-5-5"]
    # 20k input x $2 + 32k output x $10 per MTok
    assert d.estimated_cost_usd == D("0.360000")
    high = select(task(complexity_score=75), AttemptCtx(), rules(), SEEDED).decision
    assert high.effort == "high"
    assert "complexity:high" in high.reason_codes


def test_unmapped_task_types_use_the_fallback_route() -> None:
    d = select(task("teleport"), AttemptCtx(), rules(), SEEDED).decision
    assert (d.tier, d.effort, d.max_tokens) == ("t2_balanced", "medium", 16_000)
    assert d.reason_codes[0] == "unmapped:teleport"


@pytest.mark.parametrize(
    ("task_type", "attempt", "expected"),
    [
        ("implement_backend", AttemptCtx(2, "quality"), ("t2_balanced", "high")),
        ("implement_backend", AttemptCtx(2, "infrastructure"), ("t2_balanced", "medium")),
        ("implement_backend", AttemptCtx(3, "quality"), ("t3_reasoning", "medium")),
        ("design_architecture", AttemptCtx(2, "quality"), ("t3_reasoning", "high")),
        ("design_architecture", AttemptCtx(3, "quality"), ("t3_reasoning", "xhigh")),
        ("classify_input", AttemptCtx(3, "quality"), ("t2_balanced", "low")),
    ],
)
def test_escalation_between_attempts(
    task_type: str, attempt: AttemptCtx, expected: tuple[str, str]
) -> None:
    d = select(task(task_type), attempt, rules(), SEEDED).decision
    assert (d.tier, d.effort) == expected
    if attempt.attempt_no >= 3 or attempt.failure == "quality":
        assert d.routing_reason == "escalation"


def test_overrides_pins_and_the_effort_ceiling() -> None:
    override = {"generate_docs": TaskOverride(tier="t1_light", effort="medium")}
    d = select(task("generate_docs"), AttemptCtx(), rules(task_overrides=override), SEEDED).decision
    assert (d.model_id, d.effort, d.routing_reason) == (
        "claude-haiku-5-5",
        "medium",
        "policy_override",
    )
    pinned = {"implement_backend": TaskOverride(tier="t2_balanced", effort="low", pinned=True)}
    d = select(task(), AttemptCtx(3, "quality"), rules(task_overrides=pinned), SEEDED).decision
    assert (d.tier, d.effort) == ("t2_balanced", "low")  # the pin wins over escalation
    capped = select(
        task(complexity_score=90), AttemptCtx(2, "quality"), rules(max_effort="medium"), SEEDED
    ).decision
    assert capped.effort == "medium"
    assert "cap:max_effort" in capped.reason_codes


def test_filters_and_widening_to_the_tier_above() -> None:
    unverified = [
        dataclasses.replace(c, pricing_status="unverified")
        if c.model_id == "claude-sonnet-5-5"
        else c
        for c in SEEDED
    ]
    d = select(task(), AttemptCtx(), rules(), unverified).decision
    assert d.model_id == "claude-opus-5-5"
    assert "widen:t3_reasoning" in d.reason_codes
    # Without budget enforcement an unverified price is acceptable.
    relaxed = select(task(budgets_enforced=False), AttemptCtx(), rules(), unverified).decision
    assert relaxed.model_id == "claude-sonnet-5-5"

    open_breaker = [dataclasses.replace(c, health="open") for c in SEEDED]
    with pytest.raises(NoRouteAvailable) as no_route:
        select(task(), AttemptCtx(), rules(), open_breaker)
    assert no_route.value.rejections["claude-sonnet-5-5@t2_balanced"] == ("breaker_open",)
    assert no_route.value.rejections["claude-fable-5-1@t3_reasoning"] == (
        "disabled",
        "breaker_open",
    )

    blind = [
        dataclasses.replace(c, capabilities=dataclasses.replace(c.capabilities, vision=False))
        if c.model_id == "claude-sonnet-5-5"
        else c
        for c in SEEDED
    ]
    needs = task(needs=CapabilityNeeds(vision=True))
    assert select(needs, AttemptCtx(), rules(), blind).decision.model_id == "claude-opus-5-5"
    small = [dataclasses.replace(c, max_input_tokens=20_000) for c in SEEDED]
    with pytest.raises(NoRouteAvailable):
        select(task(), AttemptCtx(), rules(), small)  # 20k x 1.10 headroom does not fit
    banned = rules(disabled_models=["claude-sonnet-5-5"])
    assert select(task(), AttemptCtx(), banned, SEEDED).decision.model_id == "claude-opus-5-5"
    restricted = [dataclasses.replace(c, effort_levels_allowed=("low",)) for c in SEEDED]
    _, evaluations, error = simulate(task(), AttemptCtx(), rules(), restricted)
    assert error == "no_route_available"
    assert {e.candidate.model_id: e.reasons for e in evaluations}["claude-sonnet-5-5"] == (
        "effort_unsupported",
    )


def test_retention_and_local_only_policies() -> None:
    enabled_fable = [dataclasses.replace(c, enabled=True) for c in SEEDED]
    top = task("design_architecture")
    pinned_fable = rules(tier_models={"t3_reasoning": "claude-fable-5-1"})
    assert select(top, AttemptCtx(), pinned_fable, enabled_fable).decision.model_id == (
        "claude-fable-5-1"
    )  # the tier preference beats priority
    zdr = rules(tier_models={"t3_reasoning": "claude-fable-5-1"}, zdr_required=True)
    assert select(top, AttemptCtx(), zdr, enabled_fable).decision.model_id == "claude-opus-5-5"
    local = [
        *SEEDED,
        candidate(
            "llama-3",
            provider_key="openai_compatible",
            pricing_kind="self_hosted",
            pricing=None,
            tiers=("t1_light", "t2_balanced", "t3_reasoning"),
        ),
    ]
    d = select(task(), AttemptCtx(), rules(local_only=True), local).decision
    assert (d.model_id, d.estimated_cost_usd) == ("llama-3", D(0))


def test_ties_are_broken_deterministically() -> None:
    twins = [candidate("model-a"), candidate("model-b")]
    first = select(task("integrate"), AttemptCtx(), rules(), twins).decision
    again = select(task("integrate"), AttemptCtx(), rules(), list(reversed(twins))).decision
    assert first.model_config_id == again.model_config_id


def test_observed_latency_orders_candidates_that_are_otherwise_equal() -> None:
    a, b = candidate("model-a"), candidate("model-b")
    twins = [a, b]

    def pick(latency: dict[uuid.UUID, int] | None) -> str:
        return select(
            task("integrate"), AttemptCtx(), rules(), twins, latency=latency
        ).decision.model_id

    unmeasured = pick(None)
    slower = a if unmeasured == a.model_id else b  # the one the id tie-break prefers
    faster = b if slower is a else a
    # The faster model wins the tie, whatever order the candidates come in.
    seen = {slower.model_config_id: 4200, faster.model_config_id: 1300}
    assert pick(seen) == faster.model_id
    assert pick(dict(reversed(list(seen.items())))) == faster.model_id
    # A measured model goes before one with no recent calls.
    assert pick({faster.model_config_id: 9000}) == faster.model_id
    # Medians within one step are a tie: the models do not swap places for a few milliseconds.
    assert pick({slower.model_config_id: 1010, faster.model_config_id: 1005}) == unmeasured
    assert LATENCY_STEP_MS == 500
    assert latency_rank({a.model_config_id: 1499}, a.model_config_id) == (False, 2)
    assert latency_rank({}, a.model_config_id) == (True, 0)


def test_latency_never_outranks_preference_priority_or_cost() -> None:
    cheap, dear = candidate("model-a"), candidate("claude-sonnet-5-5")
    fast_dear = {dear.model_config_id: 100, cheap.model_config_id: 30_000}
    d = select(task("integrate"), AttemptCtx(), rules(), [cheap, dear], latency=fast_dear).decision
    assert d.model_id == "model-a"  # cheaper: cost is compared before latency
    low = candidate("model-b", priority=5)
    slow_first = {low.model_config_id: 30_000, cheap.model_config_id: 100}
    d = select(task("integrate"), AttemptCtx(), rules(), [cheap, low], latency=slow_first).decision
    assert d.model_id == "model-b"  # priority is compared before latency
    # The fallback chain is ordered by the same key.
    third = candidate("model-c")
    chain = select(
        task("integrate"),
        AttemptCtx(),
        rules(),
        [cheap, third, candidate("model-d")],
        latency={third.model_config_id: 200},
    ).decision
    assert chain.model_config_id == third.model_config_id


def test_budget_gate_stops_pauses_or_downgrades() -> None:
    tight = BudgetView(remaining_usd=D("0.10"), policy="stop", scope="project")
    with pytest.raises(BudgetDenied) as denied:
        select(task(), AttemptCtx(), rules(), SEEDED, tight)
    assert (denied.value.policy, denied.value.scope) == ("stop", "project")

    downgrade = BudgetView(remaining_usd=D("0.10"), policy="downgrade_tier", scope="project")
    d = select(task(), AttemptCtx(), rules(), SEEDED, downgrade).decision
    assert (d.model_id, d.routing_reason) == ("claude-haiku-5-5", "budget_downgrade")
    assert "budget:downgrade:t1_light" in d.reason_codes
    assert d.estimated_cost_usd <= D("0.10")

    # security_review is never downgraded: the policy falls back to pause_for_approval.
    with pytest.raises(BudgetDenied) as paused:
        select(task("security_review"), AttemptCtx(), rules(), SEEDED, downgrade)
    assert paused.value.policy == "pause_for_approval"
    roomy = BudgetView(remaining_usd=D("100"), policy="stop")
    assert select(task(), AttemptCtx(), rules(), SEEDED, roomy).decision.tier == "t2_balanced"
