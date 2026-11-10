"""File paths mentioned in free text: task specs, failures, gate evidence, stack traces."""

from __future__ import annotations

import re

_EXTENSIONS = r"(?:py|pyi|tsx?|jsx?|mjs|cjs|json|toml|ya?ml|md|sql|css|html)"
PATH = re.compile(rf"(?<![\w/.-])(/?(?:[\w.-]+/)*[\w.-]+\.{_EXTENSIONS})(?![\w/])")
EXTENSION = re.compile(rf"\.{_EXTENSIONS}$")


def paths_in(text: str, limit: int = 30) -> tuple[str, ...]:
    """Paths in ``text`` in order of appearance, without duplicates or a leading ``./``."""
    found = (m.group(1).removeprefix("./") for m in PATH.finditer(text))
    return tuple(dict.fromkeys(p for p in found if p))[:limit]


def match(path: str, files: set[str]) -> str | None:
    """A mentioned path as a workspace file: exact, else the longest file it ends with
    (absolute paths in stack traces, ``/workspace/app/x.py``)."""
    if path in files:
        return path
    clean = path.lstrip("/")
    hits = [f for f in files if clean == f or clean.endswith("/" + f)]
    return max(hits, key=len) if hits else None
