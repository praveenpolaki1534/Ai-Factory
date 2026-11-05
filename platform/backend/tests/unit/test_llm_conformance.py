"""Adapter conformance (10 E2.2, 11 §4): every provider answers the same exchange the same way.

The same contract checks run against the Anthropic adapter (real SDK, mock transport), the
``ScriptedProvider`` and a ``ReplayProvider`` built from a recording, so a double can never drift
from what a real adapter returns.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any

import httpx2
import pytest

from aifp.llm.adapters.anthropic import AnthropicProvider
from aifp.llm.provider import Done, LLMProvider, StaticModels
from aifp.llm.testing.replay import RecordingProvider, ReplayProvider
from aifp.llm.testing.scripted import ScriptedProvider, ScriptStep
from aifp.llm.tokens import Heuristic
from aifp.llm.types import (
    ContentBlock,
    LLMRequest,
    LLMResponse,
    Message,
    Role,
    StopReason,
    ToolSpec,
)

SCHEMA = {
    "type": "object",
    "properties": {"path": {"type": "string"}},
    "required": ["path"],
    "additionalProperties": False,
}
TOOLS = (ToolSpec("fs.read", "Read a file", SCHEMA), ToolSpec("task.report", "Report", SCHEMA))
TURN_1 = LLMRequest(
    model_config_id="sonnet",
    system=(ContentBlock.of_text("You are backend_dev."),),
    messages=(Message.user("Read app.py"),),
    tools=TOOLS,
    effort="medium",
    max_tokens=8_000,
    stream=False,
)
TOOL_CALL = {"id": "toolu_1", "name": "fs.read", "input": {"path": "app.py"}}
USAGE_1 = {"input_tokens": 1200, "output_tokens": 40, "cache_read_input_tokens": 3000}


def turn_2(first: LLMResponse) -> LLMRequest:
    return LLMRequest(
        model_config_id="sonnet",
        system=TURN_1.system,
        messages=(
            *TURN_1.messages,
            Message(Role.ASSISTANT, first.content),
            Message(Role.USER, (ContentBlock.of_tool_result("toolu_1", "print('hi')"),)),
        ),
        tools=TOOLS,
        effort="medium",
        max_tokens=8_000,
        stream=False,
    )


def _anthropic_json(request: httpx2.Request) -> httpx2.Response:
    body = json.loads(request.content)
    if len(body["messages"]) == 1:
        content: list[dict[str, Any]] = [
            {"type": "tool_use", "id": "toolu_1", "name": "fs__read", "input": {"path": "app.py"}}
        ]
        stop, usage = "tool_use", USAGE_1
    else:
        content = [{"type": "text", "text": "app.py prints hi."}]
        stop, usage = "end_turn", {"input_tokens": 1300, "output_tokens": 12}
    return httpx2.Response(
        200,
        json={
            "id": "msg",
            "type": "message",
            "role": "assistant",
            "model": "claude-sonnet-5-5",
            "content": content,
            "stop_reason": stop,
            "stop_sequence": None,
            "stop_details": None,
            "usage": usage,
        },
    )


def anthropic() -> LLMProvider:
    return AnthropicProvider(
        api_key="sk-ant-api03-conformance-0123456789",
        models=StaticModels({"sonnet": "claude-sonnet-5-5"}),
        http_client_factory=lambda: httpx2.AsyncClient(
            transport=httpx2.MockTransport(_anthropic_json)
        ),
    )


def scripted() -> ScriptedProvider:
    return ScriptedProvider(
        [
            ScriptStep(
                respond={"tool_calls": [TOOL_CALL], "usage": USAGE_1},
                expect={"tools_include": ["fs.read"], "effort": "medium"},
            ),
            ScriptStep(
                respond={
                    "text": "app.py prints hi.",
                    "usage": {"input_tokens": 1300, "output_tokens": 12},
                }
            ),
        ],
        provider_key_value="anthropic",
    )


async def replay() -> LLMProvider:
    recorder = RecordingProvider(scripted(), alias_for=lambda _: "t2_balanced")
    first = await recorder.call(TURN_1)
    await recorder.call(turn_2(first))
    return ReplayProvider(recorder.recorded, alias_for=lambda _: "t2_balanced")


async def _sync(factory: Callable[[], LLMProvider]) -> LLMProvider:
    return factory()


FACTORIES: dict[str, Callable[[], Awaitable[LLMProvider]]] = {
    "anthropic": lambda: _sync(anthropic),
    "scripted": lambda: _sync(scripted),
    "replay": replay,
}


@pytest.mark.parametrize("name", sorted(FACTORIES))
async def test_tool_round_trip_contract(name: str) -> None:
    provider = await FACTORIES[name]()
    first = await provider.call(TURN_1)

    assert first.stop_reason is StopReason.TOOL_USE
    [call] = first.tool_calls
    assert call.data is not None
    assert call.data["name"] == "fs.read"  # canonical name, whatever the provider uses
    assert call.data["input"] == {"path": "app.py"}
    assert first.usage.input_tokens == 1200  # uncached portion only
    assert first.usage.cache_read_input_tokens == 3000
    assert first.usage.prompt_tokens == 4200
    assert first.provider_model_id

    second = await provider.call(turn_2(first))
    assert second.stop_reason is StopReason.END_TURN
    assert second.text == "app.py prints hi."
    assert second.tool_calls == ()


@pytest.mark.parametrize("name", ["scripted", "replay"])
async def test_stream_ends_with_the_same_response_as_call(name: str) -> None:
    provider = await FACTORIES[name]()
    events = [event async for event in provider.stream(TURN_1)]
    done = events[-1]
    assert isinstance(done, Done)
    assert done.response.tool_calls[0].data == TOOL_CALL


@pytest.mark.parametrize("name", sorted(FACTORIES))
async def test_auxiliary_calls_have_the_contract_types(name: str) -> None:
    provider = await FACTORIES[name]()
    assert isinstance(provider.provider_key, str)
    assert provider.capabilities("claude-sonnet-5-5").max_output_tokens > 0
    if name != "anthropic":  # the adapter's auxiliary endpoints are covered in its own tests
        assert await provider.count_tokens(TURN_1) is None
        assert isinstance(await provider.health_probe("x"), bool)


def test_token_heuristic_from_07() -> None:
    heuristic = Heuristic()
    assert heuristic.text_tokens(0) == 0
    assert heuristic.text_tokens(350) == 115  # 350 / 3.5 * 1.15
    image = LLMRequest(
        model_config_id="m",
        system=(),
        messages=(Message(Role.USER, (ContentBlock("image", data={"source": {}}),)),),
    )
    assert heuristic.request_tokens(image) == 1_600
    assert Heuristic(margin=0.25).text_tokens(350) == 125
    assert heuristic.request_tokens(TURN_1) > heuristic.text_tokens(len("Read app.py"))
