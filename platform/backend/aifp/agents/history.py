"""In-attempt history management (07 §5.7): keep an attempt's conversation inside its budget.

Before every model call the runtime asks :meth:`HistoryManager.fit` whether the request (system
blocks, tools and the conversation) still fits in 85% of the attempt's ``C_total``:

- **It fits:** nothing changes.
- **It does not:** tool results older than the last 6 tool turns become one-line stubs
  (``[cleared: fs.read app/orders.py, 2410 tokens; call it again if you need it]``). The model's
  own text and its tool calls are kept. A stub stays a stub, so the cached tail of the prompt
  changes once per clearing, never the BP1-BP3 prefix.
- **It still does not:** ``full``. The runtime ends the attempt and the executor continues it
  from a checkpoint (the work so far and a digest, 14 §12.2) instead of failing it.

Log pointers (``exec.run``) and bounded reads (``fs.read``) keep single results small already
(07 §5.7 steps 1-2). Token counts use the same heuristic as the ContextBuilder.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from aifp.llm.tokens import DEFAULT_HEURISTIC, Heuristic
from aifp.llm.types import ContentBlock, Message, Role

KEEP_TURNS = 6
THRESHOLD = 0.85  # of C_total; read at call time so tests can lower it
MIN_CLEAR_TOKENS = 50  # smaller results are not worth a stub
STUB_PREFIX = "[cleared: "
_TARGET_KEYS = ("path", "qualified_name", "query", "exec_ref", "source")


class Fit(StrEnum):
    OK = "ok"
    CLEARED = "cleared"
    FULL = "full"


def _target(tool_input: Any) -> str:
    if not isinstance(tool_input, dict):
        return ""
    for key in _TARGET_KEYS:
        value = tool_input.get(key)
        if isinstance(value, str) and value:
            return f" {value[:120]}"
    argv = tool_input.get("argv")
    if isinstance(argv, list) and argv:
        return " " + " ".join(str(a) for a in argv)[:120]
    return ""


def stub(name: str, tool_input: Any, tokens: int) -> str:
    return (
        f"{STUB_PREFIX}{name}{_target(tool_input)}, {tokens} tokens; call it again if you need it]"
    )


def clear(
    messages: list[Message], keep_turns: int, heuristic: Heuristic = DEFAULT_HEURISTIC
) -> tuple[int, int]:
    """Replace tool results older than the last ``keep_turns`` tool turns with stubs, in place.
    Returns how many results were cleared and the tokens saved."""
    calls: dict[str, tuple[str, Any]] = {}
    for message in messages:
        if message.role is Role.ASSISTANT:
            for block in message.content:
                if block.type == "tool_use" and block.data:
                    calls[str(block.data["id"])] = (
                        str(block.data["name"]),
                        block.data.get("input"),
                    )
    turns = [
        i
        for i, message in enumerate(messages)
        if message.role is Role.USER and any(b.type == "tool_result" for b in message.content)
    ]
    old = turns[: max(0, len(turns) - keep_turns)]
    cleared = saved = 0
    for i in old:
        blocks: list[ContentBlock] = []
        for block in messages[i].content:
            tokens = heuristic.block_tokens(block)
            if (
                block.type != "tool_result"
                or (block.text or "").startswith(STUB_PREFIX)
                or tokens < MIN_CLEAR_TOKENS
            ):
                blocks.append(block)
                continue
            use_id = str((block.data or {}).get("tool_use_id", ""))
            name, tool_input = calls.get(use_id, ("tool", None))
            short = ContentBlock.of_tool_result(
                use_id, stub(name, tool_input, tokens), is_error=block.is_error
            )
            saved += tokens - heuristic.block_tokens(short)
            cleared += 1
            blocks.append(short)
        messages[i] = Message(messages[i].role, tuple(blocks))
    return cleared, saved


@dataclass
class HistoryManager:
    c_total: int  # the attempt's context budget (07 §5.2)
    fixed_tokens: int  # system blocks and tool specs, the same on every call
    heuristic: Heuristic = DEFAULT_HEURISTIC
    cleared: int = 0
    saved_tokens: int = 0

    @staticmethod
    def of(
        c_total: int,
        system: Sequence[ContentBlock],
        tools_tokens: int,
        heuristic: Heuristic = DEFAULT_HEURISTIC,
    ) -> HistoryManager:
        return HistoryManager(
            c_total, tools_tokens + sum(heuristic.block_tokens(b) for b in system), heuristic
        )

    def tokens(self, messages: Sequence[Message]) -> int:
        return self.fixed_tokens + sum(
            self.heuristic.block_tokens(b) for m in messages for b in m.content
        )

    @property
    def limit(self) -> int:
        return int(self.c_total * THRESHOLD)

    def fit(self, messages: list[Message], *, keep_turns: int = KEEP_TURNS) -> Fit:
        if self.tokens(messages) <= self.limit:
            return Fit.OK
        cleared, saved = clear(messages, keep_turns, self.heuristic)
        self.cleared += cleared
        self.saved_tokens += saved
        if self.tokens(messages) <= self.limit:
            return Fit.CLEARED
        return Fit.FULL
