"""Read-only views of a project repository for the file endpoints (13 §2.15).

Everything here goes through git plumbing on stored objects (``ls-tree``, ``cat-file``,
``grep``, ``log``, ``diff``) with hooks, system and user configuration disabled by
``WorkspaceService``. Nothing is checked out, written or executed, and a path never reaches the
filesystem: it is only compared with paths git reports.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from uuid import UUID

from aifp.workspace.service import TreeFile, WorkspaceError, WorkspaceService

EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
MAX_ENTRIES = 5000
MAX_DEPTH = 5
MAX_CONTENT_BYTES = 2 * 1024 * 1024
MAX_RAW_BYTES = 50 * 1024 * 1024
MAX_HITS = 500
MAX_STATUS = 5000
_SHA = re.compile(r"^[0-9a-f]{40}$")
_TRAILER = re.compile(r"^(Task|Run|Attempt|Agent-Execution):\s*(\S+)\s*$", re.MULTILINE)
_SEP, _END = "\x1f", "\x1e"


class InvalidPathError(ValueError):
    """The requested path is not a clean repository-relative path."""


@dataclass(frozen=True, slots=True)
class Entry:
    path: str
    type: str  # "file" or "dir"
    size: int | None = None
    blob: str | None = None


@dataclass(frozen=True, slots=True)
class Listing:
    entries: list[Entry]
    truncated: bool
    found: bool  # False when ``path`` is neither a directory nor the root


@dataclass(frozen=True, slots=True)
class Hit:
    path: str
    line: int | None
    preview: str | None


@dataclass(frozen=True, slots=True)
class HistoryCommit:
    sha: str
    author_name: str
    message: str
    created_at: str
    task_id: str | None
    run_no: str | None
    agent_execution_id: str | None


@dataclass(frozen=True, slots=True)
class Change:
    path: str
    status: str  # added, modified or deleted


def clean_path(path: str | None) -> str:
    """A repository-relative POSIX path without ``.``/``..`` segments; ``""`` is the root."""
    raw = (path or "").strip()
    if not raw or raw in {".", "/"}:
        return ""
    if "\0" in raw or "\\" in raw or len(raw) > 1024 or raw.startswith("/"):
        raise InvalidPathError(raw)
    # The raw segments are checked: nothing is collapsed or resolved on the caller's behalf.
    parts = raw.rstrip("/").split("/")
    if any(part in {"", ".", "..", ".git"} for part in parts):
        raise InvalidPathError(raw)
    return "/".join(parts)


def is_sha(ref: str) -> bool:
    return bool(_SHA.fullmatch(ref))


def listing(tree: list[TreeFile], path: str, depth: int) -> Listing:
    """The directories and files under ``path``, ``depth`` levels deep, directories first."""
    prefix = f"{path}/" if path else ""
    base = len(PurePosixPath(path).parts) if path else 0
    dirs: set[str] = set()
    files: list[Entry] = []
    found = not path
    for item in tree:
        if not item.path.startswith(prefix):
            continue
        found = True
        parts = PurePosixPath(item.path).parts
        levels = len(parts) - base
        for level in range(1, min(levels - 1, depth) + 1):
            dirs.add("/".join(parts[: base + level]))
        if levels <= depth:
            files.append(Entry(item.path, "file", item.size, item.blob))
    entries = [Entry(d, "dir") for d in sorted(dirs)] + sorted(files, key=lambda e: e.path)
    entries.sort(key=lambda e: (PurePosixPath(e.path).parent.as_posix(), e.type != "dir", e.path))
    return Listing(entries[:MAX_ENTRIES], len(entries) > MAX_ENTRIES, found)


def find_file(tree: list[TreeFile], path: str) -> TreeFile | None:
    return next((item for item in tree if item.path == path), None)


def is_binary(data: bytes) -> bool:
    return b"\0" in data[:8192]


def search_paths(
    tree: list[TreeFile], query: str, prefix: str, limit: int
) -> tuple[list[Hit], bool]:
    needle = query.lower()
    start = f"{prefix}/" if prefix else ""
    hits = [
        Hit(item.path, None, None)
        for item in tree
        if item.path.startswith(start) and needle in item.path.lower()
    ]
    return hits[:limit], len(hits) > limit


async def search_text(
    workspace: WorkspaceService,
    org_id: UUID,
    project_id: UUID,
    commit: str,
    query: str,
    prefix: str,
    limit: int,
) -> tuple[list[Hit], bool]:
    """Fixed-string search in text files at ``commit`` (``git grep``); never a regex."""
    repo = workspace.repo_dir(org_id, project_id)
    args = [
        "grep", "--line-number", "-I", "--fixed-strings", "--ignore-case", "--full-name", "-z",
        f"--max-count={limit}", "-e", query, commit, "--", prefix or ".",
    ]  # fmt: skip
    code, out, err = await workspace.git(repo, *args, check=False)
    if code == 1:  # no match
        return [], False
    if code != 0:
        raise WorkspaceError("git grep failed", stderr=err[-2000:])
    hits: list[Hit] = []
    for line in out.split("\n"):
        # Each line is the commit and path, a NUL, the line number, a NUL, then the text.
        head, _, rest = line.partition("\0")
        number, _, text = rest.partition("\0")
        _, _, path = head.partition(":")
        if not path or not number.isdigit():
            continue
        hits.append(Hit(path, int(number), text.strip()[:300]))
        if len(hits) > limit:
            break
    return hits[:limit], len(hits) > limit


async def history(
    workspace: WorkspaceService,
    org_id: UUID,
    project_id: UUID,
    commit: str,
    *,
    path: str,
    limit: int,
) -> list[HistoryCommit]:
    """Commits reachable from ``commit``, newest first, with the agent trailers (08 §A15.2)."""
    repo = workspace.repo_dir(org_id, project_id)
    fmt = _SEP.join(["%H", "%an", "%s", "%cI", "%b"]) + _END
    args = ["log", f"--max-count={limit}", f"--format={fmt}", commit]
    if path:
        args += ["--", path]
    _, out, _ = await workspace.git(repo, *args)
    commits: list[HistoryCommit] = []
    for record in out.split(_END):
        fields = record.strip("\n").split(_SEP)
        if len(fields) != 5:
            continue
        sha, author, subject, when, body = fields
        trailers = dict(_TRAILER.findall(body))
        commits.append(
            HistoryCommit(
                sha=sha,
                author_name=author,
                message=subject,
                created_at=when,
                task_id=trailers.get("Task"),
                run_no=trailers.get("Run"),
                agent_execution_id=trailers.get("Agent-Execution"),
            )
        )
    return commits


async def changes(
    workspace: WorkspaceService, org_id: UUID, project_id: UUID, base: str, head: str
) -> list[Change]:
    """Files that differ between two commits (or the empty tree), without rename detection."""
    repo = workspace.repo_dir(org_id, project_id)
    out = await workspace.git_bytes(repo, "diff", "--name-status", "-z", "--no-renames", base, head)
    names = {"A": "added", "M": "modified", "D": "deleted", "T": "modified"}
    fields = [f.decode("utf-8", "replace") for f in out.split(b"\0") if f]
    return [
        Change(path, names.get(code[:1], "modified"))
        for code, path in zip(fields[0::2], fields[1::2], strict=False)
    ]


async def line_counts(
    workspace: WorkspaceService, org_id: UUID, project_id: UUID, base: str, head: str
) -> dict[str, tuple[int, int]]:
    """Added and removed lines per changed text file (``git diff --numstat``); binary files,
    which git reports without counts, are left out."""
    repo = workspace.repo_dir(org_id, project_id)
    out = await workspace.git_bytes(repo, "diff", "--numstat", "-z", "--no-renames", base, head)
    counts: dict[str, tuple[int, int]] = {}
    for record in out.split(b"\0"):
        added, _, rest = record.decode("utf-8", "replace").partition("\t")
        removed, _, path = rest.partition("\t")
        if path and added.isdigit() and removed.isdigit():
            counts[path] = (int(added), int(removed))
    return counts
