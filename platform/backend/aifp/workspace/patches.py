"""Structured diffs (13 §2.15) from ``git diff`` text. Pure: no git, no I/O.

``parse`` turns ``git diff --no-color`` output into files with their status (``added``,
``deleted``, ``renamed``, ``modified``), counts and hunks. Input that was cut off (a stored diff is
at most 64 KiB) parses up to where it ends, and ``truncated`` says so. At most ``max_files`` files
are returned; ``path`` keeps one file (either side of a rename).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

MAX_FILES = 300
FileStatus = Literal["added", "deleted", "renamed", "modified"]
HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


@dataclass
class Line:
    op: Literal["+", "-", " "]
    text: str


@dataclass
class Hunk:
    old_start: int
    old_lines: int
    new_start: int
    new_lines: int
    lines: list[Line] = field(default_factory=list)


@dataclass
class FileDiff:
    path: str
    status: FileStatus = "modified"
    old_path: str | None = None
    additions: int = 0
    deletions: int = 0
    binary: bool = False
    hunks: list[Hunk] = field(default_factory=list)


@dataclass
class Diff:
    files: list[FileDiff]
    files_changed: int
    insertions: int
    deletions: int
    truncated: bool


def _unquote(raw: str) -> str:
    """git quotes paths with unusual bytes as C strings with octal escapes."""
    if not (raw.startswith('"') and raw.endswith('"')):
        return raw
    body = raw[1:-1]
    out = bytearray()
    i = 0
    escapes = {"n": 10, "t": 9, '"': 34, "\\": 92, "a": 7, "b": 8, "f": 12, "r": 13, "v": 11}
    while i < len(body):
        char = body[i]
        if char == "\\" and i + 1 < len(body):
            nxt = body[i + 1]
            octal = body[i + 1 : i + 4]
            if len(octal) == 3 and all(c in "01234567" for c in octal):
                out.append(int(octal, 8))
                i += 4
                continue
            out.append(escapes.get(nxt, ord(nxt)))
            i += 2
            continue
        out.extend(char.encode("utf-8"))
        i += 1
    return out.decode("utf-8", errors="replace")


def _side(raw: str, prefix: str) -> str | None:
    path = _unquote(raw.strip())
    if path == "/dev/null":
        return None
    return path[len(prefix) :] if path.startswith(prefix) else path


def _header_paths(line: str) -> tuple[str, str]:
    """``diff --git a/x b/x``: split on the `` b/`` that starts the second path."""
    rest = line[len("diff --git ") :]
    if rest.startswith('"'):
        end = rest.index('"', 1) + 1
        return _side(rest[:end], "a/") or "", _side(rest[end:], "b/") or ""
    middle = rest.find(" b/")
    if middle < 0:
        return rest, rest
    return _side(rest[:middle], "a/") or "", _side(rest[middle + 1 :], "b/") or ""


def parse(
    text: str, *, max_files: int = MAX_FILES, path: str | None = None, cut: bool = False
) -> Diff:
    """``cut``: the text was cut off where it was stored (the last file may be partial)."""
    files: list[FileDiff] = []
    current: FileDiff | None = None
    hunk: Hunk | None = None
    for line in text.splitlines():
        if line.startswith("diff --git "):
            old, new = _header_paths(line)
            current = FileDiff(path=new or old, old_path=old if old != new else None)
            files.append(current)
            hunk = None
            continue
        if current is None:
            continue
        if hunk is None:
            if line.startswith("new file mode"):
                current.status = "added"
            elif line.startswith("deleted file mode"):
                current.status = "deleted"
            elif line.startswith("rename from "):
                current.status, current.old_path = "renamed", _unquote(line[12:])
            elif line.startswith("rename to "):
                current.path = _unquote(line[10:])
            elif line.startswith("Binary files ") or line == "GIT binary patch":
                current.binary = True
            elif line.startswith("--- "):
                old_side = _side(line[4:], "a/")
                if old_side is None:
                    current.status = "added"
            elif line.startswith("+++ "):
                new_side = _side(line[4:], "b/")
                if new_side is None:
                    current.status = "deleted"
                else:
                    current.path = new_side
        match = HUNK.match(line)
        if match:
            hunk = Hunk(
                int(match[1]),
                int(match[2]) if match[2] is not None else 1,
                int(match[3]),
                int(match[4]) if match[4] is not None else 1,
            )
            current.hunks.append(hunk)
            continue
        if hunk is None or not line or line[0] not in "+- ":
            continue  # "\ No newline at end of file" and anything unexpected
        op = line[0]
        hunk.lines.append(Line(op, line[1:]))  # type: ignore[arg-type]
        if op == "+":
            current.additions += 1
        elif op == "-":
            current.deletions += 1
    for f in files:
        if f.status == "modified" and f.old_path is not None and f.old_path != f.path:
            f.status = "renamed"
        if f.status != "renamed":
            f.old_path = None  # only a rename has an old path (13 §2.15)
    if path is not None:
        files = [f for f in files if path in {f.path, f.old_path}]
    over = len(files) > max_files
    kept = files[:max_files]
    return Diff(
        files=kept,
        files_changed=len(files),
        insertions=sum(f.additions for f in files),
        deletions=sum(f.deletions for f in files),
        truncated=over or cut,
    )
