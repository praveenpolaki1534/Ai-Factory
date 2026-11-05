"""Bounded file operations on a worktree (04 §8.3-8.4, 07 §8).

- ``read``: UTF-8 text by line range, capped at 32 KiB with an explicit ``next_range``; binary
  files return metadata only. The content hash is what ``fs.apply_patch`` expects back.
- ``write_new``: only for paths that do not exist (never through a symlink); ≤ 512 KiB, text.
- ``apply_patch`` (07 §8.2): optimistic ``expected_sha256``; each ``search`` must match exactly
  once (or exactly ``occurrence`` times); a unique match ignoring trailing whitespace and line
  endings is accepted and flagged ``normalized_match``; otherwise the three closest regions are
  returned. Replacing a whole file over 200 lines needs ``rewrite_reason``. Python and JSON files
  must still parse after the edit when they parsed before (tree-sitter for other languages later).
- Writes are atomic per file (temporary file + replace).

Errors are :class:`FileOpError` with a stable ``code`` the tool gateway returns to the model.
"""

from __future__ import annotations

import ast
import difflib
import hashlib
import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from aifp.workspace.paths import PathPolicyError, posix, resolve

READ_MAX_BYTES = 32 * 1024
WRITE_MAX_BYTES = 512 * 1024
SEARCH_MAX_MATCHES = 200
SEARCH_MAX_BYTES = 16 * 1024
SEARCH_FILE_MAX_BYTES = 1024 * 1024
LIST_MAX_ENTRIES = 500
WHOLE_FILE_FREE_LINES = 200
SKIP_DIRS = {".git", "node_modules", ".venv", "__pycache__"}


@dataclass
class FileOpError(Exception):
    code: str
    message: str
    details: dict[str, Any] = field(default_factory=dict)

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _decode(data: bytes) -> str | None:
    if b"\x00" in data[:8192]:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _existing_file(root: Path, path: str) -> Path:
    target = resolve(root, path)
    if not target.exists():
        raise FileOpError("not_found", f"{path} does not exist")
    if not target.is_file():
        raise FileOpError("not_a_file", f"{path} is not a file")
    return target


def _atomic_write(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".aifp-")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        Path(tmp).replace(target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def read(
    root: Path, path: str, start_line: int | None = None, end_line: int | None = None
) -> dict[str, Any]:
    target = _existing_file(root, path)
    data = target.read_bytes()
    text = _decode(data)
    if text is None:
        return {"path": path, "binary": True, "size_bytes": len(data), "sha256": sha256_hex(data)}
    lines = text.splitlines(keepends=True)
    first = max(1, start_line or 1)
    last = min(len(lines), end_line or len(lines))
    chunk: list[str] = []
    size = 0
    shown_last = first - 1
    for number in range(first, last + 1):
        line = lines[number - 1]
        size += len(line.encode("utf-8"))
        if size > READ_MAX_BYTES and chunk:
            break
        chunk.append(line)
        shown_last = number
    result: dict[str, Any] = {
        "path": path,
        "sha256": sha256_hex(data),
        "total_lines": len(lines),
        "start_line": first,
        "end_line": shown_last,
        "content": "".join(chunk),
    }
    if shown_last < len(lines) and (end_line is None or shown_last < end_line):
        result["next_range"] = [shown_last + 1, min(len(lines), end_line or len(lines))]
        result["truncated"] = f"[truncated: read lines {shown_last + 1}+ with start_line]"
    return result


def list_dir(root: Path, path: str = ".", *, recursive: bool = False) -> dict[str, Any]:
    base = Path(os.path.realpath(root)) if path in {".", ""} else resolve(root, path)
    if not base.is_dir():
        raise FileOpError("not_found", f"{path} is not a directory")
    entries: list[dict[str, Any]] = []
    total = 0
    walker = base.rglob("*") if recursive else base.iterdir()
    for entry in sorted(walker, key=lambda p: p.as_posix()):
        rel = posix(entry, Path(os.path.realpath(root)))
        if any(part in SKIP_DIRS for part in rel.split("/")):
            continue
        total += 1
        if len(entries) < LIST_MAX_ENTRIES:
            kind = "dir" if entry.is_dir() else "file"
            item: dict[str, Any] = {"path": rel, "type": kind}
            if kind == "file":
                item["size_bytes"] = entry.stat().st_size
            entries.append(item)
    out: dict[str, Any] = {"path": path, "entries": entries, "total": total}
    if total > len(entries):
        out["truncated"] = f"[truncated: {total - len(entries)} more entries; list a subdirectory]"
    return out


def search(
    root: Path, query: str, *, path_prefix: str = "", ignore_case: bool = False
) -> dict[str, Any]:
    """Literal search across text files, bounded by matches and bytes (04 §8.4)."""
    if not query:
        raise FileOpError("invalid_query", "query must not be empty")
    base = Path(os.path.realpath(root))
    start = resolve(root, path_prefix) if path_prefix else base
    needle = query.lower() if ignore_case else query
    matches: list[dict[str, Any]] = []
    total = 0
    size = 0
    candidates = (
        [start] if start.is_file() else sorted(start.rglob("*"), key=lambda p: p.as_posix())
    )
    for file in candidates:
        rel = posix(file, base)
        if not file.is_file() or any(part in SKIP_DIRS for part in rel.split("/")):
            continue
        if file.stat().st_size > SEARCH_FILE_MAX_BYTES:
            continue
        text = _decode(file.read_bytes())
        if text is None:
            continue
        for number, line in enumerate(text.splitlines(), start=1):
            haystack = line.lower() if ignore_case else line
            if needle in haystack:
                total += 1
                excerpt = line.strip()[:240]
                size += len(excerpt) + len(rel) + 16
                if len(matches) < SEARCH_MAX_MATCHES and size <= SEARCH_MAX_BYTES:
                    matches.append({"path": rel, "line": number, "text": excerpt})
    out: dict[str, Any] = {"query": query, "matches": matches, "total": total}
    if total > len(matches):
        out["truncated"] = f"[truncated: {total - len(matches)} more matches; narrow path or query]"
    return out


def _check_text(content: str) -> bytes:
    data = content.encode("utf-8")
    if len(data) > WRITE_MAX_BYTES:
        raise FileOpError("too_large", f"files are limited to {WRITE_MAX_BYTES // 1024} KiB")
    if "\x00" in content:
        raise FileOpError("binary", "binary content cannot be written")
    return data


def write_new(root: Path, path: str, content: str) -> dict[str, Any]:
    target = resolve(root, path)
    if target.exists() or os.path.lexists(Path(root) / path):
        raise FileOpError("exists", f"{path} exists; change it with fs.apply_patch")
    data = _check_text(content)
    _atomic_write(target, data)
    return {"path": path, "sha256": sha256_hex(data), "lines": len(content.splitlines())}


def _syntax_error(path: str, before: str, after: str) -> str | None:
    """Reject an edit that breaks a file that parsed before (cheap stand-in for tree-sitter)."""

    def problem(text: str) -> str | None:
        try:
            if path.endswith(".py"):
                ast.parse(text)
            elif path.endswith(".json"):
                json.loads(text)
        except SyntaxError as exc:
            return f"line {exc.lineno}: {exc.msg}"
        except json.JSONDecodeError as exc:
            return f"line {exc.lineno}: {exc.msg}"
        return None

    if not path.endswith((".py", ".json")):
        return None
    return problem(after) if problem(before) is None else None


def _closest(lines: list[str], search: str, limit: int = 3) -> list[dict[str, Any]]:
    wanted = search.splitlines()
    width = max(1, len(wanted))
    scored: list[tuple[float, int]] = []
    target = "\n".join(wanted)
    for start in range(0, max(1, len(lines) - width + 1)):
        window = "\n".join(line.rstrip("\r\n") for line in lines[start : start + width])
        scored.append((difflib.SequenceMatcher(None, target, window).ratio(), start))
    scored.sort(key=lambda item: (-item[0], item[1]))
    out = []
    for ratio, start in scored[:limit]:
        found = [line.rstrip("\r\n") for line in lines[start : start + width]]
        diff = list(difflib.unified_diff(wanted, found, "search", "file", lineterm="", n=0))
        out.append({"line": start + 1, "similarity": round(ratio, 2), "diff": diff[2:22]})
    return out


def _normalized_spans(lines: list[str], search: str) -> list[int]:
    wanted = [line.rstrip() for line in search.replace("\r\n", "\n").split("\n")]
    if wanted and wanted[-1] == "":
        wanted = wanted[:-1]
    if not wanted:
        return []
    normalized = [line.rstrip() for line in lines]
    k = len(wanted)
    return [i for i in range(len(lines) - k + 1) if normalized[i : i + k] == wanted]


def apply_patch(
    root: Path,
    path: str,
    *,
    expected_sha256: str,
    edits: list[dict[str, Any]],
    rewrite_reason: str | None = None,
) -> dict[str, Any]:
    target = _existing_file(root, path)
    data = target.read_bytes()
    original = _decode(data)
    if original is None:
        raise FileOpError("binary", f"{path} is binary and cannot be patched")
    if sha256_hex(data) != expected_sha256:
        lines = original.splitlines()
        raise FileOpError(
            "stale_file",
            f"{path} changed since you read it; read it again",
            {
                "sha256": sha256_hex(data),
                "total_lines": len(lines),
                "excerpt": "\n".join(lines[:40]),
            },
        )
    if not edits:
        raise FileOpError("invalid_patch", "a patch needs at least one edit")
    total_lines = len(original.splitlines())
    if (
        len(edits) == 1
        and edits[0].get("search") == original
        and total_lines > WHOLE_FILE_FREE_LINES
        and not rewrite_reason
    ):
        raise FileOpError(
            "rewrite_reason_required",
            f"replacing all {total_lines} lines needs rewrite_reason; prefer targeted edits",
        )
    content = original
    normalized = False
    for number, edit in enumerate(edits, start=1):
        search, replace = str(edit.get("search", "")), str(edit.get("replace", ""))
        occurrence = edit.get("occurrence")
        if not search:
            raise FileOpError("invalid_patch", f"edit {number}: search must not be empty")
        count = content.count(search)
        expected = int(occurrence) if occurrence is not None else 1
        if count == expected:
            content = content.replace(search, replace)
            continue
        lines = content.splitlines(keepends=True)
        if count == 0:
            spans = _normalized_spans(lines, search)
            if len(spans) == 1 and expected == 1:
                start = spans[0]
                width = len(search.replace("\r\n", "\n").split("\n")) - (
                    1 if search.endswith("\n") else 0
                )
                tail = "\n" if search.endswith("\n") and not replace.endswith("\n") else ""
                content = "".join(lines[:start]) + replace + tail + "".join(lines[start + width :])
                normalized = True
                continue
            raise FileOpError(
                "no_match",
                f"edit {number}: search text not found in {path}",
                {"candidates": _closest(lines, search)},
            )
        positions = [i + 1 for i, line in enumerate(lines) if search.splitlines()[0] in line][:10]
        raise FileOpError(
            "ambiguous_match",
            f"edit {number}: search text occurs {count} times (expected {expected}); "
            "add surrounding lines or set occurrence",
            {"count": count, "lines": positions},
        )
    new_data = _check_text(content)
    broken = _syntax_error(path, original, content)
    if broken:
        raise FileOpError("syntax_error", f"the edit would break {path}: {broken}")
    _atomic_write(target, new_data)
    diff = list(difflib.unified_diff(original.splitlines(), content.splitlines(), lineterm=""))
    added = sum(1 for line in diff if line.startswith("+") and not line.startswith("+++"))
    removed = sum(1 for line in diff if line.startswith("-") and not line.startswith("---"))
    result: dict[str, Any] = {
        "path": path,
        "sha256": sha256_hex(new_data),
        "added": added,
        "removed": removed,
    }
    if normalized:
        result["normalized_match"] = True
    return result


def move(root: Path, source: str, destination: str) -> dict[str, Any]:
    src = _existing_file(root, source)
    dst = resolve(root, destination)
    if dst.exists():
        raise FileOpError("exists", f"{destination} exists")
    dst.parent.mkdir(parents=True, exist_ok=True)
    src.replace(dst)
    return {"from": source, "to": destination}


def delete(root: Path, path: str) -> dict[str, Any]:
    target = _existing_file(root, path)
    target.unlink()
    return {"path": path, "deleted": True}


__all__ = [
    "FileOpError",
    "PathPolicyError",
    "apply_patch",
    "delete",
    "list_dir",
    "move",
    "read",
    "search",
    "sha256_hex",
    "write_new",
]
