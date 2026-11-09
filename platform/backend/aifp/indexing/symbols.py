"""The records the extractors produce (14 §7.1) and small helpers they share."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any

SIGNATURE_MAX = 500
DOCSTRING_MAX = 1000


@dataclass(frozen=True, slots=True)
class Symbol:
    """One definition. ``key``/``parent`` are positions in the file's symbol list."""

    key: int
    parent: int | None
    kind: str
    name: str
    qualified_name: str
    signature: str | None
    docstring: str | None
    start_line: int
    end_line: int
    content_sha256: bytes
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Import:
    """One import statement's target, before resolution (:mod:`aifp.indexing.graph`).

    ``target``: for Python the absolute module (relative imports already resolved against the
    file's package); for scripts the specifier as written (``./api``, ``react``, ``@/lib/x``).
    ``names``: the imported names; ``*`` for everything, ``default`` for a default import, empty
    for a plain module import."""

    target: str
    names: tuple[str, ...]
    line: int


@dataclass(frozen=True, slots=True)
class Parsed:
    symbols: list[Symbol]
    imports: list[Import]
    error: str | None = None


def sha256(data: bytes) -> bytes:
    return hashlib.sha256(data).digest()


def module_name(path: str) -> str:
    """Dotted module path: ``app/orders/service.py`` -> ``app.orders.service``.

    ``__init__``/``index`` files name their directory; other dots in file names are kept."""
    pure = PurePosixPath(path)
    stem = pure.name[: -len(pure.suffix)] if pure.suffix else pure.name
    parts = [*pure.parent.parts, stem] if str(pure.parent) != "." else [stem]
    if len(parts) > 1 and parts[-1] in {"__init__", "index"}:
        parts = parts[:-1]
    return ".".join(parts)


def clip(text: str | None, limit: int) -> str | None:
    if text is None:
        return None
    text = text.strip()
    if not text:
        return None
    return text if len(text) <= limit else text[: limit - 1] + "…"


def one_line(text: str, limit: int = SIGNATURE_MAX) -> str | None:
    return clip(" ".join(text.split()), limit)


def split_lines(text: str) -> list[str]:
    """Lines as parsers number them (``\\r\\n``, ``\\r`` and ``\\n`` end a line; nothing else)."""
    return text.replace("\r\n", "\n").replace("\r", "\n").split("\n")


def line_total(lines: list[str]) -> int:
    """The number of lines, not counting the empty one after a final newline (at least 1)."""
    return max(1, len(lines) - (1 if len(lines) > 1 and lines[-1] == "" else 0))


def span_hash(lines: list[str], start: int, end: int) -> bytes:
    return sha256("\n".join(lines[start - 1 : end]).encode("utf-8"))
