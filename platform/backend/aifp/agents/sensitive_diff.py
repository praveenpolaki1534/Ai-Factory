"""A task's diff, read for the changes that need an approval before they land (G-14).

The detectors are pure (:mod:`aifp.orchestrator.sensitive`); this module gives them the files:
for every migration and manifest the attempt changed, its text at the attempt commit, at the
attempt's base and, for a manifest, at the project's last validated version. Read with
``git show`` from the attempt's worktree, so nothing is executed and only committed content is
judged. A file larger than :data:`MAX_BYTES` is not a hand-written migration or manifest and is
skipped.
"""

from __future__ import annotations

from typing import Any

from aifp.orchestrator import sensitive
from aifp.orchestrator.approvals import SensitiveContext
from aifp.workspace.service import WorkspaceService, Worktree

MAX_BYTES = 512_000


async def _show(workspace: WorkspaceService, worktree: Worktree, ref: str, path: str) -> str | None:
    """The file at ``ref``, or ``None`` when it is not there (or is not text of a sane size)."""
    code, out, _ = await workspace.git(worktree.path, "show", f"{ref}:{path}", check=False)
    if code != 0 or len(out) > MAX_BYTES:
        return None
    return out


async def changed_paths(workspace: WorkspaceService, worktree: Worktree, commit: str) -> list[str]:
    """Files added or modified between the attempt's base and ``commit`` (deletions drop no
    data and upgrade nothing)."""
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
    return [line.strip() for line in out.splitlines() if line.strip()]


async def findings(
    workspace: WorkspaceService,
    worktree: Worktree,
    commit: str,
    context: SensitiveContext,
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """``(migrations, upgrades)`` in the attempt's diff, as the approvals' payloads:
    ``[{migration, operations: [...]}]`` and ``[{ecosystem, name, from, to}]``. Migrations are
    read only when the project has an earlier validated version, manifests only when the run
    asks about upgrades."""
    migrations: list[dict[str, Any]] = []
    upgrades: list[sensitive.Change] = []
    for path in await changed_paths(workspace, worktree, commit):
        if context.validated_commit is not None and sensitive.is_migration(path):
            text = await _show(workspace, worktree, commit, path)
            if text is None:
                continue
            before = await _show(workspace, worktree, worktree.base_commit, path)
            operations = sensitive.destructive_operations(path, text, before)
            if operations:
                migrations.append(
                    {"migration": path, "operations": [o.as_dict() for o in operations]}
                )
        elif context.asks_upgrades and sensitive.ecosystem_of(path) is not None:
            text = await _show(workspace, worktree, commit, path)
            before = await _show(workspace, worktree, worktree.base_commit, path)
            if text is None or before is None:
                continue  # a new manifest upgrades nothing
            earlier = (
                await _show(workspace, worktree, context.validated_commit, path)
                if context.validated_commit is not None
                else None
            )
            upgrades += sensitive.dependency_changes(path, text, before, earlier)
    return migrations, [change.as_dict() for change in sorted(set(upgrades))]
