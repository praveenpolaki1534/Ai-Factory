"""How a planned feature fits into the application (17 §5.1 step 3, FR-EXT-03; E3).

:func:`fit` puts a plan next to the knowledge base before anyone approves it:

- the **modules** the plan's tasks change (each owned path's longest matching module) and the
  **new places** it adds;
- the existing **endpoints**, **tables** and **workflows** the request and the tasks talk about,
  and the **roles** that exist, for the authorization the feature needs;
- the **components to reuse**: the building blocks the application uses most, and the ones
  whose names match what the feature needs (a table, a form, a chart, …);
- where new screens join the **navigation**, when the plan builds screens;
- the **risks**: modules many others depend on, and modules without tests, that the plan
  changes.

Pure: words and paths compared, no model. The planner's own impact analysis still reads the code;
this is what the person sees next to the plan.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

MAX_LISTED = 12
BUILDING_BLOCKS = 6
STOPWORDS = frozenset(
    {"the", "and", "for", "with", "that", "this", "from", "into", "add", "adds", "new", "each",
     "page", "screen", "screens", "user", "users", "can", "should", "will", "their", "them",
     "have", "has", "its", "all", "any", "list", "show", "view", "make", "use", "using", "when",
     "where", "which", "who", "what", "data", "app", "application", "feature", "test", "tests",
     "task", "impact", "analysis", "existing", "change", "changes", "code", "file", "files",
     "implement", "create", "update", "delete", "get", "set", "per", "via", "also", "only"}
)  # fmt: skip
FRONTEND_SUFFIXES = (".tsx", ".jsx", ".vue", ".svelte", ".blade.php", ".cshtml", ".html")
_WORD = re.compile(r"[a-z][a-z0-9]+")
_CAMEL = re.compile(r"[A-Z]?[a-z0-9]+|[A-Z]+(?![a-z])")


def words(text: str) -> set[str]:
    """Lower-case words of ``text`` without stop words, with singular forms added."""
    found = {w for w in _WORD.findall(text.lower()) if len(w) >= 3 and w not in STOPWORDS}
    singular = {w[:-3] + "y" if w.endswith("ies") else w[:-1] for w in found if w.endswith("s")}
    return found | {w for w in singular if len(w) >= 3}


def _name_words(name: str) -> set[str]:
    return {w.lower() for w in _CAMEL.findall(name)} | words(name.replace("_", " "))


def _prefix(path: str) -> str:
    """An owned path pattern's fixed directory part (``app/orders/**`` → ``app/orders``)."""
    fixed = re.split(r"[*?\[]", path, maxsplit=1)[0]
    return fixed.rstrip("/")


def _module_of(path: str, modules: Sequence[str]) -> str | None:
    inside = [m for m in modules if m != "(root)" and (path == m or path.startswith(m + "/"))]
    return max(inside, key=len) if inside else None


def fit(
    knowledge: Mapping[str, Any], tasks: Iterable[Mapping[str, Any]], request: str
) -> dict[str, Any]:
    """The plan's place in the application. ``knowledge``: a stored knowledge base (its
    ``index`` and ``catalog``); ``tasks``: the plan's tasks (title, spec, role, owned_paths)."""
    index: Mapping[str, list[str]] = knowledge.get("index") or {}
    catalog: Mapping[str, Any] = knowledge.get("catalog") or {}
    tasks = list(tasks)
    wanted = words(request)
    for task in tasks:
        wanted |= words(f"{task.get('title') or ''} {task.get('spec') or ''}")

    modules = list(index.get("modules") or [])
    touched: dict[str, list[str]] = {}
    new_places: list[str] = []
    builds_screens = False
    for task in tasks:
        if task.get("role") in {"frontend_dev", "uiux"}:
            builds_screens = True
        for owned in task.get("owned_paths") or []:
            if str(owned).endswith(FRONTEND_SUFFIXES) or "frontend/" in str(owned):
                builds_screens = True
            prefix = _prefix(str(owned))
            if not prefix or prefix.startswith(("docs/", ".ai-factory")):
                continue
            module = _module_of(prefix, modules)
            folder = str(owned).endswith(("/**", "/*", "/"))
            if module and not (folder and prefix != module):
                touched.setdefault(module, []).append(str(owned))
            else:
                # A folder of its own: new code, next to its peers in the module it sits in.
                place = f"{owned} (in {module})" if module else str(owned)
                if place not in new_places:
                    new_places.append(place)

    def mentioned(items: Iterable[str], split: str = "/") -> list[str]:
        out = []
        for item in items:
            literal = {
                w for part in re.split(rf"[{re.escape(split)}\s:_.-]", item) for w in words(part)
            }
            if literal & wanted:
                out.append(item)
        return out[:MAX_LISTED]

    # Only components in use: one nothing uses is not one to build on. Found on
    # full-stack-fastapi-template, whose TanStack route files each export a `Route`: a plan under
    # frontend/src/routes listed two of them, used by none.
    components = [c for c in catalog.get("components") or [] if int(c.get("used_by") or 0) > 0]
    shared = [c for c in components if c.get("shared")] or components
    blocks = sorted(shared, key=lambda c: -int(c.get("used_by") or 0))[:BUILDING_BLOCKS]
    matching = [c for c in components if _name_words(c["name"]) & wanted and c not in blocks]
    groups = (
        (matching, "named like what the feature needs"),
        (blocks, "a building block used across the application"),
    )
    reuse = [
        {
            "name": c["name"],
            "path": c["path"],
            "used_by": c.get("used_by", 0),
            "props": list(c.get("props") or [])[:6],
            "why": why,
        }
        for group, why in groups
        for c in group
    ][:MAX_LISTED]

    hubs = {h["module"]: h["dependents"] for h in catalog.get("hubs") or []}
    untested = set(catalog.get("untested") or [])
    risks = [
        f"`{m}` is used by {hubs[m]} other modules: the change reaches them too."
        for m in touched
        if hubs.get(m, 0) >= 3
    ] + [
        f"`{m}` has no tests of its own: the feature's tests are its only safety net."
        for m in touched
        if m in untested
    ]
    places = list(catalog.get("navigation") or [])
    navigation = [p for p in places if p.get("kind") != "routes"][:3]
    navigation += [p for p in places if p.get("kind") == "routes"][:2]
    # One file can be a navigation place and hold routes: list it once.
    unique: dict[str, Any] = {}
    for place in navigation:
        unique.setdefault(str(place.get("path")), place)
    navigation = list(unique.values())
    return {
        "modules": [{"module": m, "paths": p[:6]} for m, p in sorted(touched.items())],
        "new_places": new_places[:MAX_LISTED],
        "endpoints": mentioned(index.get("endpoints") or []),
        "tables": mentioned(index.get("tables") or [], "_"),
        "workflows": mentioned(index.get("workflows") or [], ","),
        "roles": list(index.get("roles") or [])[:MAX_LISTED],
        "reuse": reuse if builds_screens or matching else [],
        "navigation": navigation if builds_screens else [],
        "risks": risks[:6],
        "builds_screens": builds_screens,
    }
