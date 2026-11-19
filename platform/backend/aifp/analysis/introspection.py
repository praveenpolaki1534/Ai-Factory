"""Runtime introspection of the source's routes, and the extraction coverage check (15 §5.2).

Static extraction (:mod:`aifp.analysis.laravel`, :mod:`aifp.analysis.express`...) reads route
files as text and can miss what only running code knows: a route registered by a package, a
loop, a macro, a file the reader does not know. With the application installed in its sandbox,
the framework itself lists its routes (Laravel: ``php artisan route:list --json
--except-vendor``, the application's own routes without the packages'; Express: its router stack
as the application built it), and every route it lists must map to an AppModel endpoint. A route the
AppModel lacks is ``missing``: the migration would silently leave it out, so planning stops with
the list (15 §5.2: "Missing ones -> stage fails"). An AppModel endpoint the framework does not
list is ``static_only``: reported, since static reading may have read a route that is not
registered (a commented-out file, a route behind a condition).

Matching is by method and path: ``HEAD`` beside ``GET`` is the framework's addition, a route
listing several methods (``PUT|PATCH``) is covered when the AppModel has one of them, and path
parameters match whatever their names (``{post}`` and ``{id}``), as the target's routes do.
"""

from __future__ import annotations

import json
import re
from typing import Any

_PARAM = re.compile(r"\{[^{}/]+\}")
MAX_LISTED = 200


def _path(uri: str) -> str:
    """``api/posts/{post}`` -> ``/api/posts/{}``: a leading slash, parameters unnamed."""
    path = "/" + str(uri).strip("/")
    return _PARAM.sub("{}", path)


def laravel_routes(raw: str) -> list[dict[str, Any]]:
    """``php artisan route:list --json``: ``[{method, uri, name, action, middleware}]`` as
    ``[{methods, path, name, action}]``; nothing when the output is not that list. The other
    stacks' listers write the same format (Express: ``aifp/adapters/express_routes.cjs``), so
    this reads every listing (:func:`listed_routes`)."""
    try:
        data = json.loads(raw)
    except ValueError:
        return []
    if not isinstance(data, list):
        return []
    routes: list[dict[str, Any]] = []
    for entry in data:
        if not isinstance(entry, dict) or not isinstance(entry.get("uri"), str):
            continue
        methods = [
            m for m in str(entry.get("method") or "").upper().split("|") if m and m != "HEAD"
        ]
        if not methods:
            continue
        routes.append({
            "methods": methods,
            "path": "/" + entry["uri"].strip("/"),
            "name": entry.get("name"),
            "action": entry.get("action"),
        })  # fmt: skip
    return routes


# Spring MVC's handler mapping at TRACE (Spring 6): the controller on one line, then
# "{GET [/api/patients/{id}]}: show(Long)" per mapping; several paths are comma-separated.
_SPRING_CONTROLLER = re.compile(r"^\s*([\w.$]+):\s*$")
_SPRING_MAPPING = re.compile(r"^\s*\{([A-Z, ]*?)\s*\[([^\]]*)\][^}]*\}:\s*([\w$]+)\(")
_FRAMEWORK_PATHS = frozenset({"/error"})


def spring_routes(raw: str) -> list[dict[str, Any]]:
    """The mappings Spring MVC logged at startup as ``[{methods, path, name, action}]``; the
    framework's own ``/error`` is left out, and a mapping without a method stands for all."""
    routes: list[dict[str, Any]] = []
    controller = ""
    for line in raw.splitlines():
        if (m := _SPRING_CONTROLLER.match(line)) is not None:
            controller = m.group(1).rsplit(".", 1)[-1]
            continue
        m = _SPRING_MAPPING.match(line)
        if m is None:
            continue
        methods = [x.strip() for x in m.group(1).split(",") if x.strip() and x.strip() != "HEAD"]
        for path in (p.strip() for p in m.group(2).split(",")):
            if not path or path in _FRAMEWORK_PATHS:
                continue
            routes.append({
                "methods": methods or ["GET", "POST", "PUT", "PATCH", "DELETE"],
                "path": "/" + path.strip("/"),
                "name": None,
                "action": f"{controller}.{m.group(3)}" if controller else m.group(3),
            })  # fmt: skip
    return routes


def listed_routes(raw: str) -> list[dict[str, Any]]:
    """A route listing in whichever form the stack's lister wrote it: the JSON list (Laravel's
    ``route:list``, Express, Flask), or Spring MVC's startup log."""
    text = raw.lstrip()
    if text.startswith("["):
        return laravel_routes(raw)
    return spring_routes(raw)


def coverage(model: dict[str, Any], routes: list[dict[str, Any]], tool: str) -> dict[str, Any]:
    """Every listed route against the AppModel's endpoints (15 §5.2 coverage check)."""
    endpoints = {
        (str(e["method"]).upper(), _path(str(e["path"]))): e for e in model.get("endpoints") or []
    }
    matched: set[tuple[str, str]] = set()
    missing: list[dict[str, Any]] = []
    for route in routes:
        keys = [(m, _path(route["path"])) for m in route["methods"]]
        found = [k for k in keys if k in endpoints]
        if found:
            matched.update(found)
        else:
            missing.append({
                "method": "|".join(route["methods"]), "path": route["path"],
                "action": route.get("action"), "name": route.get("name"),
            })  # fmt: skip
    static_only = [
        {"endpoint_id": e["id"], "method": str(e["method"]).upper(), "path": e["path"]}
        for key, e in endpoints.items()
        if key not in matched
    ]
    return {
        "status": "checked",
        "tool": tool,
        "routes": len(routes),
        "covered": len(routes) - len(missing),
        "missing": missing[:MAX_LISTED],
        "static_only": static_only[:MAX_LISTED],
        "complete": not missing,
    }


def not_checked(reason: str) -> dict[str, Any]:
    return {"status": "not_checked", "reason": reason}


def summary(listing: dict[str, Any]) -> dict[str, Any]:
    """The counts of a check, for a run's summary (the lists stay in the report)."""
    if listing.get("status") != "checked":
        return {"status": listing.get("status", "not_checked"), "reason": listing.get("reason")}
    return {
        "status": "checked",
        "tool": listing["tool"],
        "routes": listing["routes"],
        "covered": listing["covered"],
        "missing": len(listing["missing"]),
        "static_only": len(listing["static_only"]),
        "complete": listing["complete"],
    }
