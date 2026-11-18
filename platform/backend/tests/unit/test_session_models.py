"""Which model a Claude Code session runs (:mod:`aifp.agents.session`): the routed tier's, unless
the operator pinned one model for every session (``AIFP_CLAUDE_SESSION_MODEL``)."""

from __future__ import annotations

import tempfile

from aifp.agents.session import TIER_MODELS, ClaudeCodeBackend, SessionSpec


async def _noop(name: str, data: dict[str, object]) -> tuple[str, bool]:
    return "", False


def test_each_tier_runs_its_model_unless_one_is_pinned() -> None:
    routed = ClaudeCodeBackend()
    assert routed.model_for("t2_balanced") == "sonnet"
    assert routed.model_for("t3_reasoning") == "opus"
    assert routed.model_for("t1_light") == "haiku"
    assert routed.model_for(None) is None  # no tier: the account's default model
    assert routed.model_for("t9_unknown") is None
    pinned = ClaudeCodeBackend(model="claude-opus-5-5")
    assert {pinned.model_for(tier) for tier in TIER_MODELS} == {"claude-opus-5-5"}


def test_the_session_options_carry_the_tier_model_and_effort() -> None:
    spec = SessionSpec(system="s", prompt="p", tools=(), effort="high", tier="t2_balanced")
    cwd = tempfile.mkdtemp(prefix="aifp-session-test-")
    options = ClaudeCodeBackend()._options(spec, _noop, cwd)
    assert (options.model, options.effort) == ("sonnet", "high")
    assert ClaudeCodeBackend(model="opus")._options(spec, _noop, cwd).model == "opus"
