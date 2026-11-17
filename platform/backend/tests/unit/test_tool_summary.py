"""The activity line of an ``agent.tool_call`` event: the tool and its target, never content."""

from collections.abc import Mapping

from aifp.agents.store import SUMMARY_MAX, tool_summary
from aifp.tools.gateway import ToolCall


def summary(name: str, data: Mapping[str, object]) -> str:
    return tool_summary(ToolCall("call_1", name, dict(data)))


def test_a_file_tool_names_its_path_and_not_its_content() -> None:
    assert summary("fs.write_new", {"path": "app/cart.py", "content": "SECRET"}) == (
        "fs.write_new app/cart.py"
    )
    patch = {"path": "app/cart.py", "edits": [{"search": "a", "replace": "SECRET"}]}
    assert summary("fs.apply_patch", patch) == "fs.apply_patch app/cart.py"


def test_a_command_shows_its_command_line() -> None:
    assert summary("exec.run", {"cwd": "frontend", "argv": ["npx", "vitest", "run"]}) == (
        "exec.run npx vitest run"
    )


def test_a_tool_without_a_target_is_only_its_name_and_long_text_is_cut() -> None:
    assert summary("git.diff", {}) == "git.diff"
    assert summary("task.report", {"status": "completed", "summary": "long text"}) == "task.report"
    long = summary("fs.search", {"query": "word\n" * 200})
    assert len(long) == SUMMARY_MAX
    assert "\n" not in long
