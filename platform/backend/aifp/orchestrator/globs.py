"""Conservative path-glob intersection for file leases and plan rule V4 (08 §A7.2, 04 §10.3).

Two globs intersect when they are the same literal path, or when either one's literal prefix
(the part before the first ``*``, ``?``, ``[`` or ``{``) is a prefix of the other's. False
positives only serialise work; they never let two tasks own the same file.
"""

from __future__ import annotations

from collections.abc import Iterable

_META = "*?[{"


def normalize(glob: str) -> str:
    path = glob.strip().replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    return path.lstrip("/")


def literal_prefix(glob: str) -> str:
    cut = min((i for i, ch in enumerate(glob) if ch in _META), default=len(glob))
    return glob[:cut]


def is_literal(glob: str) -> bool:
    return not any(ch in _META for ch in glob)


def intersects(a: str, b: str) -> bool:
    a, b = normalize(a), normalize(b)
    if a == b:
        return True
    if is_literal(a) and is_literal(b):
        # Distinct literal paths only overlap when one is a directory of the other.
        return a.startswith(b.rstrip("/") + "/") or b.startswith(a.rstrip("/") + "/")
    pa, pb = literal_prefix(a), literal_prefix(b)
    return pa.startswith(pb) or pb.startswith(pa)


def any_intersect(left: Iterable[str], right: Iterable[str]) -> bool:
    right_list = list(right)
    return any(intersects(a, b) for a in left for b in right_list)
