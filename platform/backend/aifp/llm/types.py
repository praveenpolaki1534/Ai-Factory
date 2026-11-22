"""Normalized LLM request/response types and the error hierarchy (06 §3.1, §3.3).

Every provider adapter and every test double speaks these types, so routing, budgets, caching and
the usage ledger run unchanged against real and substituted providers (11 §4).

Additions to 06 §3.1:
- ``ContentBlock.type`` also allows ``"opaque"``: provider blocks the platform does not interpret
  (redacted thinking, server-side fallback markers, compaction). ``data`` holds the provider's own
  representation; adapters send it back verbatim, so the history stays valid for the provider.
- Small constructors (``ContentBlock.of_text`` …) and ``LLMResponse.text`` / ``tool_calls``.
- ``LLMResponse.usage_by_model`` for calls served by more than one model (server-side fallback).
- ``AllRoutesFailed`` ends a call whose whole fallback chain failed (TS-P "structured error").
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Literal

Effort = Literal["low", "medium", "high", "xhigh", "max"]
CacheTtl = Literal["5m", "1h"]
BlockType = Literal["text", "image", "document", "tool_use", "tool_result", "thinking", "opaque"]


class Role(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"
    SYSTEM = "system"  # mid-conversation system message, only where the capability allows


@dataclass(frozen=True, slots=True)
class CacheHint:
    """Where the ContextBuilder (07) wants a cache breakpoint: *after* the carrying block.

    ``slot`` names the breakpoint of the canonical layout (07 §3.1): ``bp1`` after L1, ``bp2``
    after L3, ``bp3`` after the first user message. The CachePlanner uses it; adapters ignore it.
    """

    ttl: CacheTtl = "5m"
    slot: Literal["bp1", "bp2", "bp3"] | None = None


@dataclass(frozen=True, slots=True)
class ContentBlock:
    type: BlockType
    text: str | None = None
    # image/document: {"source": …}; tool_use: {"id", "name", "input"};
    # tool_result: {"tool_use_id", "content"?} (``content`` instead of ``text`` when the result
    # carries a picture: a list of text and image parts); thinking/opaque: the provider's block
    # verbatim.
    data: dict[str, Any] | None = None
    cache: CacheHint | None = None
    is_error: bool = False  # tool_result error flag

    @staticmethod
    def of_text(text: str, *, cache: CacheHint | None = None) -> ContentBlock:
        return ContentBlock("text", text=text, cache=cache)

    @staticmethod
    def of_tool_use(tool_use_id: str, name: str, tool_input: Any) -> ContentBlock:
        return ContentBlock("tool_use", data={"id": tool_use_id, "name": name, "input": tool_input})

    @staticmethod
    def of_tool_result(
        tool_use_id: str, content: str, *, is_error: bool = False, cache: CacheHint | None = None
    ) -> ContentBlock:
        return ContentBlock(
            "tool_result",
            text=content,
            data={"tool_use_id": tool_use_id},
            is_error=is_error,
            cache=cache,
        )

    @staticmethod
    def of_tool_result_with_image(
        tool_use_id: str, content: str, *, media_type: str, data: str, is_error: bool = False
    ) -> ContentBlock:
        """A tool result that shows the model a picture beside its text (a screenshot):
        ``data`` is the image, base64. Only for a model that reads images."""
        image = {"type": "base64", "media_type": media_type, "data": data}
        parts = [{"type": "text", "text": content}, {"type": "image", "source": image}]
        return ContentBlock(
            "tool_result",
            data={"tool_use_id": tool_use_id, "content": parts},
            is_error=is_error,
        )


@dataclass(frozen=True, slots=True)
class Message:
    role: Role
    content: tuple[ContentBlock, ...]

    @staticmethod
    def user(text: str, *, cache: CacheHint | None = None) -> Message:
        return Message(Role.USER, (ContentBlock.of_text(text, cache=cache),))


@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: str  # canonical dotted name, e.g. "fs.apply_patch"; adapters map it (06 §3.1)
    description: str
    input_schema: dict[str, Any]  # JSON Schema with additionalProperties: false and required
    strict: bool = True


@dataclass(frozen=True, slots=True)
class OutputSchema:
    name: str
    json_schema: dict[str, Any]


@dataclass(frozen=True, slots=True)
class LLMRequest:
    model_config_id: str  # registry row; the adapter resolves the provider model id
    system: tuple[ContentBlock, ...]  # L1-L3 stable prefix (07 §3)
    messages: tuple[Message, ...]  # L4-L6 + conversation
    tools: tuple[ToolSpec, ...] = ()  # adapters send them sorted by name (cache stability)
    tool_choice: Literal["auto", "none", "required"] = "auto"
    output_schema: OutputSchema | None = None
    effort: Effort | None = None
    max_tokens: int = 16_000
    stream: bool = True
    request_cache_ttl: CacheTtl | None = None  # top-level automatic caching, where supported
    # org_id, project_id, run_id, task_id, agent_execution_id, task_key, attempt_no.
    # Never sent to a provider as content.
    metadata: dict[str, str] = field(default_factory=dict)


class StopReason(StrEnum):
    END_TURN = "end_turn"
    TOOL_USE = "tool_use"
    MAX_TOKENS = "max_tokens"
    STOP_SEQUENCE = "stop_sequence"
    PAUSE_TURN = "pause_turn"
    REFUSAL = "refusal"
    CONTENT_FILTER = "content_filter"
    OTHER = "other"


@dataclass(frozen=True, slots=True)
class Usage:
    input_tokens: int  # ALWAYS the uncached, full-price input portion
    output_tokens: int  # includes reasoning tokens when billed as output
    cache_read_input_tokens: int = 0
    cache_write_input_tokens: int = 0  # sum of all TTLs
    cache_write_5m_tokens: int = 0
    cache_write_1h_tokens: int = 0
    reasoning_tokens: int | None = None  # informational
    source: Literal["reported", "estimated"] = "reported"

    @property
    def prompt_tokens(self) -> int:
        """Every input token of the call, cached or not (06 §8.2, tier selection)."""
        return self.input_tokens + self.cache_read_input_tokens + self.cache_write_input_tokens


@dataclass(frozen=True, slots=True)
class LLMResponse:
    content: tuple[ContentBlock, ...]  # append verbatim to history, incl. thinking/opaque blocks
    stop_reason: StopReason
    stop_details: dict[str, Any] | None  # e.g. refusal category
    usage: Usage
    provider_model_id: str  # the model that served (may differ after a server-side fallback)
    provider_request_id: str | None
    latency_ms: int
    served_by_fallback: bool = False
    # Per-model usage when more than one model served the call (a server-side fallback bills the
    # declining model and the fallback model at their own rates). Empty when one model served.
    usage_by_model: tuple[tuple[str, Usage], ...] = ()

    @property
    def text(self) -> str:
        return "".join(b.text or "" for b in self.content if b.type == "text")

    @property
    def tool_calls(self) -> tuple[ContentBlock, ...]:
        return tuple(b for b in self.content if b.type == "tool_use")


# --- errors (06 §3.3) --------------------------------------------------------------------------


class LLMError(Exception):
    """Base error. ``code`` is a stable machine-readable value for ledgers and events."""

    retryable: bool = False
    code: str = "llm_error"

    def __init__(
        self,
        message: str,
        *,
        provider: str | None = None,
        model: str | None = None,
        request_id: str | None = None,
        http_status: int | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.provider = provider
        self.model = model
        self.request_id = request_id
        self.http_status = http_status


class RateLimited(LLMError):
    retryable = True
    code = "rate_limited"

    def __init__(self, message: str, *, retry_after_s: float | None = None, **kw: Any) -> None:
        super().__init__(message, **kw)
        self.retry_after_s = retry_after_s


class Overloaded(LLMError):
    retryable = True
    code = "overloaded"


class ProviderUnavailable(LLMError):
    retryable = True
    code = "provider_unavailable"


class ContextTooLarge(LLMError):
    code = "context_too_large"


class InvalidRequest(LLMError):
    code = "invalid_request"


class AuthError(LLMError):
    code = "auth_error"


class QuotaExhausted(LLMError):
    """The provider account has no usage left: its spend limit was reached or its credit balance
    ran out. Retrying cannot help until the account's owner raises the limit or adds credits, so
    the run pauses (:mod:`aifp.orchestrator.guards`) instead of retrying."""

    code = "provider_quota"


class NotFound(LLMError):
    code = "model_not_found"


class Refused(LLMError):
    code = "refused"

    def __init__(self, message: str, *, category: str | None = None, **kw: Any) -> None:
        super().__init__(message, **kw)
        self.category = category


class CallLimitReached(LLMError):
    """The run has made as many model calls as it may (07 §7.7 ``max_llm_calls_per_run``)."""

    code = "call_limit"

    def __init__(self, message: str, *, limit: int, calls: int, **kw: Any) -> None:
        super().__init__(message, **kw)
        self.limit = limit
        self.calls = calls


class RoleTokenLimitReached(LLMError):
    """The call would take one agent role past its tokens for the run (07 §7.2
    ``max_tokens_per_agent_role``). ``needed`` is what the role's tasks would have spent and
    reserved with this call."""

    code = "role_token_limit"

    def __init__(self, message: str, *, role: str, limit: int, needed: int, **kw: Any) -> None:
        super().__init__(message, **kw)
        self.role = role
        self.limit = limit
        self.needed = needed


class BudgetDenied(LLMError):
    """A reservation or route would exceed a budget (07 §7.5-7.6).

    ``policy`` is the policy of the innermost exhausted scope: ``stop`` ends the attempt;
    ``pause_for_approval`` means the caller should ask for an approval (P3 creates it);
    ``scope`` is ``organization`` / ``project`` / ``run`` / ``task`` / ``retry``.
    """

    code = "budget_denied"

    def __init__(
        self,
        message: str,
        *,
        policy: str = "stop",
        scope: str | None = None,
        budget_id: Any = None,
        **kw: Any,
    ) -> None:
        super().__init__(message, **kw)
        self.policy = policy
        self.scope = scope
        self.budget_id = budget_id


class NoRouteAvailable(LLMError):
    """No model passes the routing filters for a task (06 §6.7). The task waits (08)."""

    code = "no_route_available"

    def __init__(self, message: str, *, rejections: dict[str, tuple[str, ...]], **kw: Any) -> None:
        super().__init__(message, **kw)
        self.rejections = rejections


class AllRoutesFailed(LLMError):
    """Every target of the fallback chain failed or was skipped (06 §7.3, 11 TS-P)."""

    code = "all_routes_failed"

    def __init__(
        self, message: str, *, errors: tuple[str, ...], unbuildable: bool = False, **kw: Any
    ) -> None:
        super().__init__(message, **kw)
        self.errors = errors
        # True when no model in the chain could even be built (missing key or adapter): a retry
        # cannot help until an admin configures a provider.
        self.unbuildable = unbuildable
