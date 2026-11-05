"""Cost engine (06 §8.2), retry policy (06 §7.1) and circuit breaker (06 §7.2)."""

from __future__ import annotations

import random
from decimal import Decimal

import pytest

from aifp.llm.health import CircuitBreaker
from aifp.llm.pricing import ModelPricing, PriceTier, Rates, cost_usd, estimate_cost_usd
from aifp.llm.retry import RetryPolicy
from aifp.llm.types import (
    AuthError,
    InvalidRequest,
    Overloaded,
    ProviderUnavailable,
    RateLimited,
    Refused,
    Usage,
)

D = Decimal
OPUS = ModelPricing(
    base=Rates(D("4.00"), D("20.00"), D("0.20"), D("5.00"), D("8.00")),
    batch_discount=D("0.5"),
)
HAIKU = ModelPricing(
    base=Rates(D("0.10"), D("0.50"), D("0.01"), D("0.125"), D("0.20")),
    tiers=(PriceTier(100_000, Rates(D("0.50"), D("2.50"), D("0.05"), D("0.625"), D("1.00"))),),
    batch_discount=D("0.5"),
)


# --- pricing -----------------------------------------------------------------------------------


def test_worked_example_from_06() -> None:
    """60k cached prefix read + 8k uncached input + 3k output on Opus 5.5 = $0.104."""
    cached = Usage(input_tokens=8_000, output_tokens=3_000, cache_read_input_tokens=60_000)
    assert cost_usd(cached, OPUS) == D("0.104000")
    uncached = Usage(input_tokens=68_000, output_tokens=3_000)
    assert cost_usd(uncached, OPUS) == D("0.332000")


def test_cache_writes_by_ttl_and_batch_discount() -> None:
    usage = Usage(
        input_tokens=1_000,
        output_tokens=500,
        cache_write_input_tokens=3_000,
        cache_write_5m_tokens=2_000,
        cache_write_1h_tokens=1_000,
    )
    # 1000*4 + 2000*5 + 1000*8 + 500*20 = 32000 → $0.032
    assert cost_usd(usage, OPUS) == D("0.032000")
    assert cost_usd(usage, OPUS, batch=True) == D("0.016000")  # 50% off incl. cache writes


def test_long_prompt_tier_applies_to_the_whole_request() -> None:
    small = Usage(input_tokens=100_000, output_tokens=1_000)
    large = Usage(input_tokens=60_000, output_tokens=1_000, cache_read_input_tokens=40_001)
    assert cost_usd(small, HAIKU) == D("0.010500")  # at the threshold: base rates
    # 100,001 prompt tokens → tier rates for every token (conservative "whole_request").
    assert cost_usd(large, HAIKU) == D("0.034500")


def test_self_hosted_is_never_free() -> None:
    usage = Usage(input_tokens=500_000, output_tokens=500_000)
    unpriced = ModelPricing(base=Rates(D(0), D(0)), kind="self_hosted")
    assert cost_usd(usage, unpriced) is None  # "cost not configured"
    priced = ModelPricing(base=Rates(D(0), D(0)), kind="self_hosted", infra_cost_per_mtok=D("0.3"))
    assert cost_usd(usage, priced) == D("0.300000")


def test_estimate_is_an_upper_bound_with_max_tokens_as_output() -> None:
    estimate = estimate_cost_usd(OPUS, est_input_tokens=10_000, max_tokens=4_000)
    assert estimate == D("0.120000")  # 10k*4 + 4k*20
    with_cache = estimate_cost_usd(
        OPUS, est_input_tokens=10_000, max_tokens=4_000, cache_read_share=D("0.5")
    )
    assert with_cache == D("0.101000")  # 5k*4 + 5k*0.2 + 4k*20
    actual = cost_usd(Usage(input_tokens=10_000, output_tokens=1_200), OPUS)
    assert actual is not None
    assert estimate is not None
    assert actual <= estimate
    with pytest.raises(ValueError, match="between 0 and 1"):
        estimate_cost_usd(OPUS, est_input_tokens=1, max_tokens=1, cache_read_share=D(2))


# --- retry -------------------------------------------------------------------------------------


def test_retry_after_is_honoured_and_capped() -> None:
    policy, rng = RetryPolicy(), random.Random(1)
    assert policy.delay_s(RateLimited("429", retry_after_s=2.0), 1, rng) == 2.0
    assert policy.delay_s(RateLimited("429", retry_after_s=600.0), 1, rng) == 60.0


@pytest.mark.parametrize("retry_no", [1, 2, 3])
def test_backoff_is_full_jitter_under_an_exponential_ceiling(retry_no: int) -> None:
    policy, rng = RetryPolicy(), random.Random(7)
    ceiling = min(30.0, 2 ** (retry_no - 1))
    delays = [policy.delay_s(Overloaded("529"), retry_no, rng) for _ in range(200)]
    assert all(d is not None and 0.0 <= d <= ceiling for d in delays)
    assert max(d for d in delays if d is not None) > ceiling * 0.8  # jitter spans the range


def test_retry_limits_and_non_retryable_errors() -> None:
    policy, rng = RetryPolicy(), random.Random(0)
    assert policy.delay_s(ProviderUnavailable("5xx"), 4, rng) is None  # max 3 retries
    for error in (InvalidRequest("400"), AuthError("401"), Refused("no")):
        assert policy.delay_s(error, 1, rng) is None
    rate_limited_without_header = policy.delay_s(RateLimited("429"), 1, rng)
    assert rate_limited_without_header is not None
    assert 0 <= rate_limited_without_header <= 1


# --- circuit breaker ---------------------------------------------------------------------------


class Clock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


def test_breaker_opens_after_five_consecutive_failures_then_half_opens() -> None:
    clock = Clock()
    breaker = CircuitBreaker(clock=clock)
    for _ in range(4):
        breaker.record_failure("anthropic", "m", Overloaded("529"))
    assert breaker.state("anthropic", "m") == "closed"
    breaker.record_failure("anthropic", "m", Overloaded("529"))
    assert breaker.state("anthropic", "m") == "open"
    assert breaker.allow("anthropic", "m") is False
    assert breaker.allow("anthropic", "other") is True  # per model

    clock.now += 60
    assert breaker.state("anthropic", "m") == "half_open"
    assert breaker.allow("anthropic", "m") is True  # the single probe
    assert breaker.allow("anthropic", "m") is False
    breaker.record_failure("anthropic", "m", ProviderUnavailable("5xx"))
    assert breaker.state("anthropic", "m") == "open"
    clock.now += 60
    assert breaker.state("anthropic", "m") == "open"  # doubled to 120 s
    clock.now += 60
    assert breaker.allow("anthropic", "m") is True
    breaker.record_success("anthropic", "m")
    assert breaker.state("anthropic", "m") == "closed"
    assert breaker.snapshot()[("anthropic", "m")] == "closed"


def test_breaker_open_time_is_capped_at_fifteen_minutes() -> None:
    clock = Clock()
    breaker = CircuitBreaker(clock=clock, consecutive_failures=1)
    for _ in range(12):
        breaker.record_failure("p", "m", Overloaded("529"))
        clock.now += 10_000  # past any open window → half-open
        breaker.allow("p", "m")
    breaker.record_failure("p", "m", Overloaded("529"))
    clock.now += 899
    assert breaker.state("p", "m") == "open"
    clock.now += 1
    assert breaker.state("p", "m") == "half_open"


def test_breaker_error_rate_rule_needs_enough_calls() -> None:
    clock = Clock()
    breaker = CircuitBreaker(clock=clock)
    pattern = [True, True, False] * 4  # 8 failures of 12, never 5 in a row
    for failed in pattern[:9]:
        if failed:
            breaker.record_failure("p", "m", ProviderUnavailable("5xx"))
        else:
            breaker.record_success("p", "m")
        clock.now += 1
    assert breaker.state("p", "m") == "closed"  # 9 calls: below the 10-call minimum
    breaker.record_success("p", "m")
    breaker.record_failure("p", "m", ProviderUnavailable("5xx"))
    breaker.record_failure("p", "m", ProviderUnavailable("5xx"))
    assert breaker.state("p", "m") == "open"  # 8 of 12 > 50%


def test_auth_errors_open_the_whole_provider_and_answers_count_as_health() -> None:
    clock = Clock()
    breaker = CircuitBreaker(clock=clock)
    for _ in range(10):
        breaker.record_failure("p", "m", InvalidRequest("400"))  # the provider answered
    assert breaker.state("p", "m") == "closed"
    breaker.record_failure("p", "m", AuthError("401"))
    assert breaker.allow("p", "m") is False
    assert breaker.allow("p", "another-model") is False
    assert breaker.allow("q", "m") is True
