"""The ``.ai-factory/`` workspace projection (14 §10, ADR-015, E3.12).

The database is authoritative; these files are deterministic renderings of project memory and the
run plan, in the formats of the ``ai-factory`` CLI skills, so an exported project can be continued
with ``/aif-implement`` and the other ``/aif-*`` skills:

- ``DESCRIPTION.md`` from ``project_summary`` memory, or the project row when there is none yet
  (the ``/aif`` layout: title, Overview, Tech Stack);
- ``ARCHITECTURE.md`` from ``architecture_summary`` memory, when the architect has written one;
- ``RULES.md`` from ``convention`` memory (the ``/aif-rules`` layout);
- ``decisions.md`` from ``decision`` memory (a platform file the CLI ignores, 14 §9.1);
- ``plans/<run_no>-<slug>.md``: the run plan in the CLI full-plan format, with the request
  verbatim under ``## Original Request``, tasks with ``(depends on …)`` and checkboxes from the
  task status.

Rendering is pure: the same input yields byte-identical files, so a re-projection with nothing new
makes no commit (14 §10.3). Nothing here reads the clock, the database or the filesystem.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Any

PROJECTION_DIR = ".ai-factory"
COMMIT_MESSAGE = "chore(ai-factory): update project context"
# The documents the platform generates beside the projection (G-17,
# :mod:`aifp.exports.appdocs`): written at a run's final checkpoint by
# :meth:`aifp.workspace.service.WorkspaceService.commit_generated`, which writes nothing else.
GENERATED_DOCS = ("docs/API.md", "docs/DATA_MODEL.md", "docs/RELEASE_NOTES.md")
GENERATED_PATHS = frozenset(GENERATED_DOCS)
DOCS_COMMIT_MESSAGE = "docs(ai-factory): update generated documentation"
DONE = frozenset({"completed", "skipped"})


@dataclass(frozen=True, slots=True)
class PlanTask:
    key: str
    title: str
    status: str
    depends_on: tuple[str, ...] = ()
    role: str = ""
    gates: tuple[str, ...] = ()
    inserted: bool = False  # added during the run (debugging, integration), not by the planner


@dataclass(frozen=True, slots=True)
class ProjectionInput:
    project_name: str
    run_no: int
    created: date
    project_description: str | None = None
    tech_stack: Mapping[str, Any] = field(default_factory=dict)
    project_summary: str | None = None
    architecture_summary: str | None = None
    conventions: tuple[tuple[str, str], ...] = ()  # (scope_key, content), sorted by scope
    decisions: tuple[tuple[str, str], ...] = ()  # (D-NNNN, content), sorted by id
    original_request: str | None = None
    tasks: tuple[PlanTask, ...] = ()


def slugify(text: str, *, words: int = 6, limit: int = 40) -> str:
    parts = re.findall(r"[a-z0-9]+", text.lower())[:words]
    slug = "-".join(parts)[:limit].strip("-")
    return slug or "plan"


def _md(text: str) -> str:
    """Normalise to LF line endings and exactly one trailing newline."""
    return text.replace("\r\n", "\n").replace("\r", "\n").strip("\n") + "\n"


def _titled(content: str, title: str) -> str:
    body = _md(content)
    return body if body.startswith("# ") else f"# {title}\n\n{body}"


def _label(key: str) -> str:
    return key.replace("_", " ").replace("-", " ").strip().capitalize()


def description(inp: ProjectionInput) -> str:
    if inp.project_summary and inp.project_summary.strip():
        return _titled(inp.project_summary, inp.project_name)
    overview = (inp.project_description or inp.original_request or "").strip()
    lines = [f"# {inp.project_name}", "", "## Overview", overview or "Not described yet."]
    stack = [
        f"- **{_label(k)}:** {v}"
        for k, v in sorted(inp.tech_stack.items())
        if isinstance(v, str | int | float) and not isinstance(v, bool) and str(v).strip()
    ]
    if stack:
        lines += ["", "## Tech Stack", *stack]
    return _md("\n".join(lines))


def rules(inp: ProjectionInput) -> str:
    lines = [
        "# Project Rules",
        "",
        "> Short, actionable rules and conventions for this project. "
        "Loaded automatically by /aif-implement.",
        "",
        "## Rules",
    ]
    for scope, content in inp.conventions:
        body = content.strip()
        if scope not in {"", "project"}:
            lines += ["", f"### {scope}"]
        lines += ["", body]
    return _md("\n".join(lines))


def _record(content: str) -> dict[str, Any] | None:
    try:
        value = json.loads(content)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def decisions(inp: ProjectionInput) -> str:
    lines = [
        "# Decisions",
        "",
        "> Decisions and assumptions recorded while building this project (ADR-lite).",
    ]
    for scope, content in inp.decisions:
        record = _record(content)
        if record is None:
            lines += ["", f"## {scope}", "", content.strip()]
            continue
        lines += ["", f"## {scope}: {record.get('title', '')}", ""]
        lines.append(f"- Status: {record.get('status', 'accepted')}")
        lines.append(f"- Decision: {record.get('decision', '')}")
        if record.get("context"):
            lines.append(f"- Context: {record['context']}")
        origin = f"{record.get('proposed_by', '')}"
        if record.get("task"):
            origin += f" (task {record['task']}, run {record.get('run_no', '?')})"
        lines.append(f"- Proposed by: {origin}")
        for label, key in (
            ("Supersedes", "supersedes"),
            ("Superseded by", "superseded_by"),
            ("Conflicts with", "conflicts_with"),
        ):
            if record.get(key):
                lines.append(f"- {label}: {record[key]}")
        if record.get("assumption"):
            lines.append("- Assumption: yes")
    return _md("\n".join(lines))


def _phases(tasks: tuple[PlanTask, ...]) -> list[list[PlanTask]]:
    """Planned tasks by dependency depth (phase 1 = no dependencies), then inserted tasks."""
    planned = [t for t in tasks if not t.inserted]
    by_key = {t.key: t for t in planned}
    depth: dict[str, int] = {}

    def level(task: PlanTask, seen: frozenset[str]) -> int:
        if task.key in depth:
            return depth[task.key]
        deps = [d for d in task.depends_on if d in by_key and d not in seen]  # plans are acyclic
        value = 1 + max((level(by_key[d], seen | {task.key}) for d in deps), default=0)
        depth[task.key] = value
        return value

    for task in planned:
        level(task, frozenset())
    phases: list[list[PlanTask]] = [[] for _ in range(max(depth.values(), default=0))]
    for task in planned:
        phases[depth[task.key] - 1].append(task)
    inserted = [t for t in tasks if t.inserted]
    if inserted:
        phases.append(inserted)
    return [p for p in phases if p]


def plan_path(inp: ProjectionInput) -> str:
    return f"{PROJECTION_DIR}/plans/{inp.run_no}-{slugify(inp.original_request or 'plan')}.md"


def plan(inp: ProjectionInput) -> str:
    testing = any(t.role == "testing" or "unit_tests" in t.gates for t in inp.tasks)
    lines = [
        f"# Implementation Plan: {inp.project_name}, run {inp.run_no}",
        "",
        f"Branch: aif/run/{inp.run_no}",
        f"Created: {inp.created.isoformat()}",
    ]
    request = (inp.original_request or "").strip()
    if request:
        lines += ["", "## Original Request", request]
    lines += [
        "",
        "## Settings",
        f"- Testing: {'yes' if testing else 'no'}",
        "- Logging: standard",
        "- Docs: no",
        "- Commit strategy: incremental",
        "",
        "## Tasks",
    ]
    phases = _phases(inp.tasks)
    numbers = {t.key: n for n, t in enumerate((t for p in phases for t in p), start=1)}
    for index, phase in enumerate(phases, start=1):
        heading = f"### Phase {index}"
        if phase[0].inserted:
            heading += ": Fixes from checkpoint validation"
        lines += ["", heading]
        for task in phase:
            box = "x" if task.status in DONE else " "
            deps = [str(numbers[d]) for d in task.depends_on if d in numbers]
            suffix = f" (depends on {', '.join(deps)})" if deps else ""
            if task.status == "skipped":
                suffix += " (skipped)"
            title = " ".join(task.title.split())
            lines.append(f"- [{box}] Task {numbers[task.key]}: {title}{suffix}")
    return _md("\n".join(lines))


def render(inp: ProjectionInput) -> dict[str, bytes]:
    """Every projected file, keyed by workspace-relative path, as UTF-8 bytes with LF endings."""
    files = {f"{PROJECTION_DIR}/DESCRIPTION.md": description(inp)}
    if inp.architecture_summary and inp.architecture_summary.strip():
        files[f"{PROJECTION_DIR}/ARCHITECTURE.md"] = _titled(
            inp.architecture_summary, "Architecture"
        )
    if any(content.strip() for _, content in inp.conventions):
        files[f"{PROJECTION_DIR}/RULES.md"] = rules(inp)
    if inp.decisions:
        files[f"{PROJECTION_DIR}/decisions.md"] = decisions(inp)
    if inp.tasks:
        files[plan_path(inp)] = plan(inp)
    return {path: text.encode("utf-8") for path, text in sorted(files.items())}
