"""Resilient calls: retries, circuit breaker and the fallback chain (06 §7.1-7.4, 11 TS-P).

This is the transport half of ``LLMGateway.call()`` (06 §2). Budget reservation, routing and the
usage ledger wrap it in later P2 slices. Every transport attempt is reported through
``on_attempt``, including failed and skipped ones; the ledger turns each into a ``model_usage``
row (06 §7.1).

For each target of the chain, in order:

1. If the breaker is open for the (provider, model), skip it (``skipped:breaker_open``).
2. Call with a per-call timeout. A timeout counts as ``ProviderUnavailable``.
3. Success: close the breaker and return. A ``refusal`` stop reason (after any server-side fallback)
   raises :class:`Refused` at once. It is never retried with the same prompt (06 §7.4).
4. ``InvalidRequest``, ``ContextTooLarge``, ``Refused`` and ``BudgetDenied`` raise at once: no
   retry, no fallback (a bug, a context to shrink, or a policy outcome).
5. Retryable errors wait per :class:`RetryPolicy` and try again. When retries run out, or for
   ``AuthError``/``NotFound``/``QuotaExhausted``, move to the next target
   (``fallback:<error code>``).

When every target failed or was skipped, :class:`AllRoutesFailed` lists why; when every target
refused because its account has no usage left, the last :class:`QuotaExhausted` is raised so the
caller pauses instead of retrying.
"""

from __future__ import annotations

import asyncio
import random
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from typing import Literal

from aifp.llm.health import CircuitBreaker
from aifp.llm.provider import LLMProvider
from aifp.llm.retry import RetryPolicy
from aifp.llm.types import (
    AllRoutesFailed,
    BudgetDenied,
    ContextTooLarge,
    InvalidRequest,
    LLMError,
    LLMRequest,
    LLMResponse,
    ProviderUnavailable,
    QuotaExhausted,
    Refused,
    StopReason,
    Usage,
)

AttemptStatus = Literal["success", "retryable_error", "fatal_error", "skipped"]
DEFAULT_CALL_TIMEOUT_S = 600.0
_RAISE_AT_ONCE = (InvalidRequest, ContextTooLarge, Refused, BudgetDenied)


@dataclass(frozen=True, slots=True)
class Target:
    model_config_id: str
    provider_model_id: str
    provider: LLMProvider
    # This target's own request (e.g. cache breakpoints planned for its model); None = the call's.
    request: LLMRequest | None = None


@dataclass(frozen=True, slots=True)
class Attempt:
    seq: int  # 1-based, across the whole call
    model_config_id: str
    provider_key: str
    provider_model_id: str
    status: AttemptStatus
    reason_code: str  # "primary" | "retry:<n>" | "fallback:<code>" | "skipped:breaker_open"
    error_code: str | None = None
    http_status: int | None = None
    usage: Usage | None = None
    latency_ms: int | None = None


@dataclass(frozen=True, slots=True)
class CallResult:
    response: LLMResponse
    target: Target
    attempts: tuple[Attempt, ...]


AttemptSink = Callable[[Attempt], Awaitable[None]]


class ResilientCaller:
    def __init__(
        self,
        *,
        breaker: CircuitBreaker,
        policy: RetryPolicy | None = None,
        call_timeout_s: float = DEFAULT_CALL_TIMEOUT_S,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        rng: random.Random | None = None,
        on_attempt: AttemptSink | None = None,
    ) -> None:
        self._breaker = breaker
        self._policy = policy or RetryPolicy()
        self._timeout = call_timeout_s
        self._sleep = sleep
        self._rng = rng or random.Random()  # noqa: S311 - jitter, not security
        self._on_attempt = on_attempt

    async def call(self, request: LLMRequest, chain: Sequence[Target]) -> CallResult:
        attempts: list[Attempt] = []
        failures: list[str] = []
        quota: list[QuotaExhausted] = []  # one per target whose account has no usage left
        reason = "primary"

        async def record(target: Target, status: AttemptStatus, **fields: object) -> None:
            attempt = Attempt(
                seq=len(attempts) + 1,
                model_config_id=target.model_config_id,
                provider_key=target.provider.provider_key,
                provider_model_id=target.provider_model_id,
                status=status,
                reason_code=reason,
                **fields,  # type: ignore[arg-type]
            )
            attempts.append(attempt)
            if self._on_attempt is not None:
                await self._on_attempt(attempt)

        for target in chain:
            key = (target.provider.provider_key, target.provider_model_id)
            if not self._breaker.allow(*key):
                reason = "skipped:breaker_open"
                await record(target, "skipped")
                failures.append(f"{target.model_config_id}: breaker open")
                reason = "fallback:breaker_open"
                continue
            retry_no = 0
            while True:
                started = time.perf_counter()
                try:
                    async with asyncio.timeout(self._timeout):
                        response = await target.provider.call(
                            replace(
                                target.request or request,
                                model_config_id=target.model_config_id,
                            )
                        )
                except TimeoutError:
                    error: LLMError = ProviderUnavailable(
                        f"No answer within {self._timeout:g} s",
                        provider=key[0],
                        model=key[1],
                    )
                except LLMError as exc:
                    error = exc
                else:
                    self._breaker.record_success(*key)
                    latency = response.latency_ms
                    if response.stop_reason is StopReason.REFUSAL:
                        await record(
                            target,
                            "fatal_error",
                            error_code=Refused.code,
                            usage=response.usage,
                            latency_ms=latency,
                        )
                        category = (response.stop_details or {}).get("category")
                        raise Refused(
                            "The model declined the request",
                            category=str(category) if category is not None else None,
                            provider=key[0],
                            model=response.provider_model_id,
                            request_id=response.provider_request_id,
                        )
                    await record(target, "success", usage=response.usage, latency_ms=latency)
                    return CallResult(response, target, tuple(attempts))

                self._breaker.record_failure(*key, error)
                await record(
                    target,
                    "retryable_error" if error.retryable else "fatal_error",
                    error_code=error.code,
                    http_status=error.http_status,
                    latency_ms=round((time.perf_counter() - started) * 1000),
                )
                if isinstance(error, _RAISE_AT_ONCE):
                    raise error
                retry_no += 1
                delay = self._policy.delay_s(error, retry_no, self._rng)
                if delay is None or not self._breaker.allow(*key):
                    failures.append(f"{target.model_config_id}: {error.code}")
                    if isinstance(error, QuotaExhausted):
                        quota.append(error)
                    reason = f"fallback:{error.code}"
                    break
                await self._sleep(delay)
                reason = f"retry:{retry_no}"

        if quota and len(quota) == len(failures):
            raise quota[-1]
        raise AllRoutesFailed(
            "Every model in the fallback chain failed or was unavailable",
            errors=tuple(failures),
        )
