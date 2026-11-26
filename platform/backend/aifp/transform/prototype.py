"""The prototype of a dossier: the application as it is and as proposed, as data (18 §4.8, T5).

**A prototype is a spec, not an application.** :func:`current` derives the screens the
application has from its code model, with no model: a list, a form and a detail screen per
module from its endpoints and their input rules, and the pages its templates render. Sample
values are made up from field names; no row of the client's data is used.

**A change is an item.** Each proposed change to a screen is a ``screen_change`` item of the
dossier's prototype section, carrying one operation (:data:`OPERATIONS`) and the item it serves.
:func:`proposed` applies the operations of the changes a person has not rejected or deferred, so
the prototype follows the review: reject a change and its screen is as it was.

**Drawn with the application's own CSS.** :func:`page` renders a spec as one self-contained HTML
document in the starter kit's design system, in a theme and a UI style of
:mod:`aifp.brand`. It has no script: moving between screens is the browser following links to
``#screen`` (CSS ``:target``), so it can be served under a policy that forbids scripts and opened
from the delivered ZIP.

The current application is drawn in the plain default look on purpose: it shows the
application's structure as read from its code, not what it looks like (its real pages are the
screenshots of the source analysis).
"""

from __future__ import annotations

import copy
import html
import re
from collections.abc import Mapping, Sequence
from functools import cache
from typing import Any

from aifp.adapters import kits
from aifp.brand import styles, themes
from aifp.transform.store import Item

PATTERNS = ("list", "form", "detail", "dashboard", "page")
LAYOUTS = ("sidebar", "topnav")
FIELD_TYPES = ("text", "number", "email", "date", "password", "checkbox", "select", "textarea")
OPERATIONS = ("add_screen", "remove_screen", "add_field", "remove_field", "add_column",
              "remove_column", "add_action", "remove_action", "note")  # fmt: skip
MAX_SCREENS = 60
MAX_FIELDS = 14
MAX_COLUMNS = 6
SAMPLE_ROWS = 3
_HIDDEN = re.compile(r"(?i)(password|passwd|secret|token|hash|salt|remember)")
_ID = re.compile(r"[^a-z0-9]+")
_KIT_STYLES = ("tokens.css", "base.css", "layout.css", "components.css", "forms.css",
               "signature.css")  # fmt: skip


def slug(text: str) -> str:
    return _ID.sub("-", str(text).lower()).strip("-") or "screen"


def label_of(name: str) -> str:
    """``published_at`` as "Published at"."""
    words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", str(name)).replace("_", " ").replace("-", " ")
    words = " ".join(words.split())
    return words[:1].upper() + words[1:].lower() if words else str(name)


def field_type(name: str, declared: Any = None, fmt: Any = None) -> str:
    low = name.lower()
    if isinstance(declared, list):  # JSON schema's ["string", "null"]
        declared = next((d for d in declared if d != "null"), None)
    if not isinstance(fmt, str):
        fmt = None
    if _HIDDEN.search(low):
        return "password"
    if fmt in {"email"} or "email" in low:
        return "email"
    if fmt in {"date-time", "date"} or low.endswith(("_at", "_on", "date")) or declared in {
        "datetime", "date"}:  # fmt: skip
        return "date"
    if declared in {"integer", "number", "decimal", "float"}:
        return "number"
    if declared == "boolean" or low.startswith(("is_", "has_")):
        return "checkbox"
    if low in {"body", "description", "notes", "content", "comment", "message", "bio"}:
        return "textarea"
    return "text"


def sample(name: str, kind: str, row: int) -> str:
    """A made-up value for a field: recognisable, never the client's data."""
    low = name.lower()
    if kind == "email":
        return f"person{row}@example.test"
    if kind == "date":
        return f"2026-0{row + 1}-1{row}"
    if kind == "number":
        return str((row + 1) * 12)
    if kind == "checkbox":
        return "Yes" if row % 2 == 0 else "No"
    if kind == "password":
        return "••••••••"
    if low in {"id", "uuid"} or low.endswith("_id"):
        return str(row + 1)
    if "status" in low or "state" in low:
        return ("Open", "In progress", "Done")[row % 3]
    return f"{label_of(name)} {row + 1}"


# --- the application as it is ------------------------------------------------------------------


def _entity_of(module: Mapping[str, Any], entities: Mapping[str, Mapping[str, Any]]) -> Any:
    for element in module.get("element_ids") or []:
        if str(element) in entities:
            return entities[str(element)]
    return None


def _columns(entity: Mapping[str, Any] | None) -> list[dict[str, str]]:
    columns = []
    for field in (entity or {}).get("fields") or []:
        name = str(field.get("name") or "")
        if not name or _HIDDEN.search(name):
            continue
        columns.append({"name": name, "label": label_of(name),
                        "type": field_type(name, field.get("type"))})  # fmt: skip
    return columns[:MAX_COLUMNS] or [{"name": "name", "label": "Name", "type": "text"}]


def _schema_fields(schema: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    body: Mapping[str, Any] = (schema or {}).get("json_schema") or {}
    required = set(body.get("required") or [])
    fields = []
    for name, prop in (body.get("properties") or {}).items():
        prop = prop or {}
        fields.append(
            {"name": str(name), "label": label_of(str(name)),
             "type": field_type(str(name), prop.get("type"), prop.get("format")),
             "required": name in required}
        )  # fmt: skip
    return fields[:MAX_FIELDS]


def current(facts: Mapping[str, Any]) -> dict[str, Any]:
    """The screens the application has, read from its code model: ``{screens, navigation,
    approximate}``. ``approximate`` when there is no detailed model and the screens are only
    the declared routes grouped by their first path segment."""
    model: Mapping[str, Any] = facts.get("app_model") or {}
    if not model:
        return _from_index(facts)
    entities = {str(e["id"]): e for e in model.get("entities") or []}
    endpoints = {str(e["id"]): e for e in model.get("endpoints") or []}
    schemas = {str(s["id"]): s for s in model.get("schemas") or []}
    screens: list[dict[str, Any]] = []
    navigation: list[dict[str, str]] = []
    for module in model.get("modules") or []:
        name = str(module.get("name") or module.get("id"))
        owned = [endpoints[str(e)] for e in module.get("element_ids") or []
                 if str(e) in endpoints]  # fmt: skip
        entity = _entity_of(module, entities)
        if not owned or entity is None:
            # Endpoints over no data of their own (sign-in, health checks) are not a list,
            # a form and a detail: the pages they render, if any, are listed below.
            continue
        noun = str(entity.get("name") or name)
        base = slug(name)
        collections = {slug(noun), slug(noun) + "s", slug(str(entity.get("table") or "")),
                       slug(name), slug(name) + "s"}  # fmt: skip

        def has(method: str, on_one: bool, rows: list[Mapping[str, Any]] = owned,
                names: set[str] = collections) -> Any:  # fmt: skip
            """The module's endpoint of ``method`` on one record (its path ends with a
            parameter) or on the collection (it ends with the collection's name, also under a
            parent: ``/posts/{post}/comments``)."""
            for endpoint in rows:
                path = str(endpoint.get("path")).rstrip("/")
                last = path.rsplit("/", 1)[-1]
                one = last.startswith("{")
                collection = not one and (slug(last) in names or "{" not in path)
                if endpoint.get("method") == method and (one if on_one else collection):
                    return endpoint
            return None

        listing, create = has("GET", False), has("POST", False)
        show = has("GET", True)
        update = has("PUT", True) or has("PATCH", True)
        delete = has("DELETE", True)
        first: str | None = None
        if listing is not None:
            screen_id = f"{base}-list"
            columns = _columns(entity)
            screens.append(
                {"id": screen_id, "title": f"{label_of(name)}", "module": name,
                 "pattern": "list", "columns": columns,
                 "rows": [[sample(c["name"], c["type"], r) for c in columns]
                          for r in range(SAMPLE_ROWS)],
                 "actions": [f"New {noun.lower()}"] if create is not None else [],
                 "opens": f"{base}-detail" if show is not None else None,
                 "creates": f"{base}-form" if create is not None else None,
                 "source": str(listing.get("id"))}
            )  # fmt: skip
            first = screen_id
        if create is not None or update is not None:
            writer = create or update
            schema = schemas.get(str(((writer or {}).get("request") or {}).get("schema_ref")))
            fields = _schema_fields(schema) or [
                {**c, "required": False} for c in _columns(entity) if c["name"] != "id"
            ]
            screens.append(
                {"id": f"{base}-form",
                 "title": f"{'New' if create is not None else 'Edit'} {noun.lower()}",
                 "module": name, "pattern": "form", "fields": fields[:MAX_FIELDS],
                 "actions": ["Save", "Cancel"], "back": first,
                 "source": str((writer or {}).get("id"))}
            )  # fmt: skip
            first = first or f"{base}-form"
        if show is not None:
            columns = _columns(entity)
            actions = (["Edit"] if update is not None else []) + (
                ["Delete"] if delete is not None else [])  # fmt: skip
            # What else can be done to one record: POST /leaves/{id}/approve is "Approve".
            extra = [
                label_of(str(e.get("path")).rstrip("/").rsplit("/", 1)[-1])
                for e in owned
                if e.get("method") == "POST"
                and "{" in str(e.get("path"))
                and slug(str(e.get("path")).rstrip("/").rsplit("/", 1)[-1]) not in collections
                and not str(e.get("path")).rstrip("/").endswith("}")
            ]
            screens.append(
                {"id": f"{base}-detail", "title": f"{noun} details", "module": name,
                 "pattern": "detail",
                 "fields": [{**c, "required": False, "value": sample(c["name"], c["type"], 0)}
                            for c in columns],
                 "actions": [*actions, *extra][:6], "back": first,
                 "edits": f"{base}-form" if update is not None else None,
                 "source": str(show.get("id"))}
            )  # fmt: skip
            first = first or f"{base}-detail"
        if first is not None:
            navigation.append({"label": label_of(name), "screen": first})
    for page_ in model.get("screens") or []:
        screen_id = f"page-{slug(str(page_.get('id') or page_.get('title')))}"
        fields = [
            {"name": str(f.get("name") or f.get("label") or "field"),
             "label": str(f.get("label") or label_of(str(f.get("name") or "field"))),
             "type": field_type(str(f.get("name") or ""), None, f.get("type")),
             "required": bool(f.get("required"))}
            for f in page_.get("fields") or []
        ][:MAX_FIELDS]  # fmt: skip
        actions = [str(a.get("label") or a.get("target") or "Submit")
                   for a in page_.get("actions") or []][:4]  # fmt: skip
        screens.append(
            {"id": screen_id, "title": str(page_.get("title") or page_.get("heading") or "Page"),
             "module": None, "pattern": "form" if fields else "page", "fields": fields,
             "actions": actions, "text": str(page_.get("heading") or ""),
             "source": str(page_.get("id") or "")}
        )  # fmt: skip
        navigation.append({"label": screens[-1]["title"], "screen": screen_id})
    return {"screens": screens[:MAX_SCREENS], "navigation": navigation, "approximate": False}


def _from_index(facts: Mapping[str, Any]) -> dict[str, Any]:
    groups: dict[str, list[str]] = {}
    for entry in (facts.get("index") or {}).get("endpoints") or []:
        text = str(entry.get("name") if isinstance(entry, Mapping) else entry)
        path = text.split(" ", 1)[-1]
        segments = [s for s in path.split("/") if s and s not in {"api", "v1", "v2"}]
        if segments and "{" not in segments[0]:
            groups.setdefault(segments[0], []).append(text)
    columns = [{"name": "name", "label": "Name", "type": "text"},
               {"name": "status", "label": "Status", "type": "text"},
               {"name": "updated_at", "label": "Updated", "type": "date"}]  # fmt: skip
    screens = [
        {"id": f"{slug(name)}-list", "title": label_of(name), "module": name, "pattern": "list",
         "columns": columns,
         "rows": [[sample(c["name"], c["type"], r) for c in columns] for r in range(SAMPLE_ROWS)],
         "actions": [], "opens": None, "creates": None, "source": ", ".join(routes[:3])}
        for name, routes in sorted(groups.items())
    ][:MAX_SCREENS]  # fmt: skip
    return {
        "screens": screens,
        "navigation": [{"label": s["title"], "screen": s["id"]} for s in screens],
        "approximate": True,
    }


# --- proposed changes --------------------------------------------------------------------------


def clean_operation(raw: Mapping[str, Any], known: Sequence[str]) -> dict[str, Any] | None:
    """An operation a screen change may carry, checked: a known kind, on a screen that exists
    (or a new one), with only the fields that kind has. None when it is not one."""
    op = str(raw.get("op") or "")
    if op not in OPERATIONS:
        return None
    if op == "add_screen":
        given = raw.get("screen")
        screen: Mapping[str, Any] = given if isinstance(given, Mapping) else {}
        title = str(screen.get("title") or "").strip()[:120]
        pattern = screen.get("pattern")
        if not title or pattern not in PATTERNS:
            return None
        return {
            "op": op,
            "screen": {
                "id": f"new-{slug(title)}", "title": title, "module": None, "pattern": pattern,
                "fields": _fields(screen.get("fields")), "columns": _fields(screen.get("columns")),
                "actions": _labels(screen.get("actions")),
                "stats": _labels(screen.get("stats"), 6),
                "text": str(screen.get("text") or "")[:600],
            },
        }  # fmt: skip
    target = str(raw.get("screen") or "")
    if target not in known:
        return None
    if op == "remove_screen":
        return {"op": op, "screen": target}
    if op in {"add_field", "add_column"}:
        given_field = raw.get("field")
        if not (
            isinstance(given_field, Mapping)
            and (given_field.get("name") or given_field.get("label"))
        ):
            # Named beside the operation instead of inside ``field``: the same thing was meant.
            given_field = {"name": raw.get("name"), "label": raw.get("label")}
        fields = _fields([given_field])
        return {"op": op, "screen": target, "field": fields[0]} if fields else None
    if op in {"remove_field", "remove_column"}:
        name = str(raw.get("name") or "").strip()[:80]
        return {"op": op, "screen": target, "name": name} if name else None
    if op in {"add_action", "remove_action"}:
        labels = _labels([raw.get("label")])
        return {"op": op, "screen": target, "label": labels[0]} if labels else None
    text = str(raw.get("text") or "").strip()[:400]
    return {"op": "note", "screen": target, "text": text} if text else None


def _fields(raw: Any) -> list[dict[str, Any]]:
    out = []
    for entry in raw if isinstance(raw, list) else []:
        if not isinstance(entry, Mapping):
            continue
        name = slug(str(entry.get("name") or entry.get("label") or "")).replace("-", "_")
        if not name or name == "screen":
            continue
        kind = entry.get("type") if entry.get("type") in FIELD_TYPES else field_type(name)
        out.append({"name": name, "label": str(entry.get("label") or label_of(name))[:80],
                    "type": kind, "required": bool(entry.get("required"))})  # fmt: skip
    return out[:MAX_FIELDS]


def _labels(raw: Any, limit: int = 6) -> list[str]:
    return [str(v).strip()[:60] for v in (raw if isinstance(raw, list) else [])
            if str(v or "").strip()][:limit]  # fmt: skip


def counted(changes: Sequence[Item]) -> list[Item]:
    """The screen changes a prototype shows: the ones a person has not rejected or deferred."""
    return [c for c in changes if c.kind == "screen_change"
            and c.status not in {"rejected", "deferred"}]  # fmt: skip


def proposed(base: Mapping[str, Any], changes: Sequence[Item]) -> dict[str, Any]:
    """``base`` with the operations of ``changes`` applied, each changed screen marked with the
    change that touched it. A change on a screen an earlier change removed is skipped."""
    # A deep copy: an operation appends to a screen's own lists, and the screens as they are
    # must stay as they are for the next request.
    screens = [{**copy.deepcopy(dict(s)), "changes": []} for s in base["screens"]]
    navigation = [dict(n) for n in base["navigation"]]
    by_id = {s["id"]: s for s in screens}

    def mark(screen: dict[str, Any], change: Item, variant: str) -> None:
        screen["changes"].append({"item": change.key, "title": change.title,
                                  "source": change.data.get("source")})  # fmt: skip
        screen["variant"] = "new" if screen.get("variant") == "new" else variant

    for change in counted(changes):
        operation = change.data.get("operation") or {}
        op = operation.get("op")
        if op == "add_screen":
            added: dict[str, Any] = {**operation["screen"], "changes": [], "variant": "new"}
            if added["id"] in by_id:
                continue
            added["rows"] = [
                [sample(c["name"], c["type"], r) for c in added.get("columns") or []]
                for r in range(SAMPLE_ROWS)
            ]
            mark(added, change, "new")
            screens.append(added)
            by_id[added["id"]] = added
            navigation.append({"label": added["title"], "screen": added["id"]})
            continue
        found = by_id.get(str(operation.get("screen")))
        if found is None:
            continue
        screen = found
        if op == "remove_screen":
            screens.remove(screen)
            del by_id[screen["id"]]
            navigation[:] = [n for n in navigation if n["screen"] != screen["id"]]
            continue
        if op == "add_field":
            screen.setdefault("fields", []).append({**operation["field"], "added": True})
        elif op == "remove_field":
            screen["fields"] = [f for f in screen.get("fields") or []
                                if f["name"] != operation["name"]]  # fmt: skip
        elif op == "add_column":
            screen.setdefault("columns", []).append({**operation["field"], "added": True})
            kind = operation["field"]["type"]
            for number, row in enumerate(screen.get("rows") or []):
                row.append(sample(operation["field"]["name"], kind, number))
        elif op == "remove_column":
            names = [c["name"] for c in screen.get("columns") or []]
            if operation["name"] in names:
                at = names.index(operation["name"])
                screen["columns"].pop(at)
                for row in screen.get("rows") or []:
                    if at < len(row):
                        row.pop(at)
        elif op == "add_action":
            screen.setdefault("actions", []).append(operation["label"])
            screen.setdefault("added_actions", []).append(operation["label"])
        elif op == "remove_action":
            screen["actions"] = [a for a in screen.get("actions") or []
                                 if a != operation["label"]]  # fmt: skip
        elif op == "note":
            screen.setdefault("notes", []).append(operation["text"])
        mark(screen, change, "changed")
    return {"screens": screens, "navigation": navigation,
            "approximate": bool(base.get("approximate"))}  # fmt: skip


def summary(base: Mapping[str, Any], shown: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "screens_today": len(base["screens"]),
        "screens_proposed": len(shown["screens"]),
        "new": sum(1 for s in shown["screens"] if s.get("variant") == "new"),
        "changed": sum(1 for s in shown["screens"] if s.get("variant") == "changed"),
        "removed": len({s["id"] for s in base["screens"]} - {s["id"] for s in shown["screens"]}),
        "approximate": bool(base.get("approximate")),
    }


# --- drawing -----------------------------------------------------------------------------------


@cache
def kit_css() -> str:
    """The starter kit's design system as the application gets it, without its theme and UI
    style (added per page) and without its fonts (a prototype uses the system's)."""
    root = kits.KITS_ROOT / kits.FASTAPI_REACT / "frontend" / "src" / "styles"
    return "\n".join((root / name).read_text(encoding="utf-8") for name in _KIT_STYLES)


# What only the prototype needs: showing one screen at a time without a script, and marking
# what a change touched. Colours come from the theme's tokens.
PROTOTYPE_CSS = """
.proto-screen { display: none; }
.proto-screen:target { display: block; }
.proto-screens:not(:has(.proto-screen:target)) > .proto-screen:first-child { display: block; }
.proto-topnav { display: flex; gap: var(--space-2); flex-wrap: wrap; align-items: center; }
.proto-changes { margin: 0 0 var(--space-4); padding: var(--space-3) var(--space-4);
  border: 1px dashed var(--color-primary); border-radius: var(--radius); }
.proto-changes ul { margin: var(--space-1) 0 0; padding-left: var(--space-5); }
.proto-added { outline: 2px dashed var(--color-primary); outline-offset: 2px; }
.proto-detail { display: grid; grid-template-columns: minmax(8rem, 14rem) 1fr;
  gap: var(--space-2) var(--space-4); margin: 0; }
.proto-detail dt { color: var(--color-text-muted); }
.proto-detail dd { margin: 0; }
.proto-banner { padding: var(--space-2) var(--space-4); font-size: var(--text-sm);
  background: var(--color-surface-muted, var(--color-surface));
  border-bottom: 1px solid var(--divider); }
a.btn { text-decoration: none; }
"""


def _e(value: Any) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def _control(field: Mapping[str, Any]) -> str:
    name, kind = _e(field["name"]), field.get("type") or "text"
    required = " *" if field.get("required") else ""
    added = " proto-added" if field.get("added") else ""
    label = f'<label class="field-label" for="f-{name}">{_e(field["label"])}{required}</label>'
    if kind == "textarea":
        control = f'<textarea class="textarea" id="f-{name}" rows="3"></textarea>'
    elif kind == "checkbox":
        control = f'<input type="checkbox" id="f-{name}">'
    else:
        typed = kind if kind in {"number", "email", "date", "password"} else "text"
        control = f'<input class="input" type="{typed}" id="f-{name}">'
    return f'<div class="field{added}">{label}{control}</div>'


def _action(label: str, target: str | None, primary: bool, added: bool = False) -> str:
    cls = "btn btn-primary" if primary else "btn btn-secondary"
    cls += " proto-added" if added else ""
    if target:
        return f'<a class="{cls}" href="#{_e(target)}">{_e(label)}</a>'
    return f'<button type="button" class="{cls}">{_e(label)}</button>'


def _screen_html(screen: Mapping[str, Any]) -> str:
    pattern = screen.get("pattern")
    added_actions = set(screen.get("added_actions") or [])
    actions = list(screen.get("actions") or [])
    targets = {"new": screen.get("creates"), "edit": screen.get("edits"),
               "cancel": screen.get("back"), "save": screen.get("back")}  # fmt: skip

    def target_of(label: str) -> str | None:
        word = label.split(" ", 1)[0].lower()
        return targets.get(word)

    parts = ['<div class="page-header"><div>']
    if screen.get("back"):
        parts.append(f'<a class="page-back" href="#{_e(screen["back"])}">Back</a>')
    parts.append(f"<h1>{_e(screen['title'])}</h1>")
    if screen.get("text"):
        parts.append(f'<p class="page-description">{_e(screen["text"])}</p>')
    parts.append("</div>")
    if pattern in {"list", "detail", "dashboard"} and actions:
        parts.append('<div class="page-actions">')
        parts += [_action(a, target_of(a), n == 0, a in added_actions)
                  for n, a in enumerate(actions)]  # fmt: skip
        parts.append("</div>")
    parts.append("</div>")
    changes = screen.get("changes") or []
    if changes:
        kind = "New screen" if screen.get("variant") == "new" else "Changed"
        parts.append(f'<div class="proto-changes"><span class="badge badge-primary">{kind}</span>'
                     "<ul>")  # fmt: skip
        parts += [f"<li><strong>{_e(c['item'])}</strong> {_e(c['title'])}</li>" for c in changes]
        parts.append("</ul></div>")
    for note in screen.get("notes") or []:
        parts.append(f'<p class="proto-changes">{_e(note)}</p>')
    if pattern == "dashboard":
        parts.append('<div class="grid grid-stats">')
        for number, stat in enumerate(screen.get("stats") or []):
            parts.append(
                f'<div class="stat-card"><div><p class="stat-label">{_e(stat)}</p>'
                f'<p class="stat-value">{(number + 2) * 17}</p></div></div>'
            )
        parts.append("</div>")
    if pattern in {"list", "dashboard"} and screen.get("columns"):
        parts.append('<div class="card"><div class="table-wrap"><table class="table"><thead><tr>')
        parts += [
            f'<th class="{"proto-added" if c.get("added") else ""}">{_e(c["label"])}</th>'
            for c in screen["columns"]
        ]
        parts.append("</tr></thead><tbody>")
        for row in screen.get("rows") or []:
            opens = screen.get("opens")
            cells = [
                f'<td><a href="#{_e(opens)}">{_e(v)}</a></td>' if n == 0 and opens
                else f"<td>{_e(v)}</td>"
                for n, v in enumerate(row)
            ]  # fmt: skip
            parts.append("<tr>" + "".join(cells) + "</tr>")
        parts.append("</tbody></table></div></div>")
    if pattern == "form":
        parts.append('<div class="card"><div class="card-body"><form class="form">')
        parts += [_control(f) for f in screen.get("fields") or []]
        parts.append('<div class="form-actions">')
        parts += [_action(a, target_of(a), n == 0, a in added_actions)
                  for n, a in enumerate(actions or ["Save"])]  # fmt: skip
        parts.append("</div></form></div></div>")
    if pattern == "detail":
        parts.append('<div class="card"><div class="card-body"><dl class="proto-detail">')
        for field in screen.get("fields") or []:
            added = ' class="proto-added"' if field.get("added") else ""
            value = field.get("value") or sample(field["name"], field.get("type") or "text", 0)
            parts.append(f"<dt{added}>{_e(field['label'])}</dt><dd>{_e(value)}</dd>")
        parts.append("</dl></div></div>")
    return "".join(parts)


def page(
    spec: Mapping[str, Any],
    *,
    title: str,
    theme: themes.Theme | str | None = None,
    style: str | None = None,
    mode: str = "light",
    layout: str = "sidebar",
    banner: str = "",
) -> str:
    """``spec`` as one HTML document in the kit's design system: the theme's tokens, the UI
    style's layer, a shell in ``layout`` and every screen, one shown at a time."""
    chosen_theme = theme if isinstance(theme, themes.Theme) else themes.get(theme)
    chosen_style = styles.get(style)
    css = "\n".join([kit_css(), themes.css(chosen_theme), styles.css(chosen_style), PROTOTYPE_CSS])
    links = "".join(
        f'<a class="nav-link" href="#{_e(n["screen"])}">{_e(n["label"])}</a>'
        for n in spec["navigation"]
    )
    screens = (
        "".join(
            f'<section class="proto-screen" id="{_e(s["id"])}" aria-label="{_e(s["title"])}">'
            f"{_screen_html(s)}</section>"
            for s in spec["screens"]
        )
        or '<section class="proto-screen"><p>No screen could be read from the code.</p></section>'
    )
    note = f'<div class="proto-banner">{_e(banner)}</div>' if banner else ""
    brand = f'<span class="brand"><span class="brand-name">{_e(title)}</span></span>'
    if layout == "topnav":
        shell = (
            f'<div class="main"><header class="topbar">{brand}'
            f'<nav class="proto-topnav" aria-label="Main navigation">{links}</nav></header>'
            f'{note}<main class="content proto-screens">{screens}</main></div>'
        )
    else:
        shell = (
            f'<div class="shell"><aside class="sidebar" aria-label="Main navigation">{brand}'
            f'<nav class="nav"><div class="nav-group">{links}</div></nav></aside>'
            f'<div class="main"><header class="topbar"><span class="topbar-title">{_e(title)}'
            f'</span></header>{note}<main class="content proto-screens">{screens}</main>'
            "</div></div>"
        )
    theme_attr = ' data-theme="dark"' if mode == "dark" else ""
    return (
        f'<!doctype html><html lang="en"{theme_attr} data-style="{_e(chosen_style.key)}">'
        f'<head><meta charset="utf-8"><meta name="viewport" content="width=device-width, '
        f'initial-scale=1"><title>{_e(title)}</title><style>{css}</style></head>'
        f"<body>{shell}</body></html>"
    )
