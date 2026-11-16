"""TS-P provider failure handling (11 §4.4) against the resilient caller (06 §7)."""

from __future__ import annotations

import asyncio
import random
from typing import Any

import pytest

from aifp.llm.health import CircuitBreaker
from aifp.llm.resilient import Attempt, ResilientCaller, Target
from aifp.llm.testing.faults import Fault, FaultInjectionProvider, FaultKind
from aifp.llm.testing.scripted import ScriptedProvider, ScriptStep
from aifp.llm.types import (
    AllRoutesFailed,
    AuthError,
    ContentBlock,
    InvalidRequest,
    LLMRequest,
    Message,
    QuotaExhausted,
    Refused,
)

REQUEST = LLMRequest(
    model_config_id="placeholder",
    system=(ContentBlock.of_text("You are backend_dev."),),
    messages=(Message.user("Implement it."),),
    max_tokens=2_000,
)


def answers(n: int = 20, key: str = "anthropic") -> ScriptedProvider:
    steps = [
        ScriptStep(respond={"text": f"ok {i}", "usage": {"input_tokens": 100, "output_tokens": 5}})
        for i in range(n)
    ]
    return ScriptedProvider(steps, provider_key_value=key)


class Harness:
    def __init__(self, *, call_timeout_s: float = 600.0) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []
        self.attempts: list[Attempt] = []
        self.breaker = CircuitBreaker(clock=lambda: self.now)

        async def sleep(seconds: float) -> None:
            self.sleeps.append(seconds)
            self.now += seconds

        async def sink(attempt: Attempt) -> None:
            self.attempts.append(attempt)

        self.caller = ResilientCaller(
            breaker=self.breaker,
            call_timeout_s=call_timeout_s,
            sleep=sleep,
            rng=random.Random(42),
            on_attempt=sink,
        )

    def statuses(self) -> list[tuple[str, str, str]]:
        return [(a.model_config_id, a.status, a.reason_code) for a in self.attempts]


def faulty(at: dict[int, Fault | FaultKind], **kw: Any) -> FaultInjectionProvider:
    return FaultInjectionProvider(answers(), at=at, **kw)


def target(provider: Any, model: str = "sonnet") -> Target:
    return Target(model_config_id=model, provider_model_id=f"{model}-id", provider=provider)


async def test_rate_limit_waits_for_retry_after_then_succeeds() -> None:
    h = Harness()
    inner = answers()
    primary = FaultInjectionProvider(inner, at={0: Fault("rate_limit_429", retry_after_s=2.0)})
    result = await h.caller.call(REQUEST, [target(primary)])
    assert result.response.text == "ok 0"
    assert h.sleeps == [2.0]  # waited at least retry-after
    assert h.statuses() == [
        ("sonnet", "retryable_error", "primary"),
        ("sonnet", "success", "retry:1"),
    ]
    assert h.attempts[0].error_code == "rate_limited"
    assert h.attempts[0].http_status == 429
    assert h.attempts[1].usage is not None
    assert inner.requests[0].model_config_id == "sonnet"


async def test_overload_backs_off_then_falls_back_along_the_chain() -> None:
    h = Harness()
    primary = faulty(dict.fromkeys(range(4), "overloaded_529"))
    secondary = answers(key="openai_compat")
    result = await h.caller.call(REQUEST, [target(primary), target(secondary, "fallback-model")])
    assert result.target.model_config_id == "fallback-model"
    assert h.statuses() == [
        ("sonnet", "retryable_error", "primary"),
        ("sonnet", "retryable_error", "retry:1"),
        ("sonnet", "retryable_error", "retry:2"),
        ("sonnet", "retryable_error", "retry:3"),
        ("fallback-model", "success", "fallback:overloaded"),
    ]
    assert len(h.sleeps) == 3
    assert all(0 <= s <= cap for s, cap in zip(h.sleeps, (1, 2, 4), strict=True))


@pytest.mark.parametrize("kind", ["timeout", "connection_reset", "server_error_5xx"])
async def test_transport_failures_retry_like_5xx(kind: FaultKind) -> None:
    h = Harness()
    result = await h.caller.call(REQUEST, [target(faulty({0: kind}))])
    assert result.response.text == "ok 0"
    assert [a.status for a in h.attempts] == ["retryable_error", "success"]


async def test_refusal_is_never_retried_and_never_falls_back() -> None:
    h = Harness()
    secondary = answers(key="openai_compat")
    with pytest.raises(Refused) as refused:
        await h.caller.call(
            REQUEST,
            [target(faulty({0: Fault("refusal", category="cyber")})), target(secondary, "b")],
        )
    assert refused.value.category == "cyber"
    assert h.statuses() == [("sonnet", "fatal_error", "primary")]
    assert h.attempts[0].usage is not None  # a refused call is still priced if billed
    assert secondary.requests == []


async def test_invalid_request_is_exactly_one_call() -> None:
    h = Harness()
    primary = faulty({0: "invalid_request_400"})
    secondary = answers(key="openai_compat")
    with pytest.raises(InvalidRequest):
        await h.caller.call(REQUEST, [target(primary), target(secondary, "b")])
    assert primary.calls == 1
    assert secondary.requests == []
    assert h.statuses() == [("sonnet", "fatal_error", "primary")]


async def test_provider_down_opens_the_breaker_and_later_calls_skip_it() -> None:
    h = Harness()
    primary = FaultInjectionProvider(answers(), always="provider_down")
    secondary = answers(key="openai_compat")
    chain = [target(primary), target(secondary, "b")]

    await h.caller.call(REQUEST, chain)  # 4 failures, then fallback
    await h.caller.call(REQUEST, chain)  # 5th consecutive failure opens the breaker
    assert h.breaker.state("anthropic", "sonnet-id") == "open"
    calls_before = primary.calls
    h.attempts.clear()

    result = await h.caller.call(REQUEST, chain)
    assert result.target.model_config_id == "b"
    assert primary.calls == calls_before  # not tried at all
    assert h.statuses() == [
        ("sonnet", "skipped", "skipped:breaker_open"),
        ("b", "success", "fallback:breaker_open"),
    ]


async def test_auth_error_falls_back_and_opens_the_whole_provider() -> None:
    class Rejecting(ScriptedProvider):
        async def call(self, req: LLMRequest) -> Any:
            self.requests.append(req)
            raise AuthError("bad key", http_status=401)

    h = Harness()
    rejecting = Rejecting([], provider_key_value="anthropic")
    other = answers(key="openai_compat")
    result = await h.caller.call(REQUEST, [target(rejecting), target(other, "b")])
    assert result.target.model_config_id == "b"
    assert len(rejecting.requests) == 1  # never retried
    assert h.breaker.allow("anthropic", "any-other-model") is False


async def test_an_account_with_no_usage_left_falls_back_then_says_so() -> None:
    class Spent(ScriptedProvider):
        async def call(self, req: LLMRequest) -> Any:
            self.requests.append(req)
            msg = "You have reached your specified API usage limits"
            raise QuotaExhausted(msg, http_status=400)

    h = Harness()
    spent = Spent([], provider_key_value="anthropic")
    other = answers(key="openai_compat")
    # Another provider's model still serves the call.
    result = await h.caller.call(REQUEST, [target(spent), target(other, "b")])
    assert result.target.model_config_id == "b"
    assert len(spent.requests) == 1  # never retried
    assert h.breaker.allow("anthropic", "sonnet-id")  # the provider answered: no breaker

    # When every model is on a spent account, the caller learns it is the account, not a fault.
    with pytest.raises(QuotaExhausted, match="usage limits"):
        await h.caller.call(REQUEST, [target(spent), target(spent, "haiku")])
    # A transient failure among them keeps it a retryable routing failure.
    down = FaultInjectionProvider(answers(), always="provider_down")
    with pytest.raises(AllRoutesFailed):
        await h.caller.call(REQUEST, [target(spent), target(down, "b")])


async def test_all_routes_failing_is_a_structured_error() -> None:
    h = Harness()
    chain = [
        target(FaultInjectionProvider(answers(), always="provider_down"), "a"),
        target(FaultInjectionProvider(answers(key="other"), always="overloaded_529"), "b"),
    ]
    with pytest.raises(AllRoutesFailed) as failed:
        await h.caller.call(REQUEST, chain)
    assert failed.value.errors == ("a: provider_unavailable", "b: overloaded")
    assert [a.status for a in h.attempts].count("retryable_error") == 8


async def test_slow_stream_hits_the_per_call_timeout_and_is_retried() -> None:
    h = Harness(call_timeout_s=0.05)
    slow = faulty({0: Fault("slow_stream", delay_s=30.0)})
    result = await asyncio.wait_for(h.caller.call(REQUEST, [target(slow)]), timeout=5)
    assert result.response.text == "ok 0"
    assert h.attempts[0].error_code == "provider_unavailable"


async def test_a_running_call_is_cancellable() -> None:
    h = Harness(call_timeout_s=600.0)
    slow = faulty({0: Fault("slow_stream", delay_s=30.0)})
    task = asyncio.create_task(h.caller.call(REQUEST, [target(slow)]))
    await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, timeout=5)
    assert h.attempts == []  # nothing recorded as a provider failure
