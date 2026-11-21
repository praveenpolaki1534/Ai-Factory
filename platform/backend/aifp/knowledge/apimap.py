"""Which screen calls which endpoint (17 §4 phase 4, FR-EXT-07; E3).

:func:`link` matches the HTTP calls the frontend makes (:func:`aifp.knowledge.frontend.api_calls`)
to the endpoints the backend serves (the AppModel's, else the declared routes). Paths are
compared segment by segment with parameters as wildcards (``{id}``, ``:id``, ``<id>``,
``${id}``), after leading ``api`` and version segments (``v1``) are dropped from both, since a
client usually adds the prefix its routes do not declare. It also says which endpoints no
screen calls and which calls reach no endpoint the analysis knows.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

PARAM = "{}"
_VERSION = re.compile(r"v\d+(?:\.\d+)?")


def segments(path: str) -> tuple[str, ...]:
    parts = [p for p in path.strip().split("?")[0].split("/") if p]
    while parts and (parts[0].lower() == "api" or _VERSION.fullmatch(parts[0].lower())):
        parts = parts[1:]
    return tuple(
        PARAM if p.startswith((":", "{", "<", "*")) or p == "{param}" else p.lower() for p in parts
    )


def _fits(call: tuple[str, ...], route: tuple[str, ...]) -> bool:
    return len(call) == len(route) and all(
        a == b or PARAM in (a, b) for a, b in zip(call, route, strict=True)
    )


def link(calls: Iterable[dict[str, Any]], endpoints: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """``screens``: per frontend file, its calls with the endpoint each reaches;
    ``unmatched``: calls no known endpoint serves; ``uncalled``: endpoints no screen calls."""
    routes = [
        (e, segments(str(e.get("path") or "")), str(e.get("method") or "ANY").upper())
        for e in endpoints
    ]
    used: set[int] = set()
    screens: dict[str, list[dict[str, Any]]] = {}
    unmatched: list[dict[str, Any]] = []
    for call in calls:
        wanted, method = segments(call["path"]), call["method"].upper()
        # A literal match beats one through a parameter; the method must agree (or be ANY).
        candidates = [
            (sum(a == PARAM or b == PARAM for a, b in zip(wanted, seg, strict=True)), i)
            for i, (_, seg, m) in enumerate(routes)
            if m in {method, "ANY"} and _fits(wanted, seg)
        ]
        target = routes[min(candidates)[1]] if candidates else None
        entry = {
            "method": method,
            "path": call["path"],
            "line": call.get("line"),
            "endpoint": f"{target[2]} {target[0].get('path')}" if target else None,
            "handler": (target[0].get("handler") or target[0].get("source")) if target else None,
        }
        screens.setdefault(call["file"], []).append(entry)
        if target is None:
            unmatched.append({**entry, "file": call["file"]})
        else:
            used.add(min(candidates)[1])
    uncalled = [
        {"method": m, "path": e.get("path"), "handler": e.get("handler") or e.get("source")}
        for i, (e, _, m) in enumerate(routes)
        if i not in used
    ]
    return {
        "screens": [{"file": f, "calls": c} for f, c in sorted(screens.items())],
        "unmatched": unmatched,
        "uncalled": uncalled,
        "matched": sum(1 for c in screens.values() for e in c if e["endpoint"]),
        "calls": sum(len(c) for c in screens.values()),
    }
