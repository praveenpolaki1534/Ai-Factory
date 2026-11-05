"""``FaultInjectionProvider``: wraps any provider and injects faults (11 §4.4, TS-P).

Faults are injected by 0-based call index (``at``), on every call (``always``, e.g.
``provider_down``), or with a seeded probability (``probability`` + ``kinds`` + ``seed``).

| Fault                   | Injected as                                                     |
|-------------------------|-----------------------------------------------------------------|
| ``rate_limit_429``      | ``RateLimited`` with ``retry_after_s`` (default 2 s)            |
| ``overloaded_529``      | ``Overloaded`` (HTTP 529)                                       |
| ``server_error_5xx``    | ``ProviderUnavailable`` (HTTP 500 by default)                   |
| ``timeout``             | ``ProviderUnavailable`` (client timeout)                        |
| ``connection_reset``    | ``ProviderUnavailable`` (connection reset)                      |
| ``invalid_request_400`` | ``InvalidRequest`` (HTTP 400)                                   |
| ``provider_down``       | ``ProviderUnavailable`` (HTTP 503)                              |
| ``refusal``             | a response with ``stop_reason=refusal`` and a category          |
| ``malformed_tool_json`` | a ``tool_use`` whose input is an unparseable JSON string        |
| ``truncated_max_tokens``| a partial ``tool_use`` with ``stop_reason=max_tokens``          |
| ``slow_stream``         | the inner answer after ``delay_s`` (a per-call timeout trips)   |
"""

from __future__ import annotations

import asyncio
import random
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from aifp.llm.provider import Done, LLMProvider, ProviderCapabilities, StreamEvent, UsageUpdate
from aifp.llm.tokens import DEFAULT_HEURISTIC
from aifp.llm.types import (
    ContentBlock,
    InvalidRequest,
    LLMRequest,
    LLMResponse,
    Overloaded,
    ProviderUnavailable,
    RateLimited,
    StopReason,
    Usage,
)

FaultKind = Literal[
    "rate_limit_429",
    "overloaded_529",
    "server_error_5xx",
    "timeout",
    "connection_reset",
    "invalid_request_400",
    "provider_down",
    "refusal",
    "malformed_tool_json",
    "truncated_max_tokens",
    "slow_stream",
]


@dataclass(frozen=True, slots=True)
class Fault:
    kind: FaultKind
    retry_after_s: float | None = 2.0
    status: int = 500
    delay_s: float = 2.0
    category: str = "cyber"


@dataclass
class FaultInjectionProvider:
    inner: LLMProvider
    at: Mapping[int, Fault | FaultKind] = field(default_factory=dict)
    always: Fault | FaultKind | None = None
    probability: float = 0.0
    kinds: Sequence[FaultKind] = ()
    seed: int = 0
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    calls: int = 0
    injected: list[tuple[int, FaultKind]] = field(default_factory=list)
    _rng: random.Random = field(init=False)

    def __post_init__(self) -> None:
        self._rng = random.Random(self.seed)  # noqa: S311 - seeded test randomness

    @property
    def provider_key(self) -> str:
        return self.inner.provider_key

    def capabilities(self, provider_model_id: str) -> ProviderCapabilities:
        return self.inner.capabilities(provider_model_id)

    def _fault(self, index: int) -> Fault | None:
        chosen = self.at.get(index, self.always)
        if chosen is None and self.kinds and self._rng.random() < self.probability:
            chosen = self._rng.choice(list(self.kinds))
        if chosen is None:
            return None
        return chosen if isinstance(chosen, Fault) else Fault(chosen)

    async def call(self, req: LLMRequest) -> LLMResponse:
        index = self.calls
        self.calls += 1
        fault = self._fault(index)
        if fault is None:
            return await self.inner.call(req)
        self.injected.append((index, fault.kind))
        where: dict[str, Any] = {"provider": self.provider_key, "model": req.model_config_id}
        match fault.kind:
            case "rate_limit_429":
                raise RateLimited(
                    "injected 429", retry_after_s=fault.retry_after_s, http_status=429, **where
                )
            case "overloaded_529":
                raise Overloaded("injected 529", http_status=529, **where)
            case "server_error_5xx":
                raise ProviderUnavailable(
                    f"injected {fault.status}", http_status=fault.status, **where
                )
            case "timeout":
                raise ProviderUnavailable("injected client timeout", **where)
            case "connection_reset":
                raise ProviderUnavailable("injected connection reset", **where)
            case "invalid_request_400":
                raise InvalidRequest("injected 400", http_status=400, **where)
            case "provider_down":
                raise ProviderUnavailable("injected outage", http_status=503, **where)
            case "slow_stream":
                await self.sleep(fault.delay_s)
                return await self.inner.call(req)
            case "refusal":
                return self._response(
                    req, (), StopReason.REFUSAL, {"type": "refusal", "category": fault.category}
                )
            case "malformed_tool_json":
                block = ContentBlock.of_tool_use("toolu_fault", "fs.apply_patch", '{"path": ')
                return self._response(req, (block,), StopReason.TOOL_USE, None)
            case "truncated_max_tokens":
                block = ContentBlock.of_tool_use("toolu_fault", "fs.apply_patch", {"path": "a"})
                return self._response(req, (block,), StopReason.MAX_TOKENS, None)

    def _response(
        self,
        req: LLMRequest,
        content: tuple[ContentBlock, ...],
        stop: StopReason,
        details: dict[str, Any] | None,
    ) -> LLMResponse:
        return LLMResponse(
            content=content,
            stop_reason=stop,
            stop_details=details,
            usage=Usage(
                input_tokens=DEFAULT_HEURISTIC.request_tokens(req),
                output_tokens=0 if stop is StopReason.REFUSAL else req.max_tokens,
                source="estimated",
            ),
            provider_model_id=req.model_config_id,
            provider_request_id=f"fault-{self.calls}",
            latency_ms=0,
        )

    async def stream(self, req: LLMRequest) -> AsyncIterator[StreamEvent]:
        response = await self.call(req)
        yield UsageUpdate(response.usage)
        yield Done(response)

    async def count_tokens(self, req: LLMRequest) -> int | None:
        return await self.inner.count_tokens(req)

    async def list_models(self) -> list[dict[str, Any]]:
        return await self.inner.list_models()

    async def health_probe(self, provider_model_id: str) -> bool:
        return self.always is None and await self.inner.health_probe(provider_model_id)
