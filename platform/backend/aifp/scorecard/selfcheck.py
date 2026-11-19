"""A task checks its own work before it reports (04 §10.8).

Production readiness is cheapest where the code is written: the agent that wrote a line still
has its file open. So when an implementation task reports, the readiness checks
(:mod:`aifp.scorecard.assess`) run on the task's worktree, and the findings on the lines the
task added or changed (anywhere in a file it created) go back to its agent, once, to fix in the
same attempt. Nothing else is asked: problems in code the task did not touch are not its own.
The role that sets up delivery also gets the project's missing delivery pieces (a CI workflow,
several server processes, migrations as a release step, health checks, compression).

No model is called to find the problems, and no new run is started to fix them: a build ends
in production shape instead of being repaired afterwards (:mod:`aifp.orchestrator.readiness`).
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from aifp.exports import rules
from aifp.scorecard import assess

# Roles that write the application's files; a reviewer changes none.
SELF_CHECK_ROLES = frozenset(
    {
        "backend_dev",
        "frontend_dev",
        "integrator",
        "database",
        "uiux",
        "devops",
        "debugging",
        "testing",
        "documentation",
    }
)
# The project's own checks a role is asked for, found or not in its lines, because setting them
# up is that role's work. The starter kit has them already, so for a kit project they pass.
ROLE_PROJECT_CHECKS: Mapping[str, frozenset[str]] = {
    "devops": frozenset(
        {"ci", "workers", "migrations", "healthchecks", "compression", "typecheck_build"}
    ),
    "testing": frozenset({"backend_tests", "api_tests", "frontend_tests"}),
    "documentation": frozenset({"readme", "env_example"}),
}
MAX_FINDINGS = 10
PLACES_PER_FINDING = 6
MAX_FILES = 4000
MAX_TOTAL_BYTES = 32 * 1024 * 1024
_STATUS = {"fail": "failing", "warn": "to improve"}
_RANK = {"fail": 0, "warn": 1}
_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


@dataclass(frozen=True, slots=True)
class Changed:
    """What a task did to one file: created it, or changed these lines (new-side numbers)."""

    created: bool
    lines: frozenset[int]


def parse_diff(diff: str) -> dict[str, Changed]:
    """The added or changed lines per file of ``git diff -U0`` output; a deleted file is left
    out (there is nothing left to fix in it)."""
    out: dict[str, Changed] = {}
    path: str | None = None
    created = False
    lines: set[int] = set()

    def keep() -> None:
        if path is not None:
            out[path] = Changed(created, frozenset(lines))

    for line in diff.splitlines():
        if line.startswith("diff --git "):
            keep()
            path, created, lines = None, False, set()
        elif line.startswith("new file mode"):
            created = True
        elif line.startswith("+++ "):
            target = line[4:].strip()
            path = None if target == "/dev/null" else target.removeprefix("b/")
        elif path is not None and (hunk := _HUNK.match(line)):
            start = int(hunk.group(1))
            count = int(hunk.group(2)) if hunk.group(2) is not None else 1
            lines.update(range(start, start + count))
    keep()
    return out


def read_tree(root: Path) -> dict[str, bytes]:
    """A worktree's files as the scorecard reads a commit: what an export would hold, within the
    size limits. Dependency, build and cache directories (``node_modules`` after an install) are
    never entered."""
    files: dict[str, bytes] = {}
    total = 0
    options = rules.Options()
    for folder, dirs, names in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in rules.OUTPUT_DIRS)
        for name in sorted(names):
            path = Path(folder) / name
            relative = path.relative_to(root).as_posix()
            if relative == ".git" or rules.exclusion(relative, options) is not None:
                continue
            size = path.stat().st_size
            if size > assess.MAX_FILE_BYTES or total + size > MAX_TOTAL_BYTES:
                continue
            files[relative] = path.read_bytes()
            total += size
            if len(files) >= MAX_FILES:
                return files
    return files


def _mine(evidence: Mapping[str, Any], changed: Mapping[str, Changed]) -> bool:
    entry = changed.get(str(evidence.get("file")))
    if entry is None:
        return False
    line = evidence.get("line")
    return entry.created or (isinstance(line, int) and line in entry.lines)


def task_findings(
    card: Mapping[str, Any], changed: Mapping[str, Changed], role: str
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """(area, check) for what the task can fix in its own work: each check that did not pass,
    narrowed to its evidence on the task's lines, and the project checks its role owns.
    Failures first, the heaviest first, at most :data:`MAX_FINDINGS`."""
    owned = ROLE_PROJECT_CHECKS.get(role, frozenset())
    found: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for area in card.get("areas") or []:
        for check in area.get("checks") or []:
            if check.get("status") not in _STATUS:
                continue
            evidence = [e for e in check.get("evidence") or [] if isinstance(e, dict)]
            mine = [e for e in evidence if _mine(e, changed)]
            if mine:
                found.append((area, {**check, "evidence": mine}))
            elif check.get("id") in owned:
                found.append((area, check))
    found.sort(key=lambda f: (_RANK[f[1]["status"]], -int(f[1].get("weight") or 0)))
    return found[:MAX_FINDINGS]


def _place(evidence: Mapping[str, Any]) -> str:
    line = evidence.get("line")
    return f"{evidence.get('file')}:{line}" if line else str(evidence.get("file"))


def message(findings: list[tuple[dict[str, Any], dict[str, Any]]]) -> str:
    """What the agent is told: each finding with its fix and where, then what to do."""
    lines = [
        "Before this task is done: the production-readiness checks found these problems in the "
        "code you wrote or changed. Fix each one now, then call task.report again with "
        "changed_files updated. You are asked once; a finding that is wrong for this code can "
        "stay, with the reason in your report's summary.",
        "",
    ]
    for number, (area, check) in enumerate(findings, start=1):
        evidence = [e for e in check.get("evidence") or [] if isinstance(e, dict)]
        where = [_place(e) for e in evidence[:PLACES_PER_FINDING]]
        lines.append(
            f"{number}. {area.get('label')}, {check.get('label')} "
            f"({_STATUS[check['status']]}): {check.get('detail')}"
        )
        if check.get("fix"):
            lines.append(f"   Fix: {check['fix']}")
        if where:
            more = len(evidence) - len(where)
            lines.append(
                f"   Where: {', '.join(where)}" + (f", and {more} more places" if more else "")
            )
    return "\n".join(lines)
