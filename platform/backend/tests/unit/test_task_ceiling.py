"""The default per-task token ceiling (G-06): sized from the context caps and the turn limit."""

from __future__ import annotations

from pathlib import Path

import yaml

from aifp.context import builder
from aifp.llm import ceilings
from aifp.llm.budget import TASK_RETRY_BUDGET_PCT
from aifp.llm.ceilings import task_ceiling_tokens

AGENTS = Path(__file__).resolve().parents[3] / "playbooks" / "agents.yaml"


def test_the_ceiling_scales_with_the_planners_size() -> None:
    assert task_ceiling_tokens("implement_backend", "s") == 1_800_000
    assert task_ceiling_tokens("implement_backend", "m") == 3_600_000
    assert task_ceiling_tokens("implement_backend", "l") == 7_200_000
    # No size, or one the planner does not use, counts as medium.
    assert task_ceiling_tokens("implement_backend", None) == 3_600_000
    assert task_ceiling_tokens("implement_backend", "xl") == 3_600_000


def test_the_ceiling_scales_with_the_task_types_context() -> None:
    assert task_ceiling_tokens("design_architecture", "l") == 14_400_000
    assert task_ceiling_tokens("generate_docs", "m") == 1_800_000
    assert task_ceiling_tokens("classify_input", "m") == 900_000
    # Types the table does not name are 96k work; a task with no type at all too.
    assert task_ceiling_tokens("debug_failure", "m") == 3_600_000
    assert task_ceiling_tokens(None, None) == 3_600_000
    # Never under the 400k the platform started with.
    assert task_ceiling_tokens("classify_input", "s") == 450_000
    assert ceilings.MIN_TOKENS == 400_000


def test_the_type_table_follows_the_context_caps() -> None:
    for task_type, cap in builder._CAPS.items():
        expected = cap / ceilings.BASE_CONTEXT
        if expected == 1.0:
            assert task_type not in ceilings.TYPE
            continue
        factor = ceilings.TYPE[task_type]
        # 200k caps count as 2 (a little under 200/96), 16k as a quarter (a little over 16/96).
        assert abs(factor - expected) <= 0.1, task_type
    assert set(ceilings.TYPE) <= set(builder._CAPS)
    assert builder.context_cap("implement_backend") == ceilings.BASE_CONTEXT


def test_the_base_is_three_full_length_attempts_of_implementation() -> None:
    attempt = ceilings.attempt_tokens(ceilings.BASE_CONTEXT)
    assert attempt == 1_184_000
    assert attempt * ceilings.ATTEMPTS <= ceilings.BASE_TOKENS < attempt * (ceilings.ATTEMPTS + 1)
    # The turn limit it assumes is the roles' own.
    roles = yaml.safe_load(AGENTS.read_text(encoding="utf-8"))
    found = _turn_limits(roles)
    assert found
    assert max(found) == ceilings.TURNS


def _turn_limits(node: object) -> list[int]:
    if isinstance(node, dict):
        own = [node["max_tool_turns"]] if isinstance(node.get("max_tool_turns"), int) else []
        return own + [n for value in node.values() for n in _turn_limits(value)]
    if isinstance(node, list):
        return [n for value in node for n in _turn_limits(value)]
    return []


def test_retries_share_two_thirds_of_the_ceiling() -> None:
    assert TASK_RETRY_BUDGET_PCT == ceilings.RETRY_SHARE_PCT == 67
