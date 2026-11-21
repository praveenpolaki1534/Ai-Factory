"""Anthropic adapter over the official ``anthropic`` SDK, async (06 §4.1).

Request mapping:
- **Thinking** is adaptive (``{"type": "adaptive"}``); ``budget_tokens`` is never sent.
- **Effort** goes in ``output_config.effort``. When the request has none, the model's known
  default is sent explicitly, so behaviour never depends on provider defaults.
- **Structured output** uses ``output_config.format`` (``json_schema``).
- **Tools** are sorted by name, mapped to provider-safe names (``fs.apply_patch`` →
  ``fs__apply_patch``), and sent with ``strict: true``.
- **Forced tool choice** (``"required"``): models that reject ``any``/``tool`` (Opus 5.5,
  Sonnet 5.5, Fable 5.1) get ``auto`` plus a final instruction (06 §3.4).
- **Prompt caching:** ``cache_control`` goes on blocks with a :class:`~aifp.llm.types.CacheHint`
  (TTL ``5m``/``1h``, at most 4 breakpoints) and optionally at the top level.
- **Refusal fallbacks:** where the capability allows, the request uses the beta endpoint with
  ``fallbacks: "default"`` (``server-side-fallback-2026-07-01``), so a declined turn may be
  completed server-side. ``served_by_fallback`` and ``usage_by_model`` then report what happened
  (06 §7.4).
- **Streaming** is used for ``stream=True`` or ``max_tokens > 16000`` (``get_final_message``).
- ``metadata`` is never sent.

Responses keep every block: thinking blocks and unknown provider blocks are stored verbatim
(``to_dict``) and sent back unchanged. Usage maps uncached input, cache reads, and cache writes
split by TTL (``usage.cache_creation``). SDK retries are off (``max_retries=0``): ``retry.py`` owns
retries (06 §3.3). SDK exceptions map to the :mod:`aifp.llm.types` errors most-specific first.
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Any, NoReturn

import anthropic

from aifp.core.logging import redact_text
from aifp.core.netguard import CheckedUrl
from aifp.core.pinned_http import pinned_transport_v2
from aifp.llm.provider import (
    CONSERVATIVE,
    BlockStop,
    Done,
    ModelResolver,
    ProviderCapabilities,
    StreamEvent,
    TextDelta,
    ToolInputDelta,
    UsageUpdate,
)
from aifp.llm.types import (
    AuthError,
    CacheHint,
    ContentBlock,
    ContextTooLarge,
    InvalidRequest,
    LLMError,
    LLMRequest,
    LLMResponse,
    NotFound,
    Overloaded,
    ProviderUnavailable,
    QuotaExhausted,
    RateLimited,
    Role,
    StopReason,
    Usage,
)

if TYPE_CHECKING:
    import httpx2

    HttpClientFactory = Callable[[], httpx2.AsyncClient]

ANTHROPIC = "anthropic"
# The SDK's own connection limits (``anthropic._constants.DEFAULT_CONNECTION_LIMITS``).
SDK_MAX_CONNECTIONS = 1000
SDK_MAX_KEEPALIVE = 100
FALLBACK_BETA = "server-side-fallback-2026-07-01"
# Thinking blocks are bound to the conversation that produced them: a continuation or retry
# whose system prompt or earlier turns differ (a retry note, a newer playbook) replays blocks the
# API refuses with a 400. With this beta the API drops those blocks and the call proceeds.
THINKING_BINDING_BETA = "thinking-binding-controls-2026-08-01"
STREAM_ABOVE_MAX_TOKENS = 16_000
DEFAULT_TIMEOUT_S = 600.0
REQUIRED_TOOL_INSTRUCTION = "Respond by calling one of the provided tools."
_MAX_DETAIL = 300
# How the API words an account with no usage left ("You have reached your specified API usage
# limits ...", "Your credit balance is too low to access the Anthropic API ...").
_QUOTA_MARKERS = ("usage limit", "credit balance")
_EFFORTS = ("low", "medium", "high", "xhigh", "max")
_SERVED_TYPES = {"message", "fallback_message"}


def _claude(
    *,
    forced_tool_choice: bool,
    default_effort: str,
    thinking_can_disable: bool,
    refusal_fallbacks: bool,
) -> ProviderCapabilities:
    return ProviderCapabilities(
        tools=True,
        strict_tools=True,
        forced_tool_choice=forced_tool_choice,
        structured_output=True,
        vision=True,
        documents_pdf=True,
        thinking="adaptive",
        thinking_can_disable=thinking_can_disable,
        effort_levels=_EFFORTS,
        default_effort=default_effort,
        assistant_prefill=False,
        prompt_caching="both",
        max_cache_breakpoints=4,
        min_cacheable_tokens=512,
        mid_conversation_system=True,
        token_counting="endpoint",  # noqa: S106 - a capability value, not a secret
        batch_api=True,
        refusal_fallbacks=refusal_fallbacks,
        max_input_tokens=1_000_000,
        max_output_tokens=128_000,
    )


# Seed capabilities for the 06 §5.2 models. The registry refreshes them from the Models API and
# its onboarding suite (06 §8.3); these values only need to be right enough to start.
CLAUDE_CAPABILITIES: dict[str, ProviderCapabilities] = {
    "claude-haiku-5-5": _claude(
        forced_tool_choice=True,
        default_effort="medium",
        thinking_can_disable=True,
        refusal_fallbacks=False,  # Haiku 5.5 has no server-side fallback
    ),
    "claude-sonnet-5-5": _claude(
        forced_tool_choice=False,
        default_effort="high",
        thinking_can_disable=False,  # "disabled" is a 400; only between_tools turns it off
        refusal_fallbacks=True,
    ),
    "claude-opus-5-5": _claude(
        forced_tool_choice=False,
        default_effort="medium",
        thinking_can_disable=False,
        refusal_fallbacks=True,
    ),
    "claude-fable-5-1": _claude(
        forced_tool_choice=False,
        default_effort="high",
        thinking_can_disable=False,
        refusal_fallbacks=True,
    ),
}


def provider_tool_name(name: str) -> str:
    """Canonical dotted tool names are not valid Anthropic tool names: ``.`` → ``__``."""
    return name.replace(".", "__")


def _cache_control(hint: CacheHint) -> dict[str, str]:
    control = {"type": "ephemeral"}
    if hint.ttl == "1h":
        control["ttl"] = "1h"
    return control


def _detail(exc: Exception) -> str:
    message = getattr(exc, "message", None) or type(exc).__name__
    return redact_text(str(message))[:_MAX_DETAIL]


def _retry_after(exc: anthropic.APIStatusError) -> float | None:
    value = exc.response.headers.get("retry-after")
    try:
        return max(0.0, float(value)) if value is not None else None
    except ValueError:
        return None


def map_error(exc: anthropic.AnthropicError, *, model: str) -> LLMError:
    """SDK exception → normalized error, most specific first (06 §4.1 "Errors")."""
    context: dict[str, Any] = {"provider": ANTHROPIC, "model": model}
    if isinstance(exc, anthropic.APIStatusError):
        context["http_status"] = exc.status_code
        context["request_id"] = getattr(exc, "request_id", None)
    detail = _detail(exc)
    if isinstance(exc, anthropic.RateLimitError):
        return RateLimited(detail, retry_after_s=_retry_after(exc), **context)
    if isinstance(exc, anthropic.OverloadedError):
        return Overloaded(detail, **context)
    if isinstance(exc, anthropic.AuthenticationError | anthropic.PermissionDeniedError):
        return AuthError(detail, **context)
    if isinstance(exc, anthropic.NotFoundError):
        return NotFound(detail, **context)
    if isinstance(exc, anthropic.RequestTooLargeError):
        return ContextTooLarge(detail, **context)
    if isinstance(exc, anthropic.BadRequestError):
        # The one place a message is inspected: the API reports an over-long prompt as a plain
        # invalid_request_error, and 06 §4.1 routes it to ContextTooLarge (07 §5.6 shrinks once).
        if "prompt is too long" in detail.lower():
            return ContextTooLarge(detail, **context)
        # The account's spend limit or credit balance is reported the same way; it is not a bad
        # request, and no retry helps until the account's owner acts.
        if any(marker in detail.lower() for marker in _QUOTA_MARKERS):
            return QuotaExhausted(detail, **context)
        return InvalidRequest(detail, **context)
    if isinstance(exc, anthropic.UnprocessableEntityError):
        return InvalidRequest(detail, **context)
    if isinstance(exc, anthropic.APITimeoutError):
        return ProviderUnavailable("The provider did not answer in time", **context)
    if isinstance(exc, anthropic.APIConnectionError):
        return ProviderUnavailable("Could not connect to the provider", **context)
    if isinstance(exc, anthropic.APIStatusError):
        if exc.status_code >= 500 or exc.status_code in {408, 409}:
            return ProviderUnavailable(detail, **context)
        return InvalidRequest(detail, **context)
    return ProviderUnavailable(f"Unexpected provider response ({type(exc).__name__})", **context)


def _usage(raw: Any) -> Usage:
    """Map an SDK usage object (message or iteration) to :class:`Usage` (06 §4.1)."""
    written = int(getattr(raw, "cache_creation_input_tokens", None) or 0)
    split = getattr(raw, "cache_creation", None)
    if split is not None:
        write_5m = int(split.ephemeral_5m_input_tokens or 0)
        write_1h = int(split.ephemeral_1h_input_tokens or 0)
        written = written or write_5m + write_1h
    else:
        write_5m, write_1h = written, 0  # no breakdown reported: the default TTL is 5 minutes
    details = getattr(raw, "output_tokens_details", None)
    reasoning = getattr(details, "thinking_tokens", None) if details is not None else None
    return Usage(
        input_tokens=int(raw.input_tokens or 0),
        output_tokens=int(raw.output_tokens or 0),
        cache_read_input_tokens=int(getattr(raw, "cache_read_input_tokens", None) or 0),
        cache_write_input_tokens=written,
        cache_write_5m_tokens=write_5m,
        cache_write_1h_tokens=write_1h,
        reasoning_tokens=int(reasoning) if reasoning is not None else None,
    )


def _stop_reason(value: str | None) -> StopReason:
    try:
        return StopReason(value or "other")
    except ValueError:
        return StopReason.OTHER


def pinned_client_factory(checked: CheckedUrl) -> HttpClientFactory:
    """The SDK's HTTP client, connecting only to a checked custom base URL's addresses.

    The SDK's own defaults (timeouts, redirects) are kept; its connection limits move to the
    pinned transport (09 SC-29, :mod:`aifp.core.pinned_http`).
    """

    def factory() -> httpx2.AsyncClient:
        return anthropic.DefaultAsyncHttpxClient(
            transport=pinned_transport_v2(
                checked, max_connections=SDK_MAX_CONNECTIONS, max_keepalive=SDK_MAX_KEEPALIVE
            )
        )

    return factory


class AnthropicProvider:
    """One configured Anthropic endpoint (API key + optional base URL)."""

    def __init__(
        self,
        *,
        api_key: str,
        models: ModelResolver,
        base_url: str | None = None,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        capabilities: Mapping[str, ProviderCapabilities] | None = None,
        http_client_factory: HttpClientFactory | None = None,
    ) -> None:
        self._models = models
        self._capabilities = dict(CLAUDE_CAPABILITIES)
        self._capabilities.update(capabilities or {})
        self._client = anthropic.AsyncAnthropic(
            api_key=api_key,
            base_url=base_url,
            max_retries=0,  # retry.py is the single source of retries (06 §3.3)
            timeout=timeout_s,
            http_client=http_client_factory() if http_client_factory else None,
        )

    @property
    def provider_key(self) -> str:
        return ANTHROPIC

    async def aclose(self) -> None:
        await self._client.close()

    def capabilities(self, provider_model_id: str) -> ProviderCapabilities:
        return self._capabilities.get(provider_model_id, CONSERVATIVE)

    # --- calls -----------------------------------------------------------------------------------

    async def call(self, req: LLMRequest) -> LLMResponse:
        model = self._models.provider_model_id(req.model_config_id)
        params, beta, names = self._params(req, model)
        endpoint: Any = self._client.beta.messages if beta else self._client.messages
        started = time.perf_counter()
        try:
            if req.stream or req.max_tokens > STREAM_ABOVE_MAX_TOKENS:
                async with endpoint.stream(**params) as stream:
                    message = await stream.get_final_message()
            else:
                message = await endpoint.create(**params)
        except anthropic.AnthropicError as exc:
            raise map_error(exc, model=model) from exc
        return self._response(message, names, started, model)

    async def stream(self, req: LLMRequest) -> AsyncIterator[StreamEvent]:
        model = self._models.provider_model_id(req.model_config_id)
        params, beta, names = self._params(req, model)
        endpoint: Any = self._client.beta.messages if beta else self._client.messages
        started = time.perf_counter()
        try:
            async with endpoint.stream(**params) as stream:
                async for event in stream:
                    if event.type == "content_block_delta":
                        if event.delta.type == "text_delta":
                            yield TextDelta(event.index, event.delta.text)
                        elif event.delta.type == "input_json_delta":
                            yield ToolInputDelta(event.index, event.delta.partial_json)
                    elif event.type == "content_block_stop":
                        yield BlockStop(event.index)
                message = await stream.get_final_message()
        except anthropic.AnthropicError as exc:
            raise map_error(exc, model=model) from exc
        response = self._response(message, names, started, model)
        yield UsageUpdate(response.usage)
        yield Done(response)

    async def count_tokens(self, req: LLMRequest) -> int | None:
        model = self._models.provider_model_id(req.model_config_id)
        if self.capabilities(model).token_counting != "endpoint":  # noqa: S105 - not a secret
            return None
        params, _, _ = self._params(req, model)
        counted: dict[str, Any] = {
            key: params[key]
            for key in (
                "model",
                "system",
                "messages",
                "tools",
                "tool_choice",
                "thinking",
                "output_config",
            )
            if key in params
        }
        try:
            result = await self._client.messages.count_tokens(**counted)
        except anthropic.AnthropicError as exc:
            raise map_error(exc, model=model) from exc
        return int(result.input_tokens)

    async def list_models(self) -> list[dict[str, Any]]:
        try:
            return [model.to_dict() async for model in self._client.models.list()]
        except anthropic.AnthropicError as exc:
            raise map_error(exc, model="*") from exc

    async def health_probe(self, provider_model_id: str) -> bool:
        try:
            await self._client.models.retrieve(provider_model_id)
        except anthropic.AnthropicError:
            return False
        return True

    # --- request mapping -------------------------------------------------------------------------

    def _params(self, req: LLMRequest, model: str) -> tuple[dict[str, Any], bool, dict[str, str]]:
        """Request arguments, whether the beta endpoint is used, and safe→canonical tool names."""
        caps = self.capabilities(model)
        invalid = _Validator(model)
        if req.max_tokens > caps.max_output_tokens:
            invalid.fail(f"max_tokens {req.max_tokens} exceeds {caps.max_output_tokens}")

        to_safe, to_canonical = _tool_names(req, invalid)
        ttls = [b.cache.ttl for b in req.system if b.cache is not None]
        system: list[dict[str, Any]] = []
        for block in req.system:
            system.append(_block(block, to_safe, invalid))
        messages: list[dict[str, Any]] = []
        for message in req.messages:
            if message.role is Role.SYSTEM and not caps.mid_conversation_system:
                invalid.fail("mid-conversation system messages are not supported")
            content = [_block(b, to_safe, invalid) for b in message.content]
            ttls += [b.cache.ttl for b in message.content if b.cache is not None]
            messages.append({"role": message.role.value, "content": content})

        params: dict[str, Any] = {
            "model": model,
            "max_tokens": req.max_tokens,
            "messages": messages,
        }
        if system:
            params["system"] = system
        if req.request_cache_ttl is not None:
            params["cache_control"] = _cache_control(CacheHint(req.request_cache_ttl))
            ttls.append(req.request_cache_ttl)
        if len(ttls) > caps.max_cache_breakpoints:
            invalid.fail(f"{len(ttls)} cache breakpoints, at most {caps.max_cache_breakpoints}")
        first_short = ttls.index("5m") if "5m" in ttls else len(ttls)
        if "1h" in ttls[first_short:]:  # longer TTLs first in the prefix (07 §3.4)
            invalid.fail("a 1h cache breakpoint cannot follow a 5m one")

        if req.tools:
            if not caps.tools:
                invalid.fail("tools are not supported")
            strict = _strict_tools(req.tools) if caps.strict_tools else frozenset()
            params["tools"] = [
                {
                    "name": to_safe[tool.name],
                    "description": tool.description,
                    # Strict schemas reject limits such as minimum/maximum/maxLength (400).
                    # The SDK moves them into the description; the ToolGateway still
                    # validates the input against the full schema.
                    **(
                        {
                            "input_schema": anthropic.transform_schema(tool.input_schema),
                            "strict": True,
                        }
                        if tool.name in strict
                        else {"input_schema": tool.input_schema}
                    ),
                }
                for tool in sorted(req.tools, key=lambda t: t.name)
            ]
            params["tool_choice"] = self._tool_choice(req, caps, messages, invalid)
        elif req.tool_choice == "required":
            invalid.fail("tool_choice 'required' without tools")

        output_config: dict[str, Any] = {}
        effort = req.effort or caps.default_effort
        if effort is not None:
            if effort not in caps.effort_levels:
                invalid.fail(f"effort {effort!r} is not supported")
            output_config["effort"] = effort
        if req.output_schema is not None:
            if not caps.structured_output:
                invalid.fail("structured output is not supported")
            output_config["format"] = {
                "type": "json_schema",
                "schema": req.output_schema.json_schema,
            }
        if output_config:
            params["output_config"] = output_config
        betas: list[str] = []
        if caps.thinking == "adaptive":
            params["thinking"] = {
                "type": "adaptive",
                "block_binding": {"prefix_mismatch_behavior": "drop_block"},
            }
            betas.append(THINKING_BINDING_BETA)
        if caps.refusal_fallbacks:
            betas.append(FALLBACK_BETA)
            params["fallbacks"] = "default"
        if betas:
            params["betas"] = betas
        return params, bool(betas), to_canonical

    @staticmethod
    def _tool_choice(
        req: LLMRequest,
        caps: ProviderCapabilities,
        messages: list[dict[str, Any]],
        invalid: _Validator,
    ) -> dict[str, str]:
        if req.tool_choice == "required":
            if caps.forced_tool_choice:
                return {"type": "any"}
            # Emulated (06 §3.4): auto plus a final instruction in the last user turn.
            if not messages or messages[-1]["role"] != Role.USER.value:
                invalid.fail("tool_choice 'required' needs a final user message")
            messages[-1]["content"].append({"type": "text", "text": REQUIRED_TOOL_INSTRUCTION})
            return {"type": "auto"}
        return {"type": req.tool_choice}

    # --- response mapping ------------------------------------------------------------------------

    def _response(
        self, message: Any, names: Mapping[str, str], started: float, model: str
    ) -> LLMResponse:
        blocks: list[ContentBlock] = []
        for block in message.content:
            if block.type == "text":
                blocks.append(ContentBlock.of_text(block.text))
            elif block.type == "tool_use":
                blocks.append(
                    ContentBlock.of_tool_use(
                        block.id, names.get(block.name, block.name), block.input
                    )
                )
            elif block.type == "thinking":
                blocks.append(ContentBlock("thinking", data=block.to_dict()))
            else:
                blocks.append(ContentBlock("opaque", data=block.to_dict()))
        iterations = getattr(message.usage, "iterations", None) or []
        served = [it for it in iterations if getattr(it, "type", None) in _SERVED_TYPES]
        by_model: tuple[tuple[str, Usage], ...] = ()
        if len({getattr(it, "model", None) for it in served}) > 1:
            by_model = tuple((str(it.model), _usage(it)) for it in served)
        stop_details = message.stop_details.to_dict() if message.stop_details else None
        return LLMResponse(
            content=tuple(blocks),
            stop_reason=_stop_reason(message.stop_reason),
            stop_details=stop_details,
            usage=_usage(message.usage),
            provider_model_id=str(message.model or model),
            provider_request_id=getattr(message, "_request_id", None),
            latency_ms=round((time.perf_counter() - started) * 1000),
            served_by_fallback=any(it.type == "fallback_message" for it in served),
            usage_by_model=by_model,
        )


class _Validator:
    """Adapter-side request checks: a request the model cannot serve is a platform bug."""

    def __init__(self, model: str) -> None:
        self._model = model

    def fail(self, reason: str) -> NoReturn:
        raise InvalidRequest(f"{self._model}: {reason}", provider=ANTHROPIC, model=self._model)


# Per-request caps of strict tool use: the API answers 400 above them ("too many optional
# parameters", limit 24, was seen on a role with 38). Tools that do not fit are sent without
# ``strict``; the ToolGateway validates every call against the full schema either way.
_MAX_STRICT_TOOLS = 20
_MAX_STRICT_OPTIONAL = 24
_MAX_STRICT_UNIONS = 16


def _schema_cost(node: Any) -> tuple[int, int]:
    """(optional properties, union-typed properties) in a JSON schema, nested objects included."""
    optional = unions = 0
    if isinstance(node, dict):
        properties = node.get("properties")
        if isinstance(properties, dict):
            required = set(node.get("required") or ())
            for name, prop in properties.items():
                optional += name not in required
                unions += isinstance(prop, dict) and (
                    "anyOf" in prop or isinstance(prop.get("type"), list)
                )
        children: Any = node.values()
    elif isinstance(node, list):
        children = node
    else:
        return 0, 0
    for child in children:
        more_optional, more_unions = _schema_cost(child)
        optional += more_optional
        unions += more_unions
    return optional, unions


def _strict_tools(tools: Sequence[Any]) -> frozenset[str]:
    """Names of the tools sent with ``strict``: cheapest schemas first (then by name, so the
    choice is stable for prompt caching), while the request stays under the API's caps."""
    chosen: set[str] = set()
    optional = unions = 0
    costed = sorted(
        ((*_schema_cost(t.input_schema), t.name) for t in tools if t.strict),
        key=lambda c: (c[0], c[2]),
    )
    for tool_optional, tool_unions, name in costed:
        if (
            len(chosen) < _MAX_STRICT_TOOLS
            and optional + tool_optional <= _MAX_STRICT_OPTIONAL
            and unions + tool_unions <= _MAX_STRICT_UNIONS
        ):
            chosen.add(name)
            optional += tool_optional
            unions += tool_unions
    return frozenset(chosen)


def _tool_names(req: LLMRequest, invalid: _Validator) -> tuple[dict[str, str], dict[str, str]]:
    to_safe = {tool.name: provider_tool_name(tool.name) for tool in req.tools}
    # Tool calls in the history may name tools no longer offered; map them the same way.
    for message in req.messages:
        for block in message.content:
            if block.type == "tool_use" and block.data is not None:
                name = str(block.data.get("name", ""))
                to_safe.setdefault(name, provider_tool_name(name))
    to_canonical = {safe: canonical for canonical, safe in to_safe.items()}
    if len(to_canonical) != len(to_safe):
        invalid.fail("two tool names map to the same provider name")
    return to_safe, to_canonical


def _block(block: ContentBlock, to_safe: Mapping[str, str], invalid: _Validator) -> dict[str, Any]:
    data = dict(block.data or {})
    param: dict[str, Any]
    if block.type == "text":
        param = {"type": "text", "text": block.text or ""}
    elif block.type in {"image", "document"}:
        param = {"type": block.type, **data}
    elif block.type == "tool_use":
        param = {
            "type": "tool_use",
            "id": data.get("id"),
            "name": to_safe.get(str(data.get("name")), str(data.get("name"))),
            "input": data.get("input"),
        }
    elif block.type == "tool_result":
        param = {
            "type": "tool_result",
            "tool_use_id": data.get("tool_use_id"),
            "content": block.text if block.text is not None else data.get("content", ""),
        }
        if block.is_error:
            param["is_error"] = True
    else:  # thinking / opaque: the provider's own block, verbatim
        if block.cache is not None:
            invalid.fail(f"a {block.type} block cannot carry a cache breakpoint")
        return data
    if block.cache is not None:
        param["cache_control"] = _cache_control(block.cache)
    return param
