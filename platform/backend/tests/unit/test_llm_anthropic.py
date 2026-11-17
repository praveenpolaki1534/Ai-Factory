"""Anthropic adapter (06 §4.1): the real SDK against a mock transport (no network, no spend)."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx2
import pytest

from aifp.llm.adapters.anthropic import (
    FALLBACK_BETA,
    REQUIRED_TOOL_INSTRUCTION,
    THINKING_BINDING_BETA,
    AnthropicProvider,
)
from aifp.llm.provider import BlockStop, Done, StaticModels, TextDelta, ToolInputDelta
from aifp.llm.types import (
    AuthError,
    CacheHint,
    ContentBlock,
    ContextTooLarge,
    InvalidRequest,
    LLMError,
    LLMRequest,
    Message,
    NotFound,
    OutputSchema,
    Overloaded,
    ProviderUnavailable,
    QuotaExhausted,
    RateLimited,
    Role,
    StopReason,
    ToolSpec,
)

KEY = "sk-ant-api03-EXAMPLE-adapter-key-0123456789abcdef"
MODELS = StaticModels(
    {
        "opus": "claude-opus-5-5",
        "sonnet": "claude-sonnet-5-5",
        "haiku": "claude-haiku-5-5",
        "mystery": "claude-unknown-9",
    }
)
SCHEMA = {
    "type": "object",
    "properties": {"path": {"type": "string"}},
    "required": ["path"],
    "additionalProperties": False,
}
Handler = Callable[[httpx2.Request], httpx2.Response]


def message(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "id": "msg_01",
        "type": "message",
        "role": "assistant",
        "model": "claude-opus-5-5",
        "content": [{"type": "text", "text": "Done."}],
        "stop_reason": "end_turn",
        "stop_sequence": None,
        "stop_details": None,
        "usage": {"input_tokens": 12, "output_tokens": 3},
    }
    body.update(overrides)
    return body


def provider(
    handler: Handler, seen: list[httpx2.Request] | None = None, **kwargs: Any
) -> AnthropicProvider:
    def record(request: httpx2.Request) -> httpx2.Response:
        if seen is not None:
            seen.append(request)
        return handler(request)

    return AnthropicProvider(
        api_key=KEY,
        models=MODELS,
        http_client_factory=lambda: httpx2.AsyncClient(transport=httpx2.MockTransport(record)),
        **kwargs,
    )


def reply(body: dict[str, Any], status: int = 200, **headers: str) -> Handler:
    return lambda _r: httpx2.Response(status, json=body, headers={"request-id": "req_1", **headers})


def request(**overrides: Any) -> LLMRequest:
    values: dict[str, Any] = {
        "model_config_id": "opus",
        "system": (ContentBlock.of_text("You are a backend developer.", cache=CacheHint("1h")),),
        "messages": (Message.user("Fix the bug."),),
        "stream": False,
        "max_tokens": 4_000,
        "metadata": {"org_id": "o-1", "task_key": "backend:orders"},
    }
    values.update(overrides)
    return LLMRequest(**values)


def body_of(seen: list[httpx2.Request]) -> dict[str, Any]:
    payload: dict[str, Any] = json.loads(seen[-1].content)
    return payload


async def test_request_mapping_for_opus() -> None:
    seen: list[httpx2.Request] = []
    llm = provider(reply(message()), seen)
    tools = (
        ToolSpec("fs.write", "Write a file", SCHEMA),
        ToolSpec("fs.apply_patch", "Apply a patch", SCHEMA),
    )
    await llm.call(request(tools=tools, tool_choice="required"))
    body = body_of(seen)
    sent = seen[-1]

    assert sent.url.path == "/v1/messages"
    # Thinking blocks of another conversation are dropped, not refused; refusal fallbacks on.
    assert sent.headers["anthropic-beta"] == f"{THINKING_BINDING_BETA},{FALLBACK_BETA}"
    assert sent.headers["authorization"] == f"Bearer {KEY}"  # SDK 2.x auth header
    assert body["fallbacks"] == "default"
    assert body["model"] == "claude-opus-5-5"
    assert body["thinking"] == {
        "type": "adaptive",
        "block_binding": {"prefix_mismatch_behavior": "drop_block"},
    }
    assert body["output_config"] == {"effort": "medium"}  # the model default, sent explicitly
    assert body["system"] == [
        {
            "type": "text",
            "text": "You are a backend developer.",
            "cache_control": {"type": "ephemeral", "ttl": "1h"},
        }
    ]
    assert [t["name"] for t in body["tools"]] == ["fs__apply_patch", "fs__write"]  # sorted
    assert all(t["strict"] is True for t in body["tools"])
    # Opus 5.5 rejects forced tool choice: auto plus a final instruction (06 §3.4).
    assert body["tool_choice"] == {"type": "auto"}
    assert body["messages"][-1]["content"][-1] == {
        "type": "text",
        "text": REQUIRED_TOOL_INSTRUCTION,
    }
    assert "metadata" not in body
    assert "betas" not in body
    assert "temperature" not in body
    await llm.aclose()


async def test_request_mapping_for_haiku_forced_choice_and_no_fallbacks() -> None:
    seen: list[httpx2.Request] = []
    llm = provider(reply(message(model="claude-haiku-5-5")), seen)
    await llm.call(
        request(
            model_config_id="haiku",
            tools=(ToolSpec("task.report", "Report", SCHEMA),),
            tool_choice="required",
            effort="low",
            output_schema=None,
        )
    )
    body = body_of(seen)
    assert seen[-1].headers["anthropic-beta"] == THINKING_BINDING_BETA  # no fallback beta
    assert "fallbacks" not in body
    assert body["tool_choice"] == {"type": "any"}
    assert body["output_config"] == {"effort": "low"}
    assert body["messages"][-1]["content"] == [{"type": "text", "text": "Fix the bug."}]


async def test_structured_output_cache_ttls_and_history_names() -> None:
    seen: list[httpx2.Request] = []
    llm = provider(reply(message()), seen)
    history = (
        Message.user("Read it."),
        Message(
            Role.ASSISTANT,
            (
                ContentBlock(
                    "thinking", data={"type": "thinking", "thinking": "", "signature": "s"}
                ),
                ContentBlock.of_tool_use("toolu_1", "fs.read", {"path": "a.py"}),
            ),
        ),
        Message(
            Role.USER, (ContentBlock.of_tool_result("toolu_1", "print(1)", cache=CacheHint()),)
        ),
    )
    await llm.call(
        request(
            messages=history,
            output_schema=OutputSchema("triage", SCHEMA),
            effort="high",
            request_cache_ttl="5m",
        )
    )
    body = body_of(seen)
    assert body["output_config"] == {
        "effort": "high",
        "format": {"type": "json_schema", "schema": SCHEMA},
    }
    assert body["cache_control"] == {"type": "ephemeral"}
    assistant = body["messages"][1]["content"]
    assert assistant[0] == {"type": "thinking", "thinking": "", "signature": "s"}  # verbatim
    assert assistant[1]["name"] == "fs__read"
    assert body["messages"][2]["content"][0] == {
        "type": "tool_result",
        "tool_use_id": "toolu_1",
        "content": "print(1)",
        "cache_control": {"type": "ephemeral"},
    }


async def test_response_mapping_usage_thinking_and_tool_names() -> None:
    body = message(
        model="claude-sonnet-5-5",
        content=[
            {"type": "thinking", "thinking": "", "signature": "sig-abc"},
            {"type": "text", "text": "Patching."},
            {
                "type": "tool_use",
                "id": "toolu_01",
                "name": "fs__apply_patch",
                "input": {"path": "a.py"},
            },
        ],
        stop_reason="tool_use",
        usage={
            "input_tokens": 3120,
            "output_tokens": 412,
            "cache_read_input_tokens": 18240,
            "cache_creation_input_tokens": 2048,
            "cache_creation": {
                "ephemeral_5m_input_tokens": 1536,
                "ephemeral_1h_input_tokens": 512,
            },
            "output_tokens_details": {"thinking_tokens": 100},
        },
    )
    llm = provider(reply(body))
    response = await llm.call(
        request(model_config_id="sonnet", tools=(ToolSpec("fs.apply_patch", "Patch", SCHEMA),))
    )

    assert response.stop_reason is StopReason.TOOL_USE
    assert response.provider_model_id == "claude-sonnet-5-5"
    assert response.provider_request_id == "req_1"
    assert response.text == "Patching."
    assert response.content[0].type == "thinking"
    assert response.content[0].data == {"type": "thinking", "thinking": "", "signature": "sig-abc"}
    [call] = response.tool_calls
    assert call.data == {"id": "toolu_01", "name": "fs.apply_patch", "input": {"path": "a.py"}}
    usage = response.usage
    assert (usage.input_tokens, usage.output_tokens) == (3120, 412)
    assert usage.cache_read_input_tokens == 18240
    assert (usage.cache_write_input_tokens, usage.cache_write_5m_tokens) == (2048, 1536)
    assert usage.cache_write_1h_tokens == 512
    assert usage.reasoning_tokens == 100
    assert usage.prompt_tokens == 3120 + 18240 + 2048
    assert response.served_by_fallback is False
    assert response.usage_by_model == ()


async def test_refusal_and_server_side_fallback_are_reported() -> None:
    refused = message(
        content=[],
        stop_reason="refusal",
        stop_details={"type": "refusal", "category": "cyber", "explanation": "declined"},
    )
    response = await provider(reply(refused)).call(request())
    assert response.stop_reason is StopReason.REFUSAL
    assert response.stop_details is not None
    assert response.stop_details["category"] == "cyber"

    rescued = message(
        model="claude-opus-5",
        usage={
            "input_tokens": 30,
            "output_tokens": 9,
            "iterations": [
                {
                    "type": "message",
                    "model": "claude-opus-5-5",
                    "input_tokens": 10,
                    "output_tokens": 2,
                },
                {
                    "type": "fallback_message",
                    "model": "claude-opus-5",
                    "input_tokens": 20,
                    "output_tokens": 7,
                },
            ],
        },
    )
    response = await provider(reply(rescued)).call(request())
    assert response.served_by_fallback is True
    assert response.provider_model_id == "claude-opus-5"
    assert [(m, u.input_tokens, u.output_tokens) for m, u in response.usage_by_model] == [
        ("claude-opus-5-5", 10, 2),
        ("claude-opus-5", 20, 7),
    ]


def sse(*events: dict[str, Any]) -> Handler:
    text = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
    return lambda _r: httpx2.Response(
        200, content=text.encode(), headers={"content-type": "text/event-stream"}
    )


STREAM = sse(
    {
        "type": "message_start",
        "message": message(
            content=[], stop_reason=None, usage={"input_tokens": 50, "output_tokens": 1}
        ),
    },
    {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
    {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Hel"}},
    {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "lo"}},
    {"type": "content_block_stop", "index": 0},
    {
        "type": "content_block_start",
        "index": 1,
        "content_block": {"type": "tool_use", "id": "toolu_9", "name": "fs__read", "input": {}},
    },
    {
        "type": "content_block_delta",
        "index": 1,
        "delta": {"type": "input_json_delta", "partial_json": '{"path": "b.py"}'},
    },
    {"type": "content_block_stop", "index": 1},
    {
        "type": "message_delta",
        "delta": {"stop_reason": "tool_use", "stop_sequence": None},
        "usage": {"output_tokens": 20},
    },
    {"type": "message_stop"},
)


async def test_streaming_for_large_outputs_and_stream_events() -> None:
    seen: list[httpx2.Request] = []
    llm = provider(STREAM, seen)
    tools = (ToolSpec("fs.read", "Read", SCHEMA),)
    response = await llm.call(request(stream=False, max_tokens=64_000, tools=tools))
    assert body_of(seen)["stream"] is True  # > 16k max_tokens always streams
    assert response.text == "Hello"
    assert response.tool_calls[0].data == {
        "id": "toolu_9",
        "name": "fs.read",
        "input": {"path": "b.py"},
    }
    assert (response.usage.input_tokens, response.usage.output_tokens) == (50, 20)

    events = [e async for e in provider(STREAM).stream(request(tools=tools))]
    assert [e.text for e in events if isinstance(e, TextDelta)] == ["Hel", "lo"]
    assert [e.partial_json for e in events if isinstance(e, ToolInputDelta)] == ['{"path": "b.py"}']
    assert [e.index for e in events if isinstance(e, BlockStop)] == [0, 1]
    assert isinstance(events[-1], Done)
    assert events[-1].response.text == "Hello"


def api_error(status: int, kind: str, message_text: str = "nope") -> dict[str, Any]:
    return {"type": "error", "error": {"type": kind, "message": f"{message_text} {KEY}"}}


@pytest.mark.parametrize(
    ("status", "kind", "text", "expected"),
    [
        (429, "rate_limit_error", "slow down", RateLimited),
        (529, "overloaded_error", "busy", Overloaded),
        (500, "api_error", "oops", ProviderUnavailable),
        (503, "api_error", "unavailable", ProviderUnavailable),
        (401, "authentication_error", "bad key", AuthError),
        (403, "permission_error", "forbidden", AuthError),
        (404, "not_found_error", "no such model", NotFound),
        (400, "invalid_request_error", "prompt is too long: 1200000 tokens", ContextTooLarge),
        (400, "invalid_request_error", "tool_choice any is not supported", InvalidRequest),
        (
            400,
            "invalid_request_error",
            "You have reached your specified API usage limits. You will regain access on "
            "2026-12-01 at 00:00 UTC.",
            QuotaExhausted,
        ),
        (
            400,
            "invalid_request_error",
            "Your credit balance is too low to access the Anthropic API.",
            QuotaExhausted,
        ),
        (413, "request_too_large", "too big", ContextTooLarge),
    ],
)
async def test_errors_map_to_normalized_types_without_retries(
    status: int, kind: str, text: str, expected: type[LLMError]
) -> None:
    seen: list[httpx2.Request] = []
    llm = provider(reply(api_error(status, kind, text), status, **{"retry-after": "7"}), seen)
    with pytest.raises(expected) as caught:
        await llm.call(request())
    assert len(seen) == 1  # SDK retries are off; retry.py owns retries
    error = caught.value
    assert error.http_status == status
    assert error.provider == "anthropic"
    assert error.model == "claude-opus-5-5"
    assert KEY not in error.message  # provider text is redacted
    if isinstance(error, RateLimited):
        assert error.retry_after_s == 7.0
    assert error.retryable is (status in {429, 529, 500, 503})


@pytest.mark.parametrize("raised", [httpx2.ConnectError("refused"), httpx2.ReadTimeout("slow")])
async def test_network_failures_are_provider_unavailable(raised: Exception) -> None:
    def fail(_request: httpx2.Request) -> httpx2.Response:
        raise raised

    with pytest.raises(ProviderUnavailable) as caught:
        await provider(fail).call(request())
    assert caught.value.retryable is True


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"max_tokens": 200_000}, "exceeds"),
        ({"model_config_id": "mystery", "system": (), "effort": "high"}, "effort"),
        (
            {"model_config_id": "mystery", "system": (), "tools": (ToolSpec("a.b", "x", SCHEMA),)},
            "tools",
        ),
        ({"tool_choice": "required"}, "without tools"),
        (
            {"messages": tuple(Message.user(f"part {n}", cache=CacheHint()) for n in range(4))},
            "cache breakpoints",
        ),
        (
            {"tools": (ToolSpec("a.b", "x", SCHEMA), ToolSpec("a__b", "y", SCHEMA))},
            "same provider name",
        ),
    ],
)
async def test_requests_a_model_cannot_serve_fail_before_any_call(
    overrides: dict[str, Any], reason: str
) -> None:
    seen: list[httpx2.Request] = []
    with pytest.raises(InvalidRequest, match=reason):
        await provider(reply(message()), seen).call(request(**overrides))
    assert seen == []


async def test_count_tokens_models_and_health() -> None:
    seen: list[httpx2.Request] = []

    def handler(req: httpx2.Request) -> httpx2.Response:
        if req.url.path == "/v1/messages/count_tokens":
            return httpx2.Response(200, json={"input_tokens": 1234})
        if req.url.path == "/v1/models":
            return httpx2.Response(
                200,
                json={
                    "data": [
                        {
                            "type": "model",
                            "id": "claude-opus-5-5",
                            "display_name": "Claude Opus 5.5",
                            "created_at": "2026-01-01T00:00:00Z",
                        }
                    ],
                    "has_more": False,
                    "first_id": "claude-opus-5-5",
                    "last_id": "claude-opus-5-5",
                },
            )
        if req.url.path == "/v1/models/claude-opus-5-5":
            return httpx2.Response(
                200,
                json={
                    "type": "model",
                    "id": "claude-opus-5-5",
                    "display_name": "Claude Opus 5.5",
                    "created_at": "2026-01-01T00:00:00Z",
                },
            )
        return httpx2.Response(404, json=api_error(404, "not_found_error"))

    llm = provider(handler, seen)
    assert await llm.count_tokens(request(tools=(ToolSpec("fs.read", "Read", SCHEMA),))) == 1234
    counted = body_of(seen)
    assert "max_tokens" not in counted
    assert "fallbacks" not in counted
    assert counted["tools"][0]["name"] == "fs__read"
    assert [m["id"] for m in await llm.list_models()] == ["claude-opus-5-5"]
    assert await llm.health_probe("claude-opus-5-5") is True
    assert await llm.health_probe("claude-missing") is False
    assert await llm.count_tokens(request(model_config_id="mystery")) is None  # no endpoint flag
