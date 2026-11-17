"""Which paths are files written to instruct AI coding tools (P5 E5.6, 09 SC-38)."""

from __future__ import annotations

import pytest

from aifp.workspace.paths import is_instruction_file


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("AGENTS.md", True),
        ("./CLAUDE.md", True),
        (".cursorrules", True),
        ("web/.cursor/rules/style.mdc", True),
        (".claude/commands/deploy.md", True),
        (".github/copilot-instructions.md", True),
        (".github/instructions/api.instructions.md", True),
        ("x/.windsurfrules", True),
        ("docs/agents.md", False),
        ("README.md", False),
        ("app/claude.py", False),
    ],
)
def test_instruction_files(path: str, expected: bool) -> None:
    assert is_instruction_file(path) is expected
