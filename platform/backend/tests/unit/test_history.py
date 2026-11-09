"""In-attempt history management (07 §5.7): old tool results become stubs past 85% of the
budget, the last turns are kept, and a history that still does not fit is ``full``."""

from __future__ import annotations

from aifp.agents import history
from aifp.agents.history import Fit, HistoryManager, clear, stub
from aifp.llm.tokens import DEFAULT_HEURISTIC
from aifp.llm.types import ContentBlock, Message, Role


def conversation(turns: int, size: int = 4000) -> list[Message]:
    messages = [Message.user("context " * 100)]
    for i in range(turns):
        messages.append(
            Message(
                Role.ASSISTANT,
                (ContentBlock.of_tool_use(f"t{i}", "fs.read", {"path": f"app/m{i}.py"}),),
            )
        )
        messages.append(Message(Role.USER, (ContentBlock.of_tool_result(f"t{i}", "x" * size),)))
    return messages


def results(messages: list[Message]) -> list[str]:
    return [
        b.text or ""
        for m in messages
        if m.role is Role.USER
        for b in m.content
        if b.type == "tool_result"
    ]


def test_clear_keeps_the_last_turns_and_the_calls() -> None:
    messages = conversation(8)
    cleared, saved = clear(messages, keep_turns=6)
    assert cleared == 2
    assert saved > 1500
    texts = results(messages)
    tokens = DEFAULT_HEURISTIC.block_tokens(ContentBlock.of_tool_result("t0", "x" * 4000))
    assert texts[0] == stub("fs.read", {"path": "app/m0.py"}, tokens)
    assert (
        texts[0] == f"[cleared: fs.read app/m0.py, {tokens} tokens; call it again if you need it]"
    )
    assert texts[1].startswith("[cleared: fs.read app/m1.py, ")
    assert all(t == "x" * 4000 for t in texts[2:])
    # The model's calls stay, and clearing again changes nothing.
    assert sum(1 for m in messages if m.role is Role.ASSISTANT) == 8
    assert clear(messages, keep_turns=6) == (0, 0)


def test_small_results_are_not_worth_a_stub() -> None:
    messages = conversation(8, size=40)
    assert clear(messages, keep_turns=6) == (0, 0)


def test_fit_clears_then_reports_full(monkeypatch: object) -> None:
    messages = conversation(8)
    manager = HistoryManager(c_total=10_000, fixed_tokens=0)
    assert manager.tokens(messages) > manager.limit
    assert manager.fit(messages) is Fit.CLEARED  # two stubs bring it under 8,500
    assert manager.cleared == 2
    assert manager.fit(messages) is Fit.OK
    small = HistoryManager(c_total=4_000, fixed_tokens=0)
    assert small.fit(conversation(8)) is Fit.FULL  # six kept turns alone are too big
    assert history.THRESHOLD == 0.85
