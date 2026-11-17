"""Path policy for agent tools (04 §8.3, 09 SC-11) and lease glob matching (08 §A7.2).

- Paths are workspace-relative POSIX strings: no absolute paths, drive letters, ``..`` or ``.``
  segments, backslashes, NUL or control characters, at most 1,024 bytes.
- ``resolve`` checks that ``realpath(worktree / path)`` stays inside ``realpath(worktree)``, so a
  symlink pointing outside is refused.
- Never writable by agents: ``.git/**``, ``.ai-factory/**``, ``.env`` and ``.env.*`` (except
  ``.env.example``), ``*.pem``, ``*.key``, ``id_rsa*`` at any depth.

Glob semantics for leases: ``**`` matches any number of segments (including none), ``*`` and
``?`` stay within one segment, ``[...]`` is a character class.
"""

from __future__ import annotations

import os
import re
from functools import lru_cache
from pathlib import Path, PurePosixPath

MAX_PATH_BYTES = 1024
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_DRIVE = re.compile(r"^[A-Za-z]:")


class PathPolicyError(ValueError):
    """A path an agent may not use; the message is safe to return to the model."""


def check_relative(path: str) -> str:
    """Validate and normalise a workspace-relative path (no I/O)."""
    if not path or len(path.encode("utf-8")) > MAX_PATH_BYTES:
        raise PathPolicyError("path must be 1 to 1024 bytes")
    if _CONTROL.search(path):
        raise PathPolicyError("path contains control characters")
    if "\\" in path:
        raise PathPolicyError("use forward slashes in paths")
    if path.startswith("/") or _DRIVE.match(path):
        raise PathPolicyError("paths are relative to the workspace root")
    parts = [p for p in path.split("/") if p != ""]
    if not parts or any(p in {".", ".."} for p in parts):
        raise PathPolicyError("'.' and '..' segments are not allowed")
    return "/".join(parts)


def is_secret(path: str) -> bool:
    """Files that may hold credentials: never read or written by agents."""
    name = path.rsplit("/", 1)[-1].lower()
    if name == ".env" or (name.startswith(".env.") and name != ".env.example"):
        return True
    return name.endswith((".pem", ".key")) or name.startswith("id_rsa")


def in_git_dir(path: str) -> bool:
    return any(part.lower() == ".git" for part in path.split("/"))


def is_protected(path: str) -> bool:
    """True for paths agents may never write (04 §8.3)."""
    first = path.split("/")[0].lower()
    return first == ".ai-factory" or in_git_dir(path) or is_secret(path)


def resolve(root: Path, path: str) -> Path:
    """The real filesystem path for ``path`` inside ``root``; refuses escapes via symlinks."""
    rel = check_relative(path)
    base = Path(os.path.realpath(root))
    target = Path(os.path.realpath(base / rel))
    if os.path.commonpath([str(target), str(base)]) != str(base):
        raise PathPolicyError("path leaves the workspace")
    return target


@lru_cache(maxsize=1024)
def _glob_regex(glob: str) -> re.Pattern[str]:
    out: list[str] = []
    i, n = 0, len(glob)
    while i < n:
        ch = glob[i]
        if glob.startswith("/**", i) and i + 3 == n:
            out.append("(?:/.*)?")  # 'dir/**' also covers 'dir' itself
            i += 3
        elif glob.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif glob.startswith("**", i):
            out.append(".*")
            i += 2
        elif ch == "*":
            out.append("[^/]*")
            i += 1
        elif ch == "?":
            out.append("[^/]")
            i += 1
        elif ch == "[":
            end = glob.find("]", i + 1)
            if end == -1:
                out.append(re.escape(ch))
                i += 1
            else:
                body = glob[i + 1 : end].replace("\\", "\\\\")
                out.append(f"[{'^' + body[1:] if body.startswith('!') else body}]")
                i = end + 1
        else:
            out.append(re.escape(ch))
            i += 1
    return re.compile("".join(out) + r"\Z")


def glob_matches(glob: str, path: str) -> bool:
    """Does ``path`` fall under the lease ``glob``? A literal directory covers its contents."""
    glob = glob.strip()
    while glob.startswith("./"):
        glob = glob[2:]
    glob = glob.rstrip("/")
    if _glob_regex(glob).match(path):
        return True
    return not any(c in glob for c in "*?[") and path.startswith(glob + "/")


# Files written for AI coding tools (09 SC-38, P5 E5.6): in an imported repository they are the
# repository author's instructions to other tools. Agents read them as data, never instructions.
INSTRUCTION_FILES = frozenset(
    {
        "AGENTS.md",
        "AGENT.md",
        "CLAUDE.md",
        "GEMINI.md",
        ".cursorrules",
        ".windsurfrules",
        ".clinerules",
        "copilot-instructions.md",
    }
)
INSTRUCTION_DIRS = (".cursor/rules/", ".windsurf/rules/", ".claude/", ".github/prompts/")


def is_instruction_file(path: str) -> bool:
    """Is ``path`` (relative, POSIX) a file written to instruct an AI coding tool?"""
    normal = path.replace("\\", "/").lstrip("/")
    while normal.startswith("./"):
        normal = normal[2:]
    name = normal.rsplit("/", 1)[-1]
    return (
        name in INSTRUCTION_FILES
        or name.endswith(".instructions.md")
        or any(f"/{d}" in f"/{normal}" for d in INSTRUCTION_DIRS)
    )


# Where a frontend lives when it is not the whole project (the adapters' detection and the
# sandbox's in-memory dependency directories both look there).
FRONTEND_DIRS = (".", "frontend", "web", "client", "ui")


def covered(path: str, globs: tuple[str, ...] | list[str]) -> bool:
    return any(glob_matches(g, path) for g in globs)


def posix(path: Path, root: Path) -> str:
    return PurePosixPath(Path(os.path.relpath(path, root)).as_posix()).as_posix()
