"""Debug-task suspects (08 §B5): the files failing gate evidence names, and path mentions."""

from __future__ import annotations

from aifp.gates.runner import GateOutcome
from aifp.indexing.mentions import match, paths_in
from aifp.orchestrator.grants import suspects

FILES = {"app/items.py", "app/api.py", "tests/test_items.py", ".env", "README.md"}


def test_paths_in_and_match() -> None:
    text = 'File "/workspace/app/items.py", line 3 (see ./README.md and app/items.py again)'
    assert paths_in(text) == ("/workspace/app/items.py", "README.md", "app/items.py")
    assert match("/workspace/app/items.py", FILES) == "app/items.py"
    assert match("lib/other.py", FILES) is None


def test_suspects_come_from_files_test_ids_and_stack_traces() -> None:
    failed = [
        GateOutcome(
            "unit_tests",
            "fail",
            blockers=[
                {
                    "summary": "tests/test_items.py::test_list failed: KeyError",
                    "file": "tests/test_items.py",
                    "test_id": "tests/test_items.py::test_list",
                },
                {
                    "summary": "traceback",
                    "excerpt": 'File "/workspace/app/items.py", line 3, in list_items\n'
                    'File "/srv/.env", line 1',
                },
            ],
        ),
        GateOutcome("compile", "fail", blockers=[{"summary": "SyntaxError in lib/gone.py"}]),
    ]
    assert suspects(failed, FILES) == ["tests/test_items.py", "app/items.py"]  # no secrets
    assert (
        suspects([GateOutcome("backend_start", "fail", blockers=[{"summary": "exit 1"}])], FILES)
        == []
    )
