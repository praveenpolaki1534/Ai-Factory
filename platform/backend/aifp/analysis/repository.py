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
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from typing import Any
from uuid import UUID

from aifp.analysis import reports
from aifp.analysis.extract import analyse
from aifp.analysis.source import MAX_FILE_BYTES, SKIPPED_DIRS
from aifp.security.injection_scan import scan_text
from aifp.workspace.paths import is_instruction_file
from aifp.workspace.service import TreeFile, WorkspaceService

# What the extractors and the reports read: the source of every stack the analysers know, its
# templates, schema scripts and settings, and the manifests and lockfiles of its dependencies.
SUFFIXES = (
    ".php", ".cs", ".csproj", ".cshtml", ".sln",  # Laravel, ASP.NET Core
    ".js", ".cjs", ".mjs", ".ts", ".tsx", ".jsx", ".ejs",  # Node
    ".py", ".html", ".jinja", ".jinja2",  # Flask (Jinja templates)
    ".java", ".kt", ".kts", ".gradle",  # Spring Boot
    ".sql", ".yml", ".yaml", ".properties", ".toml", ".ini", ".cfg", ".pem", ".key",
    ".md", ".txt", ".rst",  # documentation: read as data, scanned for injected text
)  # fmt: skip
NAMES = frozenset(
    {
        "composer.json", "composer.lock", ".env", ".env.example", ".env.sample", ".flaskenv",
        "appsettings.json", "packages.lock.json", "artisan", "package.json",
        "package-lock.json", "npm-shrinkwrap.json", "yarn.lock", "pnpm-lock.yaml",
        "tsconfig.json", "requirements.txt", "requirements-dev.txt", "Pipfile", "Pipfile.lock",
        "pyproject.toml", "poetry.lock", "uv.lock", "setup.py", "pom.xml", "Dockerfile",
        ".editorconfig", ".eslintrc", ".eslintrc.json", ".eslintrc.js", "eslint.config.js",
        "eslint.config.mjs", ".prettierrc", ".prettierrc.json", "phpstan.neon",
        "phpstan.neon.dist", "pint.json", "phpunit.xml", "phpunit.xml.dist", "mypy.ini",
        "ruff.toml", ".ruff.toml", "checkstyle.xml", "Directory.Build.props",
        "jest.config.js", "vitest.config.ts", "pytest.ini", "tox.ini",
    }
)  # fmt: skip
MAX_FILES = 20_000
MAX_TOTAL_BYTES = 64 * 1024 * 1024
BATCH = 500
MAX_INSTRUCTION_FILES = 50
MAX_INSTRUCTION_BYTES = 256 * 1024


def wanted(path: str, size: int) -> bool:
    pure = PurePosixPath(path)
    if pure.is_absolute() or ".." in pure.parts:
        return False
    if any(part in SKIPPED_DIRS for part in pure.parts[:-1]):
        return False
    return size <= MAX_FILE_BYTES and (pure.name in NAMES or pure.name.endswith(SUFFIXES))


async def materialize(
    workspace: WorkspaceService,
    org: UUID,
    project: UUID,
    commit: str,
    target: Path,
    want: Callable[[str, int], bool] = wanted,
    tree: list[TreeFile] | None = None,
) -> dict[str, int]:
    """Write the commit's analysable files under ``target``; returns what was written and what
    was left out by the limits. ``want`` chooses the files (the AppModel extractors' by
    default); ``tree`` saves a second listing when the caller has one."""
    if tree is None:
        tree = await workspace.tree(org, project, commit)
    chosen: list[TreeFile] = []
    total = 0
    left_out = 0
    for item in tree:
        if not want(item.path, item.size):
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


async def instruction_files(
    workspace: WorkspaceService, org: UUID, project: UUID, commit: str
) -> list[dict[str, Any]]:
    """Files in the commit written to instruct AI coding tools (AGENTS.md, CLAUDE.md,
    .cursorrules, ...), each with the injection scanner's verdict (09 SC-38, P5 E5.6). The
    platform's agents read them as data only; this says which exist and what they try to do."""
    tree = await workspace.tree(org, project, commit)
    found = [t for t in tree if is_instruction_file(t.path)][:MAX_INSTRUCTION_FILES]
    readable = [t for t in found if t.size <= MAX_INSTRUCTION_BYTES]
    blobs = await workspace.read_blobs(org, project, [t.blob for t in readable])
    listed: list[dict[str, Any]] = []
    for item in found:
        data = blobs.get(item.blob)
        if data is None:
            listed.append({"path": item.path, "verdict": "not_scanned", "findings": []})
            continue
        scan = scan_text(data.decode("utf-8", errors="replace"), source_kind="repository")
        listed.append(
            {
                "path": item.path,
                "verdict": scan.verdict,
                "findings": [f"{f.severity.lower()}: {f.description} (line {f.line})"
                             for f in scan.findings[:10]],
            }
        )  # fmt: skip
    return listed


async def analyse_commit(
    workspace: WorkspaceService, org: UUID, project: UUID, commit: str
) -> dict[str, Any]:
    """``analyse()`` of the commit, with ``files`` (what was read) and, when a stack was
    read into an AppModel, the analysis reports of 15 §15 that need no model (``reports``)."""
    instructions = await instruction_files(workspace, org, project, commit)
    with tempfile.TemporaryDirectory(prefix="aifp-analysis-") as tmp:
        root = Path(tmp)
        files = await materialize(workspace, org, project, commit, root)
        result = await asyncio.to_thread(analyse, root)
        built = (
            await asyncio.to_thread(reports.build, root, result, instructions)
            if result.get("app_model") is not None
            else {}
        )
    return {**result, "files": files, "instruction_files": instructions, "reports": built}
