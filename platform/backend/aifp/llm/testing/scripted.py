"""``ScriptedProvider``: an exact script of expected requests and canned responses (11 §4.3).

A script is a list of steps. Each step may assert on the request the runtime built (``expect``)
and says what to answer (``respond``). Unknown ``expect`` keys fail at load, so a script can never
pass by silently ignoring an assertion.

Supported ``expect`` keys:

| Key                 | Meaning                                                          |
|---------------------|------------------------------------------------------------------|
| ``tools_subset_of`` | every offered tool name is in this list                          |
| ``tools_include``   | these tool names are offered                                     |
| ``max_input_tokens``| the heuristic input estimate (07 §6) is at most this             |
| ``system_contains`` | this text occurs in the system blocks                            |
| ``last_user_contains`` | this text occurs in the last user message                     |
| ``effort``, ``tool_choice``, ``max_tokens`` | equal to the request's value             |

``context_layers_present`` (11 §4.3) needs the ContextBuilder's layer manifest and is rejected
until that lands (P2, E2.9).

``respond`` is an :class:`~aifp.llm.types.LLMResponse` or a shorthand mapping: ``text``,
``tool_calls`` (``[{name, input, id?}]``), ``stop_reason``, ``stop_details``, ``usage``. Without
``usage`` the step reports a heuristic estimate with ``source="estimated"``.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from aifp.llm.provider import (
    CONSERVATIVE,
    Done,
    ProviderCapabilities,
    StreamEvent,
    UsageUpdate,
)
from aifp.llm.testing.replay import usage_from_dict
from aifp.llm.tokens import DEFAULT_HEURISTIC
from aifp.llm.types import ContentBlock, LLMRequest, LLMResponse, Role, StopReason, Usage

SUPPORTED_EXPECT = frozenset(
    {
        "tools_subset_of",
        "tools_include",
        "max_input_tokens",
        "system_contains",
        "last_user_contains",
        "effort",
        "tool_choice",
        "max_tokens",
    }
)
_NOT_YET = {"context_layers_present": "needs the ContextBuilder layer manifest (P2, E2.9)"}


class ScriptMismatchError(AssertionError):
    """The runtime built a request the script did not expect."""


class ScriptExhaustedError(AssertionError):
    """More calls than scripted steps."""


@dataclass(frozen=True, slots=True)
class ScriptStep:
    respond: LLMResponse | Mapping[str, Any]
    expect: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for key in self.expect:
            if key in _NOT_YET:
                msg = f"expect.{key} is not supported yet: {_NOT_YET[key]}"
                raise ValueError(msg)
            if key not in SUPPORTED_EXPECT:
                msg = f"unknown expect key {key!r}"
                raise ValueError(msg)


def _text_of(blocks: Sequence[ContentBlock]) -> str:
    return "\n".join(b.text or "" for b in blocks)


@dataclass
class ScriptedProvider:
    steps: Sequence[ScriptStep]
    provider_key_value: str = "scripted"
    model_id: str = "scripted-model"
    caps: ProviderCapabilities = CONSERVATIVE
    requests: list[LLMRequest] = field(default_factory=list)

    @classmethod
    def from_yaml(cls, source: str | Path, **kwargs: Any) -> ScriptedProvider:
        text = source.read_text(encoding="utf-8") if isinstance(source, Path) else source
        script = yaml.safe_load(text) or {}
        steps = [
            ScriptStep(respond=step.get("respond", {}), expect=step.get("expect", {}))
            for step in script.get("steps", [])
        ]
        return cls(steps=steps, **kwargs)

    @property
    def provider_key(self) -> str:
        return self.provider_key_value

    def capabilities(self, provider_model_id: str) -> ProviderCapabilities:
        return self.caps

    async def call(self, req: LLMRequest) -> LLMResponse:
        index = len(self.requests)
        self.requests.append(req)
        if index >= len(self.steps):
            msg = f"call {index + 1} has no scripted step ({len(self.steps)} scripted)"
            raise ScriptExhaustedError(msg)
        step = self.steps[index]
        self._check(index, step.expect, req)
        if isinstance(step.respond, LLMResponse):
            return step.respond
        return self._shorthand(index, step.respond, req)

    async def stream(self, req: LLMRequest) -> AsyncIterator[StreamEvent]:
        response = await self.call(req)
        yield UsageUpdate(response.usage)
        yield Done(response)

    async def count_tokens(self, req: LLMRequest) -> int | None:
        return None

    async def list_models(self) -> list[dict[str, Any]]:
        return [{"id": self.model_id}]

    async def health_probe(self, provider_model_id: str) -> bool:
        return True

    def assert_finished(self) -> None:
        if len(self.requests) != len(self.steps):
            msg = f"{len(self.steps)} steps scripted, {len(self.requests)} called"
            raise ScriptMismatchError(msg)

    # --- internals -------------------------------------------------------------------------------

    @staticmethod
    def _check(index: int, expect: Mapping[str, Any], req: LLMRequest) -> None:
        problems: list[str] = []
        names = {tool.name for tool in req.tools}
        if "tools_subset_of" in expect and not names <= set(expect["tools_subset_of"]):
            problems.append(f"unexpected tools {sorted(names - set(expect['tools_subset_of']))}")
        if "tools_include" in expect and not set(expect["tools_include"]) <= names:
            problems.append(f"missing tools {sorted(set(expect['tools_include']) - names)}")
        if "max_input_tokens" in expect:
            estimate = DEFAULT_HEURISTIC.request_tokens(req)
            if estimate > int(expect["max_input_tokens"]):
                problems.append(f"input estimate {estimate} > {expect['max_input_tokens']}")
        if "system_contains" in expect and expect["system_contains"] not in _text_of(req.system):
            problems.append(f"system lacks {expect['system_contains']!r}")
        if "last_user_contains" in expect:
            users = [m for m in req.messages if m.role is Role.USER]
            last = _text_of(users[-1].content) if users else ""
            if expect["last_user_contains"] not in last:
                problems.append(f"last user message lacks {expect['last_user_contains']!r}")
        for key in ("effort", "tool_choice", "max_tokens"):
            if key in expect and getattr(req, key) != expect[key]:
                problems.append(f"{key} {getattr(req, key)!r} != {expect[key]!r}")
        if problems:
            raise ScriptMismatchError(f"step {index + 1}: " + "; ".join(problems))

    def _shorthand(self, index: int, respond: Mapping[str, Any], req: LLMRequest) -> LLMResponse:
        blocks: list[ContentBlock] = []
        if respond.get("text"):
            blocks.append(ContentBlock.of_text(str(respond["text"])))
        calls = respond.get("tool_calls") or []
        for n, call in enumerate(calls):
            tool_id = call.get("id") or f"toolu_scripted_{index + 1}_{n + 1}"
            blocks.append(ContentBlock.of_tool_use(tool_id, call["name"], call.get("input", {})))
        default_stop = StopReason.TOOL_USE if calls else StopReason.END_TURN
        stop = StopReason(respond.get("stop_reason", default_stop))
        if "usage" in respond:
            usage = usage_from_dict(respond["usage"])
        else:
            usage = Usage(
                input_tokens=DEFAULT_HEURISTIC.request_tokens(req),
                output_tokens=DEFAULT_HEURISTIC.text_tokens(len(str(respond.get("text", "")))),
                source="estimated",
            )
        return LLMResponse(
            content=tuple(blocks),
            stop_reason=stop,
            stop_details=respond.get("stop_details"),
            usage=usage,
            provider_model_id=self.model_id,
            provider_request_id=f"scripted-{index + 1}",
            latency_ms=0,
        )
