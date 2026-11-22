"""Cache lifetime and cache share (G-16, 07 §3.4, §7.3): when the role block asks for the
one-hour lifetime, that the plan it gives is still valid, and how much of a call's input the
cost estimate may price as cache reads."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

import pytest

from aifp.context.builder import ContextItem, build_context
from aifp.llm.adapters.anthropic import CLAUDE_CAPABILITIES
from aifp.llm.cacheshare import DEFAULT_SHARE, MAX_SHARE, MIN_CALLS, expected_share
from aifp.llm.caching import ROLE_REUSE_TASKS, CachePlanner, role_ttl
from aifp.llm.pricing import ModelPricing, Rates, estimate_cost_usd
from aifp.llm.provider import CONSERVATIVE
from aifp.llm.types import LLMRequest, ToolSpec

D = Decimal
CLAUDE = CLAUDE_CAPABILITIES["claude-opus-5-5"]
TOOL = ToolSpec("fs.read", "Read a file", {"type": "object", "properties": {}})


def _request(role_tasks: int) -> LLMRequest:
    built = build_context(
        [
            ContextItem.of("L1", "playbook:backend_dev", "You are the backend developer. " * 300),
            ContextItem.of("L2", "mem:project_summary", "A FastAPI and React order desk. " * 100),
            ContextItem.of("L3", "mem:architecture_summary", "Modular monolith. " * 100),
            ContextItem.of("L5", "task:spec", "Add a refund endpoint. " * 100, required=True),
        ],
        task_type="implement_backend",
        max_input_tokens=200_000,
        max_tokens=16_000,
        tools=(TOOL,),
        bp1_ttl=role_ttl(role_tasks),
    )
    return LLMRequest(
        model_config_id="m",
        system=built.system_blocks,
        messages=(built.first_user_message,),
        tools=(TOOL,),
        request_cache_ttl="5m",
    )


@pytest.mark.parametrize(
    ("role_tasks", "ttl"),
    [(0, "5m"), (1, "5m"), (ROLE_REUSE_TASKS - 1, "5m"), (ROLE_REUSE_TASKS, "1h"), (40, "1h")],
)
def test_the_role_block_asks_for_an_hour_only_when_enough_tasks_reuse_it(
    role_tasks: int, ttl: str
) -> None:
    assert role_ttl(role_tasks) == ttl


def test_a_one_hour_role_block_gives_a_valid_plan_with_longer_lifetimes_first() -> None:
    planned = CachePlanner().plan(_request(ROLE_REUSE_TASKS), CLAUDE)
    assert planned.plan == {"bp1": "1h", "bp2": "5m", "bp3": "5m", "auto": "5m"}
    blocks = [*planned.request.system, *planned.request.messages[0].content]
    ttls = [b.cache.ttl for b in blocks if b.cache is not None]
    assert ttls == ["1h", "5m", "5m"]
    assert "1h" not in ttls[ttls.index("5m") :]  # the adapter's rule (07 §3.4)
    assert len(ttls) + 1 <= CLAUDE.max_cache_breakpoints


def test_a_role_with_few_tasks_keeps_the_five_minute_plan() -> None:
    planned = CachePlanner().plan(_request(ROLE_REUSE_TASKS - 1), CLAUDE)
    assert planned.plan == {"bp1": "5m", "bp2": "5m", "bp3": "5m", "auto": "5m"}


def test_the_lifetime_does_not_change_the_cached_bytes() -> None:
    short, long = _request(1), _request(ROLE_REUSE_TASKS)
    planner = CachePlanner()
    assert planner.plan(short, CLAUDE).prompt_sha256 == planner.plan(long, CLAUDE).prompt_sha256
    assert [b.text for b in short.system] == [b.text for b in long.system]


def test_a_model_without_explicit_caching_gets_no_one_hour_marker() -> None:
    planned = CachePlanner().plan(_request(ROLE_REUSE_TASKS), CONSERVATIVE)
    assert planned.plan["bp1"] == "dropped:no_explicit_caching"
    assert all(b.cache is None for b in planned.request.system)
    below = replace(CLAUDE, min_cacheable_tokens=1_000_000)
    assert CachePlanner().plan(_request(ROLE_REUSE_TASKS), below).plan["bp1"] == (
        "dropped:below_min_prefix"
    )


# --- the cache share of a cost estimate -------------------------------------------------------

PRICING = ModelPricing(base=Rates(D("5"), D("25"), D("0.5"), D("6.25"), D("10")))


def test_no_history_or_too_little_prices_the_call_as_a_cache_miss() -> None:
    assert DEFAULT_SHARE == 0
    assert expected_share(0, 0, 0) == DEFAULT_SHARE
    assert expected_share(9_000, 10_000, MIN_CALLS - 1) == DEFAULT_SHARE
    assert expected_share(0, 10_000, 20) == DEFAULT_SHARE


def test_the_assumed_share_stays_below_the_observed_one() -> None:
    assert expected_share(5_000, 10_000, 10) == D("0.40")  # 80% of the 50% seen
    assert expected_share(1_234, 10_000, 10) == D("0.09")  # rounded down, never up
    assert expected_share(9_900, 10_000, 10) == D("0.79")
    assert expected_share(10_000, 10_000, 10) == MAX_SHARE
    assert expected_share(20_000, 10_000, 10) == MAX_SHARE  # bad data cannot push it past 0.8
    for read in range(0, 10_001, 250):
        assert expected_share(read, 10_000, 10) <= D(read) / D(10_000)


def test_an_estimate_with_the_observed_share_is_lower_but_never_by_more_than_was_seen() -> None:
    miss = estimate_cost_usd(PRICING, est_input_tokens=100_000, max_tokens=16_000)
    share = expected_share(60_000, 100_000, 12)  # 60% read from the cache → 0.48 assumed
    assert share == D("0.48")
    seen = estimate_cost_usd(
        PRICING, est_input_tokens=100_000, max_tokens=16_000, cache_read_share=share
    )
    assert miss == D("0.9")
    assert seen is not None
    # 48k tokens at the cache-read price instead of the input price: 48k * (5 - 0.5) / 1M.
    assert miss - seen == D("0.216")
    # What the calls really cost on their input with 60% read: the estimate stays above it.
    actual_input = D(40_000) * 5 / 1_000_000 + D(60_000) * D("0.5") / 1_000_000
    output = D(16_000) * 25 / 1_000_000
    assert seen >= actual_input + output
