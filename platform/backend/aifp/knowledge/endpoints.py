"""Routes declared in source, for stacks the AppModel does not read (17 §4, FR-EXT-06).

The AppModel (:mod:`aifp.analysis`) reads endpoints, schemas and auth for Laravel, ASP.NET Core,
Express, Flask and Spring Boot. For everything else (FastAPI, Django, NestJS, Koa, Fastify, Go,
Rails, …) :func:`scan` finds the routes the code declares, with the file and line, by the
patterns each framework uses. It sees declarations only: no handler, schema or auth is inferred.
"""

from __future__ import annotations

import re
from pathlib import Path, PurePosixPath
from typing import Any

from aifp.analysis.source import blank_comments
from aifp.knowledge.discovery import LEFT_OUT_DIRS

MAX_FILES = 4000
MAX_FILE_BYTES = 256 * 1024
MAX_ROUTES = 500
SUFFIXES = (".py", ".ts", ".js", ".mjs", ".cjs", ".php", ".cs", ".java", ".kt", ".go", ".rb")
METHODS = "get|post|put|patch|delete|head|options|all"

_PY_DECORATOR = re.compile(
    rf"@\w+\.(?P<m>{METHODS}|route|api_route)\(\s*[\"'](?P<p>[^\"']*)[\"']", re.I
)
_PY_PREFIX = re.compile(r"APIRouter\([^)]*?prefix\s*=\s*[\"']([^\"']+)[\"']", re.S)
_PY_BLUEPRINT = re.compile(r"Blueprint\([^)]*?url_prefix\s*=\s*[\"']([^\"']+)[\"']", re.S)
_DJANGO = re.compile(r"\b(?:re_)?path\(\s*r?[\"']([^\"']*)[\"']")
# Server objects only: `api.get('/x')` is how a frontend client calls the API, not a route.
_JS_CALL = re.compile(
    rf"\b(?:app|router|server|fastify|\w+Router|\w+Routes)\.(?P<m>{METHODS})\(\s*"
    r"[\"'`](?P<p>/[^\"'`]*)[\"'`]"
)
_NEST_CONTROLLER = re.compile(r"@Controller\(\s*[\"']?([^\"')]*)[\"']?\s*\)")
_NEST_ROUTE = re.compile(
    r"@(Get|Post|Put|Patch|Delete|All|Head|Options)\(\s*(?:[\"']([^\"']*)[\"'])?\s*\)"
)
_SPRING_CLASS = re.compile(r"@RequestMapping\(\s*(?:value\s*=\s*|path\s*=\s*)?[\"']([^\"']*)[\"']")
_SPRING_ROUTE = re.compile(
    r"@(Get|Post|Put|Patch|Delete|Request)Mapping(?:\(\s*(?:value\s*=\s*|path\s*=\s*)?[\"']([^\"']*)[\"'])?"
)
_ASPNET_CLASS = re.compile(r"\[Route\(\s*\"([^\"]*)\"\s*\)\]")
_ASPNET_ROUTE = re.compile(r"\[Http(Get|Post|Put|Patch|Delete)(?:\(\s*\"([^\"]*)\"\s*\))?\]")
_ASPNET_MINIMAL = re.compile(r"\.Map(Get|Post|Put|Patch|Delete)\(\s*\"([^\"]*)\"")
_LARAVEL = re.compile(
    rf"Route::(?P<m>{METHODS}|match|any|resource|apiResource)\(\s*['\"](?P<p>[^'\"]+)['\"]"
)
_GO = re.compile(
    r"\.(GET|POST|PUT|PATCH|DELETE|Get|Post|Put|Patch|Delete|HandleFunc|Handle)\(\s*\"(/[^\"]*)\""
)
_RAILS = re.compile(r"^\s*(get|post|put|patch|delete|resources|resource)\s+[:'\"]([\w/:.-]+)", re.M)


_TRIPLE = re.compile(r'"""[\s\S]*?"""|\'\'\'[\s\S]*?\'\'\'')
_HASH_LINE = re.compile(r"^[ \t]*#.*$", re.M)


def _blank_python(text: str) -> str:
    """Docstrings and comment lines blanked (newlines kept), so an example route in a
    docstring is not taken for a route."""

    def spaces(match: re.Match[str]) -> str:
        return re.sub(r"[^\n]", " ", match.group(0))

    return _HASH_LINE.sub(spaces, _TRIPLE.sub(spaces, text))


def _code(rel: str, text: str) -> str:
    if rel.endswith(".py"):
        return _blank_python(text)
    if rel.endswith(".rb"):
        return _HASH_LINE.sub(lambda m: " " * len(m.group(0)), text)
    return blank_comments(text, hash_comments=rel.endswith(".php"))


def _join(prefix: str, path: str) -> str:
    joined = "/" + "/".join(p.strip("/") for p in (prefix, path) if p and p.strip("/"))
    return joined if joined != "" else "/"


def _line(text: str, index: int) -> int:
    return text.count("\n", 0, index) + 1


def _scan_file(rel: str, text: str) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    name = PurePosixPath(rel).name

    def add(method: str, path: str, index: int) -> None:
        found.append(
            {"method": method.upper(), "path": path or "/", "file": rel, "line": _line(text, index)}
        )

    if rel.endswith(".py"):
        prefix_match = _PY_PREFIX.search(text) or _PY_BLUEPRINT.search(text)
        prefix = prefix_match.group(1) if prefix_match else ""
        for m in _PY_DECORATOR.finditer(text):
            method = m.group("m").lower()
            add(
                "ANY" if method in {"route", "api_route"} else method,
                _join(prefix, m.group("p")),
                m.start(),
            )
        if name == "urls.py":
            for m in _DJANGO.finditer(text):
                add("ANY", "/" + m.group(1).lstrip("^/").rstrip("$"), m.start())
    elif rel.endswith((".ts", ".js", ".mjs", ".cjs")):
        controller = _NEST_CONTROLLER.search(text)
        if controller:
            for m in _NEST_ROUTE.finditer(text):
                add(m.group(1), _join(controller.group(1), m.group(2) or ""), m.start())
        for m in _JS_CALL.finditer(text):
            add(m.group("m"), m.group("p"), m.start())
    elif rel.endswith((".java", ".kt")):
        base = _SPRING_CLASS.search(text)
        for m in _SPRING_ROUTE.finditer(text):
            if base and m.start() == base.start():
                continue
            method = "ANY" if m.group(1) == "Request" else m.group(1)
            add(method, _join(base.group(1) if base else "", m.group(2) or ""), m.start())
    elif rel.endswith(".cs"):
        base = _ASPNET_CLASS.search(text)
        controller_name = re.sub(r"Controller$", "", PurePosixPath(rel).stem).lower()
        prefix = (base.group(1) if base else "").replace("[controller]", controller_name)
        for m in _ASPNET_ROUTE.finditer(text):
            add(m.group(1), _join(prefix, m.group(2) or ""), m.start())
        for m in _ASPNET_MINIMAL.finditer(text):
            add(m.group(1), m.group(2), m.start())
    elif rel.endswith(".php"):
        for m in _LARAVEL.finditer(text):
            add(m.group("m"), "/" + m.group("p").lstrip("/"), m.start())
    elif rel.endswith(".go"):
        for m in _GO.finditer(text):
            method = m.group(1)
            add("ANY" if method.startswith("Handle") else method, m.group(2), m.start())
    elif rel.endswith(".rb") and name == "routes.rb":
        for m in _RAILS.finditer(text):
            add(m.group(1), "/" + m.group(2).lstrip(":/"), m.start())
    return found


def scan(root: Path) -> list[dict[str, Any]]:
    """Every route declared in the sources under ``root``: method, path, file, line."""
    routes: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    count = 0
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root).as_posix()
        parts = PurePosixPath(rel).parts
        if any(p in LEFT_OUT_DIRS for p in parts[:-1]) or not rel.endswith(SUFFIXES):
            continue
        if ".test." in rel or ".spec." in rel or "/tests/" in f"/{rel}" or "/test/" in f"/{rel}":
            continue
        count += 1
        if count > MAX_FILES:
            break
        try:
            if path.stat().st_size > MAX_FILE_BYTES:
                continue
            text = path.read_text("utf-8", errors="replace")
        except OSError:
            continue
        for route in _scan_file(rel, _code(rel, text)):
            key = (route["method"], route["path"])
            if key not in seen:
                seen.add(key)
                routes.append(route)
            if len(routes) >= MAX_ROUTES:
                return routes
    return routes
