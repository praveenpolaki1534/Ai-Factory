"""The provider contract every adapter and test double implements (06 §3.2).

``LLMRequest.model_config_id`` names a registry row. A provider resolves it to the provider's
own model id through a :class:`ModelResolver`; the registry implements that (06 §5), and tests use
:class:`StaticModels`.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from aifp.llm.types import LLMRequest, LLMResponse, NotFound, Usage


@dataclass(frozen=True, slots=True)
class ProviderCapabilities:
    tools: bool
    strict_tools: bool
    forced_tool_choice: bool  # False on claude-opus-5-5 / claude-sonnet-5-5 / claude-fable-5-1
    structured_output: bool  # native JSON-schema output
    vision: bool
    documents_pdf: bool
    thinking: Literal["none", "adaptive", "budget"]
    thinking_can_disable: bool
    effort_levels: tuple[str, ...]  # () when unsupported
    default_effort: str | None
    assistant_prefill: bool
    prompt_caching: Literal["explicit", "automatic", "both", "none", "unknown"]
    max_cache_breakpoints: int
    min_cacheable_tokens: int | None
    mid_conversation_system: bool
    token_counting: Literal["endpoint", "local", "heuristic"]
    batch_api: bool
    refusal_fallbacks: bool  # server-side `fallbacks` available for this model/platform
    max_input_tokens: int
    max_output_tokens: int


# The most conservative flags (06 §4.4): nothing is assumed until onboarding verifies it.
CONSERVATIVE = ProviderCapabilities(
    tools=False,
    strict_tools=False,
    forced_tool_choice=False,
    structured_output=False,
    vision=False,
    documents_pdf=False,
    thinking="none",
    thinking_can_disable=True,
    effort_levels=(),
    default_effort=None,
    assistant_prefill=False,
    prompt_caching="unknown",
    max_cache_breakpoints=0,
    min_cacheable_tokens=None,
    mid_conversation_system=False,
    token_counting="heuristic",  # noqa: S106 - a capability value, not a secret
    batch_api=False,
    refusal_fallbacks=False,
    max_input_tokens=8_000,
    max_output_tokens=4_000,
)


# --- streaming events ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TextDelta:
    index: int
    text: str


@dataclass(frozen=True, slots=True)
class ToolInputDelta:
    index: int
    partial_json: str


@dataclass(frozen=True, slots=True)
class BlockStop:
    index: int


@dataclass(frozen=True, slots=True)
class UsageUpdate:
    usage: Usage


@dataclass(frozen=True, slots=True)
class Done:
    response: LLMResponse


StreamEvent = TextDelta | ToolInputDelta | BlockStop | UsageUpdate | Done


# --- protocol -----------------------------------------------------------------------------------


class ModelResolver(Protocol):
    def provider_model_id(self, model_config_id: str) -> str: ...


@dataclass(frozen=True, slots=True)
class StaticModels:
    """A fixed ``model_config_id → provider model id`` table (tests, bootstrap)."""

    models: Mapping[str, str] = field(default_factory=dict)

    def provider_model_id(self, model_config_id: str) -> str:
        try:
            return self.models[model_config_id]
        except KeyError:
            msg = f"unknown model configuration {model_config_id!r}"
            raise NotFound(msg) from None


class LLMProvider(Protocol):
    @property
    def provider_key(self) -> str: ...  # "anthropic" | "openai" | "gemini" | "openai_compat"

    def capabilities(self, provider_model_id: str) -> ProviderCapabilities: ...

    async def call(self, req: LLMRequest) -> LLMResponse: ...

    def stream(self, req: LLMRequest) -> AsyncIterator[StreamEvent]: ...

    async def count_tokens(self, req: LLMRequest) -> int | None: ...

    async def list_models(self) -> list[dict[str, Any]]: ...

    async def health_probe(self, provider_model_id: str) -> bool: ...
