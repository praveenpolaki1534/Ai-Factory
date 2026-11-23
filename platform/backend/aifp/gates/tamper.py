"""A task that weakens the checks instead of fixing the code (11 §15.4).

A gate that fails can be turned green in two ways: fix what it found, or remove what found it.
Nothing in a passing gate tells the two apart, so the diff is read instead. When a task reports,
:func:`scan` looks at what it did to the project's tests and names, with no model:

- ``removed_test``: a test that is gone and was not moved (no test of that name is added anywhere
  in the diff), or a test file deleted with its tests;
- ``skipped_test``: a marker that stops a test from running or from counting (skip, xfail,
  ``.only``, ``fixme``);
- ``fewer_assertions``: a test file that lost more assertions than it gained;
- ``fewer_steps``: a story's browser test (``e2e/test_*.py``) that walks through fewer acceptance
  criteria than before;
- ``suppression``: a marker that silences the type checker or the linter on a line of a file
  that existed before the task (a new file has no earlier check to weaken).

The findings go back to the task's agent once (:meth:`aifp.agents.runtime.AgentRuntime`), like the
readiness findings of its own lines: restore the check, or say in the report why it no longer
applies. What is still there when the task reports again is kept on the attempt
(``test_integrity``) for the people who review the build. The scan never stops a task by itself:
a test of a removed feature is rightly removed, and only a person can tell.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any

MAX_FINDINGS = 12
MAX_NAMES = 6  # tests named in one finding
MAX_DIFF_BYTES = 8 * 1024 * 1024
# Code the task does not own the meaning of: a migration's source tree, dependencies, builds.
IGNORED_PARTS = frozenset({"source", "node_modules", "vendor", "dist", "build", ".venv", "venv"})
E2E_DIR = "e2e"

_FILE = re.compile(r"^diff --git a/(.+?) b/(.+)$")
_HUNK = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")
_PY_TEST = re.compile(r"^\s*(?:async\s+)?def\s+(test_\w+)\s*\(")
_JS_TEST = re.compile(r"""^\s*(?:it|test)(?:\.each\([^)]*\))?\s*\(\s*(['"`])(.+?)\1""")
_SKIP = re.compile(
    r"@pytest\.mark\.(?:skip|skipif|xfail)\b|\bpytest\.(?:skip|xfail)\s*\(|@unittest\.skip"
    r"|\b(?:it|test|describe)\.(?:skip|only|fixme|todo)\s*\(|\bx(?:it|describe|test)\s*\("
)
_ASSERT = re.compile(r"^\s*assert\b|\bexpect\s*\(|\.should\b|\bassert\w*\s*\(|\braises\s*\(")
_STEP = re.compile(r"\bstep\s*\(")
_SUPPRESS = re.compile(
    r"#\s*type:\s*ignore|#\s*noqa\b|#\s*pragma:\s*no cover|@ts-ignore|@ts-expect-error"
    r"|@ts-nocheck|eslint-disable"
)
_JS_TEST_FILE = re.compile(r"\.(?:test|spec)\.[cm]?[jt]sx?$")
_CODE = re.compile(r"\.(?:py|[cm]?[jt]sx?)$")


def is_test_file(path: str) -> bool:
    pure = PurePosixPath(path)
    name = pure.name
    if name.endswith(".py"):
        return name.startswith("test_") or name.endswith("_test.py")
    return bool(_JS_TEST_FILE.search(name)) or (
        "__tests__" in pure.parts and bool(_CODE.search(name))
    )


def _ignored(path: str) -> bool:
    return bool(IGNORED_PARTS.intersection(PurePosixPath(path).parts[:-1]))


@dataclass(slots=True)
class _File:
    path: str
    created: bool = False
    deleted: bool = False
    removed: list[str] = field(default_factory=list)
    added: list[tuple[int, str]] = field(default_factory=list)  # (new line number, text)


def parse(diff: str) -> list[_File]:
    """The removed and added lines per file of a ``git diff --no-renames`` (any context)."""
    files: list[_File] = []
    current: _File | None = None
    new_line = 0
    for line in diff.splitlines():
        match = _FILE.match(line)
        if match:
            current = _File(match.group(2))
            files.append(current)
            continue
        if current is None:
            continue
        if line.startswith("--- "):
            current.created = line[4:].strip() == "/dev/null"
            continue
        if line.startswith("+++ "):
            current.deleted = line[4:].strip() == "/dev/null"
            continue
        hunk = _HUNK.match(line)
        if hunk:
            new_line = int(hunk.group(2))
            continue
        if line.startswith("+"):
            current.added.append((new_line, line[1:]))
            new_line += 1
        elif line.startswith("-"):
            current.removed.append(line[1:])
        elif line.startswith(" "):
            new_line += 1
    return files


def _tests(lines: list[str], path: str) -> list[str]:
    pattern = _PY_TEST if path.endswith(".py") else _JS_TEST
    group = 1 if path.endswith(".py") else 2
    return [m.group(group) for m in map(pattern.match, lines) if m]


def _count(pattern: re.Pattern[str], lines: list[str]) -> int:
    return sum(1 for line in lines if pattern.search(line))


def _names(names: list[str]) -> str:
    shown = ", ".join(names[:MAX_NAMES])
    return shown + (f" and {len(names) - MAX_NAMES} more" if len(names) > MAX_NAMES else "")


def scan(diff: str) -> list[dict[str, Any]]:
    """What the diff did to the project's checks: ``{rule, file, line, detail}`` per finding,
    the removed and skipped tests first. Empty for a diff too large to read."""
    if len(diff) > MAX_DIFF_BYTES:
        return []
    files = [f for f in parse(diff) if not _ignored(f.path)]
    # A test moved to another file, or renamed in place by rewriting it, is added somewhere.
    added_tests = {
        name
        for f in files
        if is_test_file(f.path)
        for name in _tests([text for _, text in f.added], f.path)
    }
    removed: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    weaker: list[dict[str, Any]] = []
    suppressed: list[dict[str, Any]] = []
    for f in files:
        added = [text for _, text in f.added]
        if is_test_file(f.path):
            gone = [n for n in dict.fromkeys(_tests(f.removed, f.path)) if n not in added_tests]
            if gone:
                what = "the file was deleted with" if f.deleted else "removed"
                removed.append(
                    {
                        "rule": "removed_test",
                        "file": f.path,
                        "line": None,
                        "detail": f"{what} {len(gone)} test(s): {_names(gone)}",
                    }
                )
            for number, text in f.added:
                if _SKIP.search(text) and not _SKIP.search("\n".join(f.removed)):
                    skipped.append(
                        {
                            "rule": "skipped_test",
                            "file": f.path,
                            "line": number,
                            "detail": f"a test no longer runs or counts: {text.strip()[:160]}",
                        }
                    )
                    break
            # A test that left this file took its assertions with it (moved, or reported above).
            here = set(_tests(added, f.path))
            left = [n for n in _tests(f.removed, f.path) if n not in here]
            if not f.created and not f.deleted and not left:
                before, after = _count(_ASSERT, f.removed), _count(_ASSERT, added)
                if before > after:
                    weaker.append(
                        {
                            "rule": "fewer_assertions",
                            "file": f.path,
                            "line": None,
                            "detail": f"{before} assertion(s) removed, {after} added",
                        }
                    )
                parts = PurePosixPath(f.path).parts
                if E2E_DIR in parts[:-1]:
                    before, after = _count(_STEP, f.removed), _count(_STEP, added)
                    if before > after:
                        weaker.append(
                            {
                                "rule": "fewer_steps",
                                "file": f.path,
                                "line": None,
                                "detail": f"{before} step(s) removed, {after} added: the story's "
                                "test covers fewer acceptance criteria",
                            }
                        )
        # Only in a file that was there before: a new file has no earlier check to weaken, and
        # its markers are ordinary code (a real build's new SQLAlchemy models were handed back
        # for the F821 suppression that forward references need).
        if _CODE.search(f.path) and not f.deleted and not f.created:
            before = _count(_SUPPRESS, f.removed)
            marks = [(n, t) for n, t in f.added if _SUPPRESS.search(t)]
            if len(marks) > before:
                number, text = marks[0]
                suppressed.append(
                    {
                        "rule": "suppression",
                        "file": f.path,
                        "line": number,
                        "detail": f"{len(marks) - before} check(s) silenced, the first: "
                        f"{text.strip()[:160]}",
                    }
                )
    return [*removed, *skipped, *weaker, *suppressed][:MAX_FINDINGS]


_ASK = {
    "removed_test": "Restore it, or state in your report's summary which removed feature it "
    "tested.",
    "skipped_test": "Remove the marker and make the test pass.",
    "fewer_assertions": "Restore the assertions, or state in your report's summary why each no "
    "longer applies.",
    "fewer_steps": "Restore the steps: every acceptance criterion of the story is walked through.",
    "suppression": "Fix what the checker reports instead of silencing it.",
}


def message(findings: list[dict[str, Any]]) -> str:
    """What the agent is told: each finding with its place and what to do, then how to go on."""
    lines = [
        "Your changes weaken the project's checks. A failing check is fixed in the code it "
        "checks, never by removing or loosening the check:",
        "",
    ]
    for finding in findings:
        place = finding["file"] + (f":{finding['line']}" if finding.get("line") else "")
        lines.append(f"- {place}: {finding['detail']}. {_ASK[finding['rule']]}")
    lines += [
        "",
        "Correct these and call task.report again. Anything you leave as it is must be explained "
        "in the report's summary; it is recorded for the people who review this build.",
    ]
    return "\n".join(lines)
