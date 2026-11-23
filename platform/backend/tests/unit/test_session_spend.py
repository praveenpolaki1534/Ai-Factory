"""A Claude session's spend against the platform's limits (G-06): the parts without a database.

The reservations themselves are the budget manager's (integration tests); here: what a session's
running total adds to what was charged, the imputed cost, and how the session runtime ends an
attempt at a refusal.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any, cast

import pytest

from aifp.agents.guards import LoopGuard
from aifp.agents.runtime import AttemptResult, Outcome
from aifp.agents.session import Turn
from aifp.agents.session_runtime import SessionAgentRuntime, _Attempt
from aifp.agents.session_spend import (
    HOLD_OUTPUT_TOKENS,
    IMPUTED,
    UNKNOWN,
    SessionMeter,
    Tally,
    counted_tokens,
    for_tier,
    hold_for,
    imputed_cost,
    registered,
    since,
)
from aifp.agents.store import ExecutionStore
from aifp.llm.adapters.anthropic import CLAUDE_CAPABILITIES
from aifp.llm.pricing import ModelPricing, Rates
from aifp.llm.router import Candidate
from aifp.llm.types import BudgetDenied, CallLimitReached, RoleTokenLimitReached, Usage

D = Decimal


def candidate(model_id: str, *, priced: bool = True, **overrides: Any) -> Candidate:
    values: dict[str, Any] = {
        "model_config_id": uuid.uuid5(uuid.NAMESPACE_URL, model_id),
        "model_id": model_id,
        "provider_key": "anthropic",
        "tiers": ("t2_balanced",),
        "enabled": True,
        "availability_status": "available",
        "pricing_status": "verified",
        "pricing_kind": "api",
        # USD per million tokens: input 2, output 10, cache reads 0.2, cache writes 2.5 / 4.
        "pricing": ModelPricing(base=Rates(D(2), D(10), D("0.2"), D("2.5"), D(4)))
        if priced
        else None,
        "capabilities": CLAUDE_CAPABILITIES["claude-sonnet-5-5"],
        "effort_levels_allowed": ("low", "medium", "high"),
        "max_input_tokens": 1_000_000,
        "max_output_tokens": 128_000,
        "requires_retention_days": None,
        "priority": 10,
    }
    values.update(overrides)
    return Candidate(**values)


SONNET = candidate("claude-sonnet-5-5")
CALL = Usage(input_tokens=100, output_tokens=20, cache_read_input_tokens=1000)


def test_a_budget_counts_cache_reads_at_a_tenth() -> None:
    assert counted_tokens(CALL) == 100 + 20 + 100
    written = Usage(input_tokens=2, output_tokens=6, cache_write_input_tokens=93_140)
    assert counted_tokens(written) == 93_148


def test_a_served_model_is_priced_by_the_longest_registry_name_that_prefixes_it() -> None:
    family = candidate("claude-sonnet")
    assert registered("claude-sonnet-5-5-20261001", [family, SONNET]) is SONNET
    assert registered("claude-sonnet-4", [family, SONNET]) is family
    assert registered("some-new-model", [family, SONNET]) is None
    assert registered(None, [SONNET]) is None
    # A registry row with no tier routes nothing and prices nothing.
    assert registered("claude-sonnet-5-5", [candidate("claude-sonnet-5-5", tiers=())]) is None


def test_imputed_cost_is_the_list_price_and_unknown_is_never_zero() -> None:
    # 100 x 2 + 1000 x 0.2 + 20 x 10 = 600 per million.
    assert imputed_cost(CALL, SONNET) == D("0.000600")
    assert imputed_cost(CALL, None) is None  # not in the registry
    assert imputed_cost(CALL, candidate("claude-sonnet-5-5", priced=False)) is None


def test_the_estimate_before_a_model_is_named_uses_the_tiers_first_priced_model() -> None:
    late = candidate("model-b", priority=20)
    unpriced = candidate("model-a", priced=False, priority=1)
    disabled = candidate("model-c", priority=2, enabled=False)
    assert for_tier("t2_balanced", [late, unpriced, disabled, SONNET]) is SONNET
    assert for_tier("t3_reasoning", [late, SONNET]) is None
    assert for_tier(None, [SONNET]) is None


def test_a_hold_is_the_calls_prompt_plus_the_output_ceiling() -> None:
    hold = hold_for(CALL)
    assert hold.output_tokens == HOLD_OUTPUT_TOKENS
    assert counted_tokens(hold) == 100 + 100 + HOLD_OUTPUT_TOKENS


def test_each_token_is_charged_once_as_the_running_total_grows() -> None:
    tally = Tally()
    first = Usage(input_tokens=100, output_tokens=6, cache_read_input_tokens=1000)
    assert tally.charge(first, SONNET) == (D("0.000460"), 206)
    # Nothing new: nothing charged, and not marked as unpriced.
    assert tally.charge(first, SONNET) == (D(0), 0)
    # The result corrects the output upwards and a second call adds its prompt.
    grown = Usage(input_tokens=200, output_tokens=637, cache_read_input_tokens=3000)
    cost, tokens = tally.charge(grown, SONNET)
    assert cost is not None
    assert tokens == 100 + 631 + 200
    assert tally.charged == grown
    spent = tally.spent()
    assert (spent.basis, spent.cost_usd) == (IMPUTED, D("0.000460") + cost)
    # In total exactly what the whole usage costs, give or take the rounding of each part.
    whole = imputed_cost(grown, SONNET)
    assert whole is not None
    assert spent.cost_usd is not None
    assert abs(spent.cost_usd - whole) <= D("0.000002")


def test_a_total_corrected_downwards_in_one_part_never_gives_tokens_back() -> None:
    charged = Usage(input_tokens=100, output_tokens=50, cache_read_input_tokens=1000)
    now = Usage(input_tokens=90, output_tokens=80, cache_read_input_tokens=1000)
    delta = since(now, charged)
    assert (delta.input_tokens, delta.output_tokens, delta.cache_read_input_tokens) == (0, 30, 0)


def test_usage_that_cannot_be_priced_makes_the_attempts_cost_unknown() -> None:
    tally = Tally()
    tally.charge(CALL, SONNET)
    cost, tokens = tally.charge(Usage(input_tokens=300, output_tokens=40), None)
    assert (cost, tokens) == (None, 220)  # the tokens still count
    spent = tally.spent()
    assert (spent.cost_usd, spent.basis) == (None, UNKNOWN)  # not the part that was priced


# --- the session runtime at a refusal -----------------------------------------------------------


class _Refusing:
    """Stands in for the meter's database half: admits ``allowed`` calls, then refuses."""

    def __init__(self, allowed: int, refusal: Exception) -> None:
        self.allowed, self.refusal = allowed, refusal
        self.seen: list[tuple[int, str | None]] = []

    async def next_call(self, total: Usage, prompt: Usage | None, model: str | None) -> None:
        self.seen.append((total.input_tokens, model))
        if len(self.seen) > self.allowed:
            raise self.refusal


class _Transcript:
    async def message(self, *args: Any, **kwargs: Any) -> None:
        return None

    async def event(self, *args: Any, **kwargs: Any) -> None:
        return None


def attempt(meter: _Refusing) -> _Attempt:
    return _Attempt(
        result=AttemptResult(Outcome.FAILED),
        guard=LoopGuard(),
        max_tool_turns=40,
        meter=cast(SessionMeter, meter),
    )


async def drive(a: _Attempt, turns: list[Turn]) -> None:
    runtime = SessionAgentRuntime.__new__(SessionAgentRuntime)  # _turn uses no other part
    for turn in turns:
        await runtime._turn(turn, a, cast(ExecutionStore, _Transcript()))


def turn(message_id: str, model: str = "claude-sonnet-5-5", usage: Usage | None = CALL) -> Turn:
    return Turn(message_id, model, text=("working",), usage=usage)


async def test_every_new_message_after_the_first_is_one_more_model_call() -> None:
    meter = _Refusing(allowed=10, refusal=RuntimeError())
    a = attempt(meter)
    # msg_1 arrives in two parts; the CLI's own notice (<synthetic>) is not a model call.
    notice = turn("note", "<synthetic>", usage=None)
    await drive(a, [turn("msg_1"), turn("msg_1"), notice, turn("msg_2")])
    assert meter.seen == [(200, "claude-sonnet-5-5")]  # the first call was admitted at the start
    await drive(a, [turn("msg_3")])
    assert len(meter.seen) == 2
    assert not a.ended.is_set()


async def test_a_session_at_the_runs_call_limit_ends_like_an_api_attempt() -> None:
    refusal = CallLimitReached("The run has made its 3000 model calls", limit=3000, calls=3000)
    a = attempt(_Refusing(allowed=0, refusal=refusal))
    await drive(a, [turn("msg_1"), turn("msg_2")])
    assert a.ended.is_set()
    assert (a.result.outcome, a.result.error_class) == (Outcome.CALL_LIMIT, "cancelled")
    assert (a.result.error_message or "").startswith("call_limit: ")


async def test_a_session_over_the_tasks_ceiling_ends_as_a_budget_denial() -> None:
    refusal = BudgetDenied("The task budget has no room for this call", policy="stop", scope="task")
    a = attempt(_Refusing(allowed=1, refusal=refusal))
    await drive(a, [turn("msg_1"), turn("msg_2")])
    assert not a.ended.is_set()  # the second call fitted
    await drive(a, [turn("msg_3")])
    assert (a.result.outcome, a.result.error_class) == (Outcome.BUDGET_DENIED, "budget_denied")
    assert a.result.denied is refusal  # the orchestrator blocks the task from this


async def test_a_session_over_its_roles_tokens_ends_as_the_role_limit() -> None:
    refusal = RoleTokenLimitReached("too many", role="backend_dev", limit=10_000, needed=12_000)
    a = attempt(_Refusing(allowed=0, refusal=refusal))
    await drive(a, [turn("msg_1"), turn("msg_2")])
    assert (a.result.outcome, a.result.error_class) == (Outcome.ROLE_LIMIT, "cancelled")
    assert a.result.limited is refusal
    assert (a.result.error_message or "").startswith("role_token_limit: ")


@pytest.mark.parametrize("outcome", [Outcome.BUDGET_DENIED, Outcome.CALL_LIMIT])
def test_the_first_stop_condition_decides(outcome: Outcome) -> None:
    a = attempt(_Refusing(allowed=0, refusal=RuntimeError()))
    a.end(Outcome.REPORTED)
    SessionAgentRuntime._refused(a, BudgetDenied("late", policy="stop", scope="task"))
    assert a.result.outcome is Outcome.REPORTED


async def test_a_call_started_after_the_attempt_ended_is_not_admitted() -> None:
    meter = _Refusing(allowed=10, refusal=RuntimeError())
    a = attempt(meter)
    await drive(a, [turn("msg_1"), turn("msg_2")])
    a.end(Outcome.REPORTED)  # the session is being interrupted
    await drive(a, [turn("msg_3")])
    assert len(meter.seen) == 1  # msg_3's tokens are settled from the open hold at the close
    assert a.result.outcome is Outcome.REPORTED
