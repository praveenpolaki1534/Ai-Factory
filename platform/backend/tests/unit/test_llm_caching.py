"""CachePlanner (07 §3.2-3.4): breakpoints fitted to each model's caching capability."""

from __future__ import annotations

import json
from dataclasses import replace

import httpx2
import pytest

from aifp.llm.adapters.anthropic import CLAUDE_CAPABILITIES, AnthropicProvider
from aifp.llm.caching import CachePlanner, fingerprint, role_prefix_sha256
from aifp.llm.provider import CONSERVATIVE, StaticModels
from aifp.llm.types import CacheHint, ContentBlock, InvalidRequest, LLMRequest, Message, ToolSpec

CLAUDE = CLAUDE_CAPABILITIES["claude-opus-5-5"]  # explicit + top-level, 4 breakpoints, min 512
BIG = "x" * 4_000  # ~1.1k tokens at 3.5 chars/token: above the 512-token minimum
TOOL = ToolSpec("fs.read", "Read a file", {"type": "object", "properties": {}})


def req(
    *,
    l1: str = BIG,
    l3: str = BIG,
    task: str = BIG,
    ttl1: str = "5m",
    ttl2: str = "5m",
    auto: str | None = "5m",
    slots: bool = True,
) -> LLMRequest:
    return LLMRequest(
        model_config_id="m",
        system=(
            ContentBlock.of_text(l1, cache=CacheHint(ttl1, "bp1" if slots else None)),  # type: ignore[arg-type]
            ContentBlock.of_text(l3, cache=CacheHint(ttl2, "bp2" if slots else None)),  # type: ignore[arg-type]
        ),
        messages=(Message.user(task, cache=CacheHint("5m", "bp3" if slots else None)),),
        tools=(TOOL,),
        request_cache_ttl=auto,  # type: ignore[arg-type]
    )


def hints(request: LLMRequest) -> list[tuple[str | None, str | None]]:
    blocks = [*request.system, *(b for m in request.messages for b in m.content)]
    return [(b.cache.slot, b.cache.ttl) if b.cache else (None, None) for b in blocks]


def test_claude_keeps_all_four_breakpoints() -> None:
    planned = CachePlanner().plan(req(ttl1="1h", ttl2="1h"), CLAUDE)
    assert planned.plan == {"bp1": "1h", "bp2": "1h", "bp3": "5m", "auto": "5m"}
    assert hints(planned.request) == [("bp1", "1h"), ("bp2", "1h"), ("bp3", "5m")]
    assert planned.request.request_cache_ttl == "5m"


def test_unchanged_plan_returns_the_same_request() -> None:
    original = req()
    assert CachePlanner().plan(original, CLAUDE).request is original


def test_short_prefix_breakpoints_are_dropped() -> None:
    planned = CachePlanner().plan(req(l1="short rules", l3="short", task=BIG), CLAUDE)
    assert planned.plan == {
        "bp1": "dropped:below_min_prefix",
        "bp2": "dropped:below_min_prefix",
        "bp3": "5m",
        "auto": "5m",
    }
    assert hints(planned.request) == [(None, None), (None, None), ("bp3", "5m")]


def test_one_hour_never_follows_five_minutes_and_bp3_is_always_short() -> None:
    planned = CachePlanner().plan(req(ttl1="5m", ttl2="1h"), CLAUDE)
    assert planned.plan["bp2"] == "5m"
    long_bp3 = replace(req(), messages=(Message.user(BIG, cache=CacheHint("1h", "bp3")),))
    assert CachePlanner().plan(long_bp3, CLAUDE).plan["bp3"] == "5m"


def test_breakpoint_limit_drops_the_tail_first_then_bp3() -> None:
    three = replace(CLAUDE, max_cache_breakpoints=3)
    assert CachePlanner().plan(req(), three).plan == {
        "bp1": "5m",
        "bp2": "5m",
        "bp3": "5m",
        "auto": "dropped:over_limit",
    }
    two = replace(CLAUDE, max_cache_breakpoints=2)
    planned = CachePlanner().plan(req(), two)
    assert planned.plan["bp3"] == "dropped:over_limit"
    assert planned.request.request_cache_ttl is None


@pytest.mark.parametrize("mode", ["automatic", "none", "unknown"])
def test_providers_without_explicit_markers_get_none(mode: str) -> None:
    caps = replace(CONSERVATIVE, prompt_caching=mode, max_cache_breakpoints=4)  # type: ignore[arg-type]
    planned = CachePlanner().plan(req(), caps)
    assert hints(planned.request) == [(None, None)] * 3
    assert planned.request.request_cache_ttl is None
    assert planned.plan["bp1"] == "dropped:no_explicit_caching"
    assert planned.plan["auto"] == "dropped:no_automatic_marker"


def test_explicit_only_provider_keeps_blocks_but_not_the_top_level_marker() -> None:
    planned = CachePlanner().plan(req(), replace(CLAUDE, prompt_caching="explicit"))
    assert planned.plan == {
        "bp1": "5m",
        "bp2": "5m",
        "bp3": "5m",
        "auto": "dropped:no_automatic_marker",
    }


def test_unlabelled_hints_get_slots_by_position_and_duplicates_drop() -> None:
    planned = CachePlanner().plan(req(slots=False), CLAUDE)
    assert hints(planned.request) == [("bp1", "5m"), ("bp2", "5m"), ("bp3", "5m")]
    twice = replace(
        req(),
        messages=(
            Message.user(BIG, cache=CacheHint("5m", "bp3")),
            Message.user(BIG, cache=CacheHint("5m", "bp3")),
        ),
    )
    planned = CachePlanner().plan(twice, CLAUDE)
    assert hints(planned.request)[-1] == (None, None)


def test_fingerprint_covers_content_not_markers() -> None:
    a = req(ttl1="1h")
    b = req(ttl1="5m", auto=None)
    assert role_prefix_sha256(a) == role_prefix_sha256(b)
    assert role_prefix_sha256(a) == fingerprint((TOOL,), a.system[:1])
    assert role_prefix_sha256(req(l1=BIG + "!")) != role_prefix_sha256(a)
    # L3 and the task are outside the role prefix: they do not change the fingerprint.
    assert role_prefix_sha256(req(l3="other", task="other")) == role_prefix_sha256(a)


async def test_anthropic_adapter_rejects_one_hour_after_five_minutes() -> None:
    def never(_r: httpx2.Request) -> httpx2.Response:  # pragma: no cover - must not be called
        raise AssertionError

    llm = AnthropicProvider(
        api_key="sk-ant-api03-EXAMPLE-caching-0123456789",
        models=StaticModels({"m": "claude-opus-5-5"}),
        http_client_factory=lambda: httpx2.AsyncClient(transport=httpx2.MockTransport(never)),
    )
    with pytest.raises(InvalidRequest, match="1h cache breakpoint cannot follow"):
        await llm.call(replace(req(ttl1="5m", ttl2="1h"), stream=False, max_tokens=1_000))


async def test_planned_claude_request_is_accepted_by_the_adapter() -> None:
    seen: list[httpx2.Request] = []

    def ok(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        body = {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": "claude-opus-5-5",
            "content": [{"type": "text", "text": "ok"}],
            "stop_reason": "end_turn",
            "stop_sequence": None,
            "usage": {"input_tokens": 5, "output_tokens": 1},
        }
        return httpx2.Response(200, json=body, headers={"request-id": "req_1"})

    llm = AnthropicProvider(
        api_key="sk-ant-api03-EXAMPLE-caching-0123456789",
        models=StaticModels({"m": "claude-opus-5-5"}),
        http_client_factory=lambda: httpx2.AsyncClient(transport=httpx2.MockTransport(ok)),
    )
    planned = CachePlanner().plan(req(ttl1="5m", ttl2="1h"), CLAUDE)  # 1h lowered to 5m
    await llm.call(replace(planned.request, stream=False, max_tokens=1_000))
    body = json.loads(seen[0].content)
    assert [b.get("cache_control") for b in body["system"]] == [{"type": "ephemeral"}] * 2
    assert body["cache_control"] == {"type": "ephemeral"}
