"""Analysing a commit of a project's repository (P5): the files the extractors read are taken
out of git (``ls-tree`` and ``cat-file``, no checkout and no worktree) into a temporary
directory, and :func:`aifp.analysis.extract.analyse` runs on it in a thread.

Only source text is written out, and nothing is executed. Files are chosen by name, outside
dependency and build directories, up to :data:`MAX_FILES` files and :data:`MAX_TOTAL_BYTES`;
what was left out is counted so the analysis can say it did not see everything.
"""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path, PurePosixPath
from typing import Any
from uuid import UUID

from aifp.analysis.extract import analyse
from aifp.analysis.source import MAX_FILE_BYTES, SKIPPED_DIRS
from aifp.workspace.service import TreeFile, WorkspaceService

SUFFIXES = (".php", ".cs", ".csproj")
NAMES = frozenset({"composer.json", ".env.example", "appsettings.json", "artisan"})
MAX_FILES = 20_000
MAX_TOTAL_BYTES = 64 * 1024 * 1024
BATCH = 500


def wanted(path: str, size: int) -> bool:
    pure = PurePosixPath(path)
    if pure.is_absolute() or ".." in pure.parts:
        return False
    if any(part in SKIPPED_DIRS for part in pure.parts[:-1]):
        return False
    return size <= MAX_FILE_BYTES and (pure.name in NAMES or pure.name.endswith(SUFFIXES))


async def materialize(
    workspace: WorkspaceService, org: UUID, project: UUID, commit: str, target: Path
) -> dict[str, int]:
    """Write the commit's analysable files under ``target``; returns what was written and what
    was left out by the limits."""
    tree = await workspace.tree(org, project, commit)
    chosen: list[TreeFile] = []
    total = 0
    left_out = 0
    for item in tree:
        if not wanted(item.path, item.size):
            continue
        if len(chosen) >= MAX_FILES or total + item.size > MAX_TOTAL_BYTES:
            left_out += 1
            continue
        total += item.size
        chosen.append(item)
    for start in range(0, len(chosen), BATCH):
        batch = chosen[start : start + BATCH]
        blobs = await workspace.read_blobs(org, project, [item.blob for item in batch])

        def write(items: list[TreeFile] = batch, contents: dict[str, bytes] = blobs) -> None:
            for item in items:
                data = contents.get(item.blob)
                if data is None:
                    continue
                path = target.joinpath(*PurePosixPath(item.path).parts)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)

        await asyncio.to_thread(write)
    return {"files": len(chosen), "bytes": total, "left_out": left_out}


async def analyse_commit(
    workspace: WorkspaceService, org: UUID, project: UUID, commit: str
) -> dict[str, Any]:
    """``analyse()`` of the commit, with ``files`` (what was read)."""
    with tempfile.TemporaryDirectory(prefix="aifp-analysis-") as tmp:
        root = Path(tmp)
        files = await materialize(workspace, org, project, commit, root)
        result = await asyncio.to_thread(analyse, root)
    return {**result, "files": files}
