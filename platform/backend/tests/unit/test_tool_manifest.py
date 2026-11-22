"""The roles' tool grants against the tools that exist (aifp.tools.specs)."""

from __future__ import annotations

from aifp.agents.definitions import load_definitions
from aifp.tools.specs import PLANNED_TOOLS, TOOLS, implemented


def test_every_grant_is_a_tool_that_exists_or_one_that_is_planned() -> None:
    definitions = load_definitions()
    granted = {tool for d in definitions.values() for tool in d.tools}
    unknown = granted - set(TOOLS) - PLANNED_TOOLS
    assert unknown == set(), f"granted in agents.yaml, neither built nor planned: {unknown}"
    # A tool that has been built leaves the planned list.
    assert PLANNED_TOOLS.isdisjoint(TOOLS)


def test_only_tools_an_agent_can_call_are_listed() -> None:
    assert implemented(["fs.read", "browser.check", "task.report", "fs.read"]) == [
        "fs.read",
        "task.report",
    ]
    for role, definition in load_definitions().items():
        assert "task.report" in implemented(definition.tools), role
