"""The dependencies a task adds, checked when it reports (gap analysis G-20).

Agents cannot install anything: the platform installs from the manifests they write. This is
the check on those manifests, with the attempt's base as the reference
(:mod:`aifp.adapters.manifests`):

- :func:`refused`: among the files the attempt changed, the npm and pip manifest entries it
  added that do not come from the package registry (a URL, a git reference, a local path,
  another index), and the ``deps_requested`` of its report that name such a source or an
  impossible name. The report is handed back with them, like a wrong ``changed_files``, so
  nothing lands that the platform would then install from outside the registry.
- :func:`new_dependencies`: the packages the attempt's manifests name that the base did not.
  The executor stores them in the task's result (``new_dependencies``) when it lands, which is
  where a release report reads what a build brought in.

The files are read from the worktree (the attempt's work, committed or not) and from ``git show``
at the base commit; nothing is executed.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from aifp.adapters import manifests
from aifp.workspace.service import WorkspaceService, Worktree

MAX_BYTES = 2 * 1024 * 1024


def _read(path: Path) -> str | None:
    try:
        if not path.is_file() or path.stat().st_size > MAX_BYTES:
            return None
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


async def base_text(workspace: WorkspaceService, worktree: Worktree, path: str) -> str | None:
    """``path`` as it was at the attempt's base commit; None when it was not there."""
    code, out, _ = await workspace.git(
        worktree.path, "show", f"{worktree.base_commit}:{path}", check=False
    )
    return out if code == 0 else None


async def refused(
    workspace: WorkspaceService,
    worktree: Worktree,
    changed: list[str],
    report: dict[str, Any],
) -> list[manifests.Refusal]:
    """What the report's dependencies must not contain: see the module docstring."""
    found: list[manifests.Refusal] = []
    for path in changed:
        if not manifests.checks_sources(path):
            continue
        text = await asyncio.to_thread(_read, worktree.path / path)
        if text is None:
            continue
        found += manifests.refused_sources(path, text, await base_text(workspace, worktree, path))
    for request in report.get("deps_requested") or []:
        if not isinstance(request, dict):
            continue
        name, spec = str(request.get("name") or ""), str(request.get("version_spec") or "")
        reason = manifests.refused_request(str(request.get("ecosystem") or ""), name, spec)
        if reason is not None:
            found.append(manifests.Refusal("task.report deps_requested", name[:200], reason))
    return sorted(set(found))


async def new_dependencies(
    workspace: WorkspaceService, worktree: Worktree, commit: str
) -> list[dict[str, str]]:
    """``[{ecosystem, name, version, manifest}]``: the packages the manifests at ``commit`` name
    that the attempt's base did not."""
    _, out, _ = await workspace.git(
        worktree.path,
        "diff",
        "--name-only",
        "--no-renames",
        "--diff-filter=AM",
        worktree.base_commit,
        commit,
        check=False,
    )
    found: list[dict[str, str]] = []
    for path in (line.strip() for line in out.splitlines()):
        if not path or manifests.ecosystem_of(path) is None:
            continue
        code, text, _ = await workspace.git(worktree.path, "show", f"{commit}:{path}", check=False)
        if code != 0 or len(text) > MAX_BYTES:
            continue
        before = await base_text(workspace, worktree, path)
        found += [
            {**package, "manifest": path} for package in manifests.new_packages(path, text, before)
        ]
    return found[:500]


def message(refusals: list[manifests.Refusal]) -> str:
    """What the agent is told about the entries its report was handed back for."""
    return manifests.message(refusals)
