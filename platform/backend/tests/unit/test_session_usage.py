"""A Claude Code session's tokens are counted from its results (P10 slice 19).

The load test of 10 concurrent builds found every ``claude_session`` attempt recorded with almost
no output: the CLI sends each assistant message with the usage it started with (6 output tokens)
and only the result carries the real count (637). The payloads below are a real session's
(``usage_probe.py``, one 300-word answer).
"""

from __future__ import annotations

from aifp.agents.guards import LoopGuard
from aifp.agents.runtime import AttemptResult, Outcome
from aifp.agents.session import _usage
from aifp.agents.session_runtime import _Attempt

# What the assistant message carried: the usage the message started with.
STARTED = {
    "input_tokens": 2,
    "cache_creation_input_tokens": 93140,
    "cache_read_input_tokens": 0,
    "cache_creation": {"ephemeral_5m_input_tokens": 0, "ephemeral_1h_input_tokens": 93140},
    "output_tokens": 6,
}
# What the result carried: the turn's real total.
RESULT = {**STARTED, "output_tokens": 637, "output_tokens_details": {"thinking_tokens": 35}}


def attempt() -> _Attempt:
    return _Attempt(result=AttemptResult(Outcome.FAILED), guard=LoopGuard(), max_tool_turns=40)


def test_cache_writes_are_split_by_their_ttl() -> None:
    usage = _usage(RESULT)
    assert usage is not None
    assert (usage.cache_write_input_tokens, usage.cache_write_1h_tokens) == (93140, 93140)
    assert usage.cache_write_5m_tokens == 0
    # Without the split, writes count as 5-minute ones (the API's default).
    plain = _usage({"input_tokens": 1, "output_tokens": 2, "cache_creation_input_tokens": 50})
    assert plain is not None
    assert (plain.cache_write_5m_tokens, plain.cache_write_1h_tokens) == (50, 0)


def test_the_result_replaces_what_its_messages_reported() -> None:
    a = attempt()
    started = _usage(STARTED)
    assert started is not None
    a.usage["msg_1"] = started
    assert a.total().output_tokens == 6  # what was recorded before this slice
    a.settle(_usage(RESULT))
    assert a.total().output_tokens == 637
    assert a.total().cache_write_1h_tokens == 93140


def test_turns_add_up_and_a_cut_off_turn_still_counts_its_messages() -> None:
    a = attempt()
    for turn in range(2):  # two turns (a nudge between them), each ended by its result
        message = _usage(STARTED)
        assert message is not None
        a.usage[f"msg_{turn}"] = message
        a.settle(_usage(RESULT))
    # A third turn interrupted before its result: its messages are all there is.
    last = _usage(STARTED)
    assert last is not None
    a.usage["msg_2"] = last
    total = a.total()
    assert total.output_tokens == 637 * 2 + 6
    assert total.input_tokens == 2 * 3
    a.settle(None)  # a result without usage changes nothing
    assert a.total().output_tokens == 637 * 2 + 6
