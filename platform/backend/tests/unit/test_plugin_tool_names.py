"""The longest plugin tool name a manifest allows is still a valid model tool name.

The Messages API takes a tool ``name`` matching ``^[a-zA-Z0-9_-]{1,128}$`` (platform docs,
"Define tools"). An agent sees a plugin tool as ``plugin__<plugin>__<tool>`` on the API backend
and as ``mcp__aifp__plugin__<plugin>__<tool>`` in a ``claude_session``. The manifest's patterns
(plugin 31, declared tool 41, MCP tool 40 characters) keep both within it; this test fails if a
pattern grows past that.
"""

from __future__ import annotations

import re

import pytest

from aifp.agents import org_plugins
from aifp.agents.session import session_tool_name
from aifp.llm.adapters.anthropic import provider_tool_name

API_TOOL_NAME = re.compile(r"^[a-zA-Z0-9_-]{1,128}$")


def longest(pattern: str) -> int:
    """The longest match of a ``^[first][rest]{1,n}$``-shaped pattern."""
    found = re.findall(r"\{1,(\d+)\}", pattern)
    assert len(found) == 1, pattern
    return int(found[0]) + (1 if re.match(r"^\^\[[^\]]+\]\[", pattern) else 0)


def field_pattern(model: type, field: str) -> str:
    for meta in model.model_fields[field].metadata:  # type: ignore[attr-defined]
        if getattr(meta, "pattern", None):
            return str(meta.pattern)
    pytest.fail(f"{model.__name__}.{field} has no pattern")


@pytest.mark.parametrize(
    ("tool_pattern", "kind"),
    [
        (field_pattern(org_plugins.PluginTool, "name"), "declared"),
        (org_plugins.MCP_TOOL, "mcp"),
    ],
)
def test_the_longest_plugin_tool_name_is_a_valid_tool_name(tool_pattern: str, kind: str) -> None:
    plugin = "p" * longest(field_pattern(org_plugins.PluginManifest, "name"))
    tool = "t" * longest(tool_pattern)
    canonical = org_plugins.tool_name(plugin, tool)
    for seen in (provider_tool_name(canonical), session_tool_name(canonical)):
        assert API_TOOL_NAME.fullmatch(seen), (kind, len(seen), seen)
    assert len(session_tool_name(canonical)) <= 93  # the margin today, noted in the docs
