"""The ``api_contract`` gate: every API call the frontend makes has a route in the backend.

A build can pass every other gate and still ship screens that call routes nobody built: each
task is checked against its own files, and the frontend and backend tasks agree on the API only
through the architecture document. This gate compares the two sides directly.

- **The frontend's calls** are read statically from its source: ``x.get('/path')``,
  ``api.post(`/courses/${id}/modules`)``, ``fetch(`${BASE}/path`, {method: 'PUT'})``. A leading
  ``${...}`` is the base URL and is dropped; any other ``${...}`` is a path parameter. A call
  whose path is not a literal cannot be resolved and is left out (unknown, not missing), so
  the gate never reports a route it cannot read.
- **The backend's routes** come from the started application (FastAPI's OpenAPI document).
- A call **matches** a route when the call's path segments are the route's last segments (the
  route may carry a prefix such as ``/api/v1`` the client adds itself) and the method agrees; a
  parameter on either side matches any segment.

Each missing route names the backend file most likely to own it: the router whose own paths
share the longest prefix with the call. The executor sends the missing routes to that file's
module as a change request, the way blocking review findings go to their owners.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

SOURCE_SUFFIXES = (".ts", ".tsx", ".js", ".jsx", ".mjs")
SKIP_DIRS = {"node_modules", "dist", "build", ".next", "coverage", "__tests__", "__mocks__"}
MAX_FILES = 3000
MAX_FILE_BYTES = 512 * 1024
MAX_MISSING = 40
METHODS = {"get": "GET", "post": "POST", "put": "PUT", "patch": "PATCH", "delete": "DELETE"}
METHODS["del"] = "DELETE"

_LITERAL = r"""(`[^`]*`|'[^'\n]*'|"[^"\n]*")"""
# x.get('/a'), api.post<T>(`/b/${id}`), http.del("/c")
_CALL = re.compile(r"\.(get|post|put|patch|delete|del)\s*(?:<[^()]{0,200}?>)?\s*\(\s*" + _LITERAL)
_FETCH = re.compile(r"\bfetch\s*\(\s*" + _LITERAL)
_FETCH_METHOD = re.compile(r"""method\s*:\s*['"`](GET|POST|PUT|PATCH|DELETE)['"`]""", re.I)
_PLACEHOLDER = re.compile(r"\$\{[^}]*\}")
# FastAPI routers: APIRouter(prefix="/x") and @router.get("/y")
_PREFIX = re.compile(r"""APIRouter\([^)]*?prefix\s*=\s*['"]([^'"]*)['"]""", re.S)
_ROUTE = re.compile(r"""@\w+\.(get|post|put|patch|delete|api_route)\(\s*['"]([^'"]*)['"]""")


@dataclass(frozen=True, slots=True)
class Call:
    method: str | None  # None when the call does not say (a plain fetch)
    path: str  # normalised: "/courses/{}/modules"
    file: str
    line: int


@dataclass(frozen=True, slots=True)
class Route:
    method: str
    path: str


@dataclass(frozen=True, slots=True)
class Missing:
    call: Call
    target: str | None  # the backend path (a module glob or a file) to change, when known

    @property
    def label(self) -> str:
        return f"{self.call.method or 'ANY'} {self.call.path}"


def normalise(literal: str) -> str | None:
    """The call's path with parameters as ``{}``; None when it is not a same-origin API path."""
    text = literal[1:-1] if literal[:1] in {"`", "'", '"'} else literal
    text = text.strip()
    if text.startswith("${"):  # the client's base URL
        end = text.find("}")
        text = text[end + 1 :] if end != -1 else ""
    text = text.split("?", 1)[0].split("#", 1)[0]
    if not text.startswith("/") or "//" in text:
        return None
    text = _PLACEHOLDER.sub("{}", text).rstrip("/") or "/"
    if text == "/" or text.strip("/") == "{}":
        return None
    return text


def without_comments(text: str) -> str:
    """``text`` with its ``//`` and ``/* */`` comments blanked (newlines kept, so line numbers
    hold): an example in a doc comment (``api.post('/courses')``) is not a call."""
    out = list(text)
    i, n = 0, len(text)
    quote: str | None = None
    while i < n:
        ch = text[i]
        if quote is not None:
            if ch == "\\":
                i += 2
                continue
            if ch == quote or (ch == "\n" and quote != "`"):
                quote = None
            i += 1
            continue
        if ch in "'\"`":
            quote = ch
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] in "/*":
            end = text.find("\n", i) if text[i + 1] == "/" else text.find("*/", i + 2)
            end = n if end == -1 else (end if text[i + 1] == "/" else end + 2)
            for k in range(i, end):
                if out[k] != "\n":
                    out[k] = " "
            i = end
            continue
        i += 1
    return "".join(out)


def frontend_calls(root: Path) -> list[Call]:
    """The API calls written as literals in the frontend's source under ``root``."""
    calls: list[Call] = []
    files = 0
    for path in sorted(root.rglob("*")):
        if files >= MAX_FILES:
            break
        if path.suffix not in SOURCE_SUFFIXES or not path.is_file():
            continue
        parts = set(path.relative_to(root).parts)
        if parts & SKIP_DIRS or ".test." in path.name or ".spec." in path.name:
            continue
        try:
            if path.stat().st_size > MAX_FILE_BYTES:
                continue
            text = without_comments(path.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
        files += 1
        name = path.relative_to(root).as_posix()
        for match in _CALL.finditer(text):
            target = normalise(match.group(2))
            if target is not None:
                line = text.count("\n", 0, match.start()) + 1
                calls.append(Call(METHODS[match.group(1)], target, name, line))
        for match in _FETCH.finditer(text):
            target = normalise(match.group(1))
            if target is None:
                continue
            options = text[match.end() : match.end() + 300]
            method = _FETCH_METHOD.search(options)
            line = text.count("\n", 0, match.start()) + 1
            calls.append(Call(method.group(1).upper() if method else None, target, name, line))
    return calls


def _segments(path: str) -> list[str]:
    return [s for s in path.strip("/").split("/") if s]


def _param(segment: str) -> bool:
    return "{" in segment


def _matches(call: Sequence[str], route: Sequence[str]) -> bool:
    if len(call) > len(route):
        return False
    tail = route[len(route) - len(call) :]
    return all(_param(c) or _param(r) or c == r for c, r in zip(call, tail, strict=True))


def missing(calls: Iterable[Call], routes: Sequence[Route]) -> list[Call]:
    """The calls no route answers, one per method and path, in source order."""
    indexed = [(r.method, _segments(r.path)) for r in routes]
    seen: set[tuple[str | None, str]] = set()
    out: list[Call] = []
    for call in calls:
        key = (call.method, call.path)
        if key in seen:
            continue
        seen.add(key)
        segments = _segments(call.path)
        if not any(
            (call.method is None or call.method == method) and _matches(segments, route)
            for method, route in indexed
        ):
            out.append(call)
    return out


def backend_routes_by_file(root: Path, backend_dirs: Sequence[str]) -> list[tuple[str, str]]:
    """``(path, file)`` for each FastAPI route decorator under the backend's source, with its
    router's prefix; used only to choose which module a missing route belongs to."""
    found: list[tuple[str, str]] = []
    for directory in backend_dirs:
        base = root / directory
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*.py")):
            if "tests" in path.relative_to(root).parts:
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            prefix_match = _PREFIX.search(text)
            prefix = prefix_match.group(1) if prefix_match else ""
            name = path.relative_to(root).as_posix()
            for match in _ROUTE.finditer(text):
                found.append((f"{prefix}{match.group(2)}", name))
    return found


def target_for(call: Call, owners: Sequence[tuple[str, str]]) -> str | None:
    """The module a missing route belongs in: the directory (as ``dir/**``) of the router
    sharing the longest leading run of literal segments with the call."""
    want = [s for s in _segments(call.path) if not _param(s)]
    best, score = None, 0
    for route, file in owners:
        have = [s for s in _segments(route) if not _param(s)]
        # Compare from the first segment the two share, so a route prefix such as /api/v1 on
        # one side only does not hide the match.
        start = next((i for i, s in enumerate(have) if want and s == want[0]), None)
        if start is None:
            continue
        common = 0
        for a, b in zip(want, have[start:], strict=False):
            if a != b:
                break
            common += 1
        if common > score:
            best, score = file, common
    if best is None:
        return None
    parent = PurePosixPath(best).parent
    return f"{parent.as_posix()}/**" if len(parent.parts) >= 2 else best


def check(
    front_root: Path,
    routes: Sequence[Route],
    *,
    repo_root: Path,
    backend_dirs: Sequence[str] = ("app", "src", "backend"),
    front_prefix: str = "",
) -> tuple[list[Missing], int]:
    """The frontend calls with no backend route, each with its target; and how many literal
    calls were checked."""
    calls = frontend_calls(front_root)
    owners = backend_routes_by_file(repo_root, backend_dirs)
    modules = _modules_dir(owners)
    gaps = [
        Missing(
            Call(c.method, c.path, f"{front_prefix}{c.file}", c.line),
            target_for(c, owners) or _new_module(c, modules),
        )
        for c in missing(calls, routes)
    ]
    return gaps[:MAX_MISSING], len(calls)


def _modules_dir(owners: Sequence[tuple[str, str]]) -> str | None:
    """The directory holding one package per feature (``app/modules``), when the backend has
    one: the parent shared by at least two routers' packages."""
    parents: dict[str, int] = {}
    for _, file in owners:
        package = PurePosixPath(file).parent
        if len(package.parts) >= 2:
            key = package.parent.as_posix()
            parents[key] = parents.get(key, 0) + 1
    best = max(parents.items(), key=lambda kv: kv[1], default=None)
    return best[0] if best is not None and best[1] >= 2 else None


def _new_module(call: Call, modules: str | None) -> str | None:
    """A route no existing router is near: a new feature package named after its first
    segment (``/ai/jobs`` -> ``app/modules/ai/**``)."""
    first = next((s for s in _segments(call.path) if not _param(s)), None)
    if modules is None or first is None:
        return None
    name = re.sub(r"[^a-z0-9_]", "_", first.lower()).strip("_")
    return f"{modules}/{name}/**" if name else None


def change_request(gaps: Sequence[Missing]) -> dict[str, object]:
    """The missing routes as a change request to their modules' owners (04 §9.3)."""
    lines = [
        f"- {g.label} is called by {g.call.file}:{g.call.line} but the backend has no such route"
        for g in gaps
    ]
    targets = list(dict.fromkeys(g.target for g in gaps if g.target is not None))
    return {
        "target_paths": targets[:20],
        "reason": "The frontend calls API routes the backend does not have, so those screens "
        "fail with 404. Add each route with the request and response shapes the frontend uses "
        "(read the calling code), including any model, schema, service or migration it needs.",
        "proposed_change": "\n".join(lines)[:8000],
    }


def change_request_from_blockers(blockers: Sequence[dict[str, object]]) -> dict[str, object]:
    """:func:`change_request` from the gate's stored blockers (the executor's view of them)."""
    gaps: list[Missing] = []
    for b in blockers:
        label = str(b.get("summary", "")).removesuffix(" has no backend route")
        method, _, path = label.partition(" ")
        line = b.get("line")
        call = Call(
            None if method == "ANY" else method,
            path,
            str(b.get("file", "")),
            line if isinstance(line, int) else 0,
        )
        target = b.get("target")
        gaps.append(Missing(call, str(target) if target else None))
    return change_request(gaps)


# The route list, printed by a short script in the sandbox from the started backend.
ROUTES_SCRIPT = """
import json, sys, urllib.request
base = sys.argv[1]
for path in ("/openapi.json", "/api/openapi.json", "/api/v1/openapi.json"):
    try:
        with urllib.request.urlopen(base + path, timeout=10) as r:
            spec = json.load(r)
        break
    except Exception:
        spec = None
routes = [] if spec is None else [
    [m.upper(), p] for p, ops in (spec.get("paths") or {}).items() for m in ops
    if m in ("get", "post", "put", "patch", "delete")
]
open(sys.argv[2], "w").write(json.dumps({"found": spec is not None, "routes": routes}))
"""
