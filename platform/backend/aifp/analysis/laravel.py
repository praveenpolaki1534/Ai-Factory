"""Laravel source into the AppModel (15 §5.2, static half; mapping catalogue 15 §7.1).

What is read, and from where:

- **Routes**: ``routes/web.php`` and ``routes/api.php`` (``/api`` prefix, or ``apiPrefix`` from
  ``bootstrap/app.php``). ``Route::<verb>``, ``match``, ``any``, ``view``, ``redirect``,
  ``resource``/``apiResource`` (with ``only``/``except``), and groups with ``prefix``,
  ``middleware``, ``controller`` and ``name`` (chained or as a group array).
- **Controllers** (PSR-4 ``App\\`` → ``app/``): each action's line, its FormRequest, inline
  ``$request->validate([...])`` rules, ``$this->authorize(ability, …)`` calls and the jobs it
  dispatches.
- **Models** (``extends Model``/``Authenticatable``): table, fillable, hidden, casts (``hashed``
  marks a password hash), soft deletes and relations.
- **Migrations**: ``Schema::create``/``Schema::table`` columns with types, nullability,
  defaults, unique/index and foreign keys (``foreignId()->constrained()``).
- **FormRequests**, **policies** (``app/Policies``), **jobs** (``ShouldQueue``, and schedules
  in ``routes/console.php``), **auth** (Sanctum, session, the bcrypt cost) and ``.env.example``.

What it cannot see statically is a gap, not a guess: routes registered in a loop or from
config, other route files, non-literal paths, validation rules built in code.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from aifp.analysis import views
from aifp.analysis.appmodel import AppModel, laravel_rules_schema, provenance
from aifp.analysis.source import (
    Source,
    array_items,
    close_of,
    files,
    literal,
    load,
    plural,
    singular,
    snake,
    split_top,
    strings_in,
)

EXTRACTOR = "static_laravel"
VERBS = {"get", "post", "put", "patch", "delete", "options"}
RESOURCE_ACTIONS: dict[str, tuple[str, str]] = {
    "index": ("GET", ""),
    "create": ("GET", "/create"),
    "store": ("POST", ""),
    "show": ("GET", "/{param}"),
    "edit": ("GET", "/{param}/edit"),
    "update": ("PUT", "/{param}"),
    "destroy": ("DELETE", "/{param}"),
}
API_ACTIONS = ("index", "store", "show", "update", "destroy")
# Tables the framework itself creates and owns (sessions, queues, cache, tokens).
FRAMEWORK_TABLES = frozenset(
    {"password_reset_tokens", "password_resets", "sessions", "cache", "cache_locks", "jobs",
     "job_batches", "failed_jobs", "personal_access_tokens", "migrations", "notifications"}
)  # fmt: skip
SECRET = re.compile(r"(KEY|SECRET|PASSWORD|TOKEN|PASS)$")
_CALL = re.compile(r"\s*(\w+)\s*\(")
_ARROW = re.compile(r"\s*->")
_USE = re.compile(r"^\s*use\s+([\w\\]+)(?:\s+as\s+(\w+))?\s*;", re.M)
_CLASS = re.compile(r"\bclass\s+(\w+)(?:\s+extends\s+([\w\\]+))?(?:\s+implements\s+([\w\\,\s]+))?")
_FUNCTION = r"\bfunction\s+{name}\s*\("
_RELATION = re.compile(
    r"function\s+(\w+)\s*\([^)]*\)[^{]*\{\s*return\s+\$this->"
    r"(hasOne|hasMany|belongsTo|belongsToMany|morphMany|morphOne|morphTo|hasManyThrough)"
    r"\(\s*(?:([\w\\]+)::class)?(?:\s*,\s*'(\w+)')?"
)
_RELATION_KIND = {
    "hasOne": "one_to_one",
    "hasMany": "one_to_many",
    "belongsTo": "many_to_one",
    "belongsToMany": "many_to_many",
    "morphMany": "polymorphic_one_to_many",
    "morphOne": "polymorphic_one_to_one",
    "morphTo": "polymorphic_many_to_one",
    "hasManyThrough": "one_to_many_through",
}


@dataclass(frozen=True, slots=True)
class _Ctx:
    prefix: tuple[str, ...] = ()
    middleware: tuple[str, ...] = ()
    controller: str | None = None
    name: str = ""


@dataclass(frozen=True, slots=True)
class _Call:
    name: str
    args: str
    start: int  # index of the first character inside the parentheses


@dataclass
class _Route:
    method: str
    path: str
    controller: str | None  # short or fully qualified class name, as written
    action: str | None  # method name, "__invoke", or None for a closure / view / redirect
    kind: str  # controller | closure | view | redirect
    middleware: tuple[str, ...]
    name: str | None
    ref: str
    uses: dict[str, str] = field(default_factory=dict)


# --- detection ---------------------------------------------------------------------------------


def detect(root: Path) -> dict[str, Any] | None:
    """Laravel when composer.json requires ``laravel/framework``; its major version."""
    try:
        composer = json.loads((root / "composer.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    require = composer.get("require") or {}
    constraint = require.get("laravel/framework")
    if not isinstance(constraint, str):
        return None
    version = re.search(r"\d+", constraint)
    return {
        "stack": "laravel",
        "language": "php",
        "version": version.group(0) if version else None,
        "package_manager": "composer",
        "evidence": ["composer.json", *(["artisan"] if (root / "artisan").is_file() else [])],
        "packages": sorted(k for k in require if "/" in k),
    }


# --- routes ------------------------------------------------------------------------------------


def _chain(text: str, i: int) -> tuple[list[_Call], int]:
    """The calls of a chain starting at ``text[i]`` (``get(...)->name(...)``) and where it ends."""
    calls: list[_Call] = []
    while True:
        m = _CALL.match(text, i)
        if m is None:
            break
        open_ = m.end() - 1
        close = close_of(text, open_)
        calls.append(_Call(m.group(1), text[open_ + 1 : close], open_ + 1))
        i = close + 1
        arrow = _ARROW.match(text, i)
        if arrow is None:
            break
        i = arrow.end()
    return calls, i


def _class_name(expr: str) -> str | None:
    m = re.fullmatch(r"\s*\\?([\w\\]+)::class\s*", expr)
    return m.group(1) if m else None


def _with_attrs(ctx: _Ctx, calls: list[_Call]) -> _Ctx:
    for call in calls:
        args = split_top(call.args)
        if call.name == "prefix" and args:
            value = literal(args[0])
            if value is not None:
                ctx = replace(ctx, prefix=(*ctx.prefix, value))
        elif call.name == "middleware" and args:
            ctx = replace(ctx, middleware=(*ctx.middleware, *strings_in(call.args)))
        elif call.name == "withoutMiddleware":
            removed = set(strings_in(call.args))
            ctx = replace(ctx, middleware=tuple(m for m in ctx.middleware if m not in removed))
        elif call.name == "controller" and args:
            ctx = replace(ctx, controller=_class_name(args[0]) or ctx.controller)
        elif call.name in {"name", "as"} and args:
            ctx = replace(ctx, name=ctx.name + (literal(args[0]) or ""))
    return ctx


def _group_array(expr: str, ctx: _Ctx) -> _Ctx:
    """``Route::group(['prefix' => 'admin', 'middleware' => ['auth']], …)``."""
    for key, value in array_items(expr):
        if key == "prefix" and literal(value) is not None:
            ctx = replace(ctx, prefix=(*ctx.prefix, literal(value) or ""))
        elif key == "middleware":
            ctx = replace(ctx, middleware=(*ctx.middleware, *strings_in(value)))
        elif key in {"as", "name"} and literal(value) is not None:
            ctx = replace(ctx, name=ctx.name + (literal(value) or ""))
        elif key == "controller":
            ctx = replace(ctx, controller=_class_name(value) or ctx.controller)
    return ctx


def _closure_body(text: str, start: int, end: int) -> tuple[int, int] | None:
    m = re.compile(r"\b(function|fn)\b").search(text, start, end)
    if m is None:
        return None
    brace = text.find("{", m.end(), end)
    if brace < 0:
        return None
    return brace + 1, close_of(text, brace)


def _join(*parts: str) -> str:
    segments = [s for p in parts for s in p.strip("/").split("/") if s]
    return "/" + "/".join(segments)


def _handler(expr: str | None, ctx: _Ctx) -> tuple[str | None, str | None, str]:
    """(controller, action, kind) of a route's action argument."""
    if expr is None:
        return None, None, "closure"
    text = expr.strip()
    if text.startswith(("function", "fn", "static")):
        return None, None, "closure"
    items = array_items(text)
    if len(items) == 2 and items[0][0] is None:
        cls, action = _class_name(items[0][1]), literal(items[1][1])
        if cls and action:
            return cls, action, "controller"
    value = literal(text)
    if value is not None:
        if "@" in value:
            cls, _, action = value.partition("@")
            return cls, action, "controller"
        if ctx.controller:  # Route::controller(X::class)->group(fn () => Route::get('/', 'index'))
            return ctx.controller, value, "controller"
    cls = _class_name(text)
    if cls:
        return cls, "__invoke", "controller"
    return None, None, "closure"


def _routes(
    src: Source, start: int, end: int, ctx: _Ctx, out: list[_Route], model: AppModel
) -> None:
    pattern = re.compile(r"\bRoute::")
    i = start
    while True:
        m = pattern.search(src.text, i, end)
        if m is None:
            return
        calls, stop = _chain(src.text, m.end())
        i = max(stop, m.end())
        if not calls:
            continue
        names = [c.name for c in calls]
        if "group" in names:
            group = calls[names.index("group")]
            local = _with_attrs(ctx, calls[: names.index("group")])
            args = split_top(group.args)
            if len(args) == 2:
                local = _group_array(args[0], local)
            body = _closure_body(src.text, group.start, group.start + len(group.args))
            if body is None:
                model.gap(src.ref(m.start()), "a route group whose routes are not in a closure")
            else:
                _routes(src, body[0], body[1], local, out, model)
            continue
        verb = next(
            (c for c in calls if c.name in VERBS | {"match", "any", "view", "redirect",
                                                    "permanentRedirect", "resource",
                                                    "apiResource"}),
            None,
        )  # fmt: skip
        if verb is None:
            if names[0] not in {"pattern", "model", "bind", "middlewareGroup", "aliasMiddleware"}:
                model.gap(src.ref(m.start()), f"Route::{names[0]} is not read statically")
            continue
        local = _with_attrs(ctx, [c for c in calls if c is not verb])
        args = split_top(verb.args)
        ref = src.ref(m.start())
        if verb.name in {"resource", "apiResource"}:
            _resource(verb, calls, args, local, ref, out, model)
            continue
        methods: list[str]
        if verb.name == "match":
            methods = [s.upper() for s in strings_in(args[0])] if args else []
            path_arg, action_arg = (
                (args[1] if len(args) > 1 else None),
                (args[2] if len(args) > 2 else None),
            )
        else:
            methods = ["ANY"] if verb.name == "any" else [
                "GET" if verb.name in {"view", "redirect", "permanentRedirect"}
                else verb.name.upper()
            ]  # fmt: skip
            path_arg = args[0] if args else None
            action_arg = args[1] if len(args) > 1 else None
        path = literal(path_arg) if path_arg is not None else None
        if path is None:
            model.gap(ref, "a route whose path is not a literal string")
            continue
        if verb.name == "view":
            controller, action, kind = None, literal(action_arg or "") or None, "view"
        elif verb.name in {"redirect", "permanentRedirect"}:
            controller, action, kind = None, literal(action_arg or "") or None, "redirect"
        else:
            controller, action, kind = _handler(action_arg, local)
        route_name = next((literal(split_top(c.args)[0]) for c in calls
                           if c.name == "name" and c.args.strip()), None)  # fmt: skip
        for method in methods:
            out.append(
                _Route(method, _join(*local.prefix, path), controller, action, kind,
                       local.middleware, (local.name + route_name) if route_name else None, ref)
            )  # fmt: skip


def _resource(
    verb: _Call,
    calls: list[_Call],
    args: list[str],
    ctx: _Ctx,
    ref: str,
    out: list[_Route],
    model: AppModel,
) -> None:
    name = literal(args[0]) if args else None
    controller = _class_name(args[1]) if len(args) > 1 else None
    if name is None or controller is None:
        model.gap(ref, "a resource route without a literal name and controller class")
        return
    actions = list(API_ACTIONS if verb.name == "apiResource" else RESOURCE_ACTIONS)
    for call in calls:
        if call.name == "only":
            actions = [a for a in actions if a in strings_in(call.args)]
        elif call.name == "except":
            actions = [a for a in actions if a not in strings_in(call.args)]
    segments = name.split(".")  # 'posts.comments' nests: /posts/{post}/comments/{comment}
    base = (
        "/".join(f"{s}/{{{singular(s).replace('-', '_')}}}" for s in segments[:-1])
        + ("/" if len(segments) > 1 else "")
        + segments[-1]
    )
    param = singular(segments[-1]).replace("-", "_")
    for action in actions:
        method, suffix = RESOURCE_ACTIONS[action]
        path = _join(*ctx.prefix, base + suffix.replace("param", param))
        route_name = f"{ctx.name}{name}.{action}"
        out.append(_Route(method, path, controller, action, "controller", ctx.middleware,
                          route_name, ref))  # fmt: skip
        if action == "update":
            out.append(_Route("PATCH", path, controller, action, "controller", ctx.middleware,
                              route_name, ref))  # fmt: skip


# --- PHP classes -------------------------------------------------------------------------------


def _uses(src: Source) -> dict[str, str]:
    found: dict[str, str] = {}
    for m in _USE.finditer(src.text):
        fqn = m.group(1).lstrip("\\")
        found[m.group(2) or fqn.rsplit("\\", 1)[-1]] = fqn
    return found


def _namespace(src: Source) -> str:
    m = re.search(r"^\s*namespace\s+([\w\\]+)\s*;", src.text, re.M)
    return m.group(1) if m else ""


def _fqn(name: str, uses: dict[str, str], namespace: str) -> str:
    if "\\" in name:
        return name.lstrip("\\")
    if name in uses:
        return uses[name]
    return f"{namespace}\\{name}" if namespace else name


def _path_of(fqn: str) -> str:
    """PSR-4 for a Laravel app: ``App\\Http\\X`` → ``app/Http/X.php``."""
    head, _, rest = fqn.partition("\\")
    if head == "App":
        return "app/" + rest.replace("\\", "/") + ".php"
    return fqn.replace("\\", "/") + ".php"


def _method(src: Source, name: str) -> tuple[int, str, str] | None:
    """(start index, parameter text, body text) of a method."""
    m = re.search(_FUNCTION.format(name=re.escape(name)), src.text)
    if m is None:
        return None
    open_ = m.end() - 1
    close = close_of(src.text, open_)
    brace = src.text.find("{", close)
    semicolon = src.text.find(";", close)
    if brace < 0 or (0 <= semicolon < brace):
        return m.start(), src.text[open_ + 1 : close], ""
    return m.start(), src.text[open_ + 1 : close], src.text[brace + 1 : close_of(src.text, brace)]


def _rules(expr: str) -> dict[str, list[str]]:
    """Laravel rules from an array literal: ``'f' => 'a|b'`` or ``'f' => ['a', 'b', Rule::…]``."""
    rules: dict[str, list[str]] = {}
    for key, value in array_items(expr):
        if key is None:
            continue
        text = literal(value)
        if text is not None:
            rules[key] = [r for r in text.split("|") if r]
            continue
        items = array_items(value)
        rules[key] = [literal(v) or v.strip() for _, v in items] if items else [value.strip()]
    return rules


def _return_array(body: str) -> str | None:
    m = re.search(r"\breturn\s*(\[|array\()", body)
    if m is None:
        return None
    open_ = m.end() - 1
    close = close_of(body, open_)
    return body[m.start(1) : close + 1]


# --- migrations --------------------------------------------------------------------------------


def _column(call: _Call, modifiers: list[_Call]) -> list[dict[str, Any]]:
    """The field(s) one ``$table->type(...)`` statement declares."""
    args = split_top(call.args)
    name = literal(args[0]) if args else None
    kind = call.name
    fields: list[dict[str, Any]] = []
    if kind in {"id", "bigIncrements", "increments"}:
        fields.append({"name": name or "id", "type": "integer", "pk": True,
                       "generated": "auto_increment", "nullable": False})  # fmt: skip
    elif kind in {"timestamps", "timestampsTz", "nullableTimestamps"}:
        fields += [{"name": n, "type": "datetime", "nullable": True}
                   for n in ("created_at", "updated_at")]  # fmt: skip
    elif kind in {"softDeletes", "softDeletesTz"}:
        fields.append({"name": name or "deleted_at", "type": "datetime", "nullable": True,
                       "semantic": "soft_delete"})  # fmt: skip
    elif kind == "rememberToken":
        fields.append({"name": "remember_token", "type": "string", "max_length": 100,
                       "nullable": True})  # fmt: skip
    elif kind in {"morphs", "nullableMorphs"} and name:
        fields += [
            {"name": f"{name}_id", "type": "integer", "nullable": kind != "morphs"},
            {"name": f"{name}_type", "type": "string", "nullable": kind != "morphs"},
        ]
    elif name is not None:
        field_: dict[str, Any] = {"name": name, "nullable": False}
        if kind in {"string", "char"}:
            field_["type"] = "string"
            field_["max_length"] = int(args[1]) if len(args) > 1 and args[1].isdigit() else 255
        elif kind in {"text", "mediumText", "longText", "tinyText"}:
            field_["type"] = "text"
        elif kind in {
            "integer",
            "bigInteger",
            "smallInteger",
            "tinyInteger",
            "unsignedInteger",
            "unsignedBigInteger",
            "foreignId",
            "unsignedTinyInteger",
            "mediumInteger",
        }:
            field_["type"] = "integer"
        elif kind in {"decimal", "unsignedDecimal", "double", "float"}:
            field_["type"] = "decimal" if "ecimal" in kind else "float"
            if len(args) > 2 and args[1].isdigit() and args[2].isdigit():
                field_["precision"], field_["scale"] = int(args[1]), int(args[2])
        elif kind == "boolean":
            field_["type"] = "boolean"
        elif kind in {"timestamp", "dateTime", "timestampTz", "dateTimeTz"}:
            field_["type"] = "datetime"
        elif kind == "date":
            field_["type"] = "date"
        elif kind == "time":
            field_["type"] = "time"
        elif kind in {"json", "jsonb"}:
            field_["type"] = "json"
        elif kind in {"uuid", "foreignUuid"}:
            field_["type"] = "uuid"
        elif kind == "enum":
            field_["type"] = "string"
            field_["enum"] = strings_in(args[1]) if len(args) > 1 else []
        elif kind == "binary":
            field_["type"] = "binary"
        else:
            field_["type"] = kind  # kept as written; the mapping step decides
        fields.append(field_)
    for mod in modifiers:
        margs = split_top(mod.args)
        for f in fields:
            if mod.name == "nullable":
                f["nullable"] = not (margs and margs[0].lower() == "false")
            elif mod.name == "unique":
                f["unique"] = True
            elif mod.name == "index":
                f["indexed"] = True
            elif mod.name == "primary":
                f["pk"] = True
            elif mod.name == "default" and margs:
                f["default"] = literal(margs[0]) if literal(margs[0]) is not None else margs[0]
            elif mod.name in {"constrained", "references"}:
                target = literal(margs[0]) if margs else None
                f["references"] = {"table": target or plural(f["name"].removesuffix("_id")),
                                   "column": "id"}  # fmt: skip
            elif mod.name == "on" and margs and "references" in f:
                f["references"]["table"] = literal(margs[0]) or f["references"]["table"]
            elif mod.name in {"cascadeOnDelete", "nullOnDelete", "restrictOnDelete"}:
                f.setdefault("references", {})["on_delete"] = {
                    "cascadeOnDelete": "cascade", "nullOnDelete": "set_null",
                    "restrictOnDelete": "restrict"}[mod.name]  # fmt: skip
            elif mod.name == "onDelete" and margs:
                f.setdefault("references", {})["on_delete"] = (literal(margs[0]) or "").replace(
                    " ", "_"
                )
    return fields


def _migrations(root: Path, model: AppModel) -> dict[str, dict[str, Any]]:
    """Tables by name: fields, indexes, unique constraints and the files that built them."""
    tables: dict[str, dict[str, Any]] = {}
    directory = root / "database" / "migrations"
    if not directory.is_dir():
        return tables
    for path in sorted(directory.glob("*.php")):
        src = load(root, path, hash_comments=True)
        if src is None:
            continue
        up = _method(src, "up")
        start = up[0] if up else 0
        for m in re.finditer(r"\bSchema::(create|table)\s*\(", src.text[start:]):
            at = start + m.end() - 1
            close = close_of(src.text, at)
            args = split_top(src.text[at + 1 : close])
            table = literal(args[0]) if args else None
            body = _closure_body(src.text, at + 1, close)
            if table is None or body is None:
                model.gap(src.ref(start + m.start()), "a schema change on a non-literal table")
                continue
            entry = tables.setdefault(
                table, {"fields": [], "indexes": [], "constraints": [], "refs": []}
            )
            entry["refs"].append(src.ref(start + m.start(), close))
            for statement in split_top(src.text[body[0] : body[1]], ";"):
                s = statement.strip()
                if not s.startswith("$table->"):
                    continue
                calls, _ = _chain(s, len("$table->"))
                if not calls:
                    continue
                first = calls[0]
                if first.name in {"index", "unique", "primary"} and first.args.lstrip().startswith(
                    ("[", "array(")
                ):
                    columns = strings_in(split_top(first.args)[0])
                    kind = "indexes" if first.name == "index" else "constraints"
                    entry[kind].append(
                        {"fields": columns}
                        if kind == "indexes"
                        else {"kind": first.name, "fields": columns}
                    )
                    continue
                if first.name in {"dropColumn", "dropColumns"}:
                    gone = set(strings_in(first.args))
                    entry["fields"] = [f for f in entry["fields"] if f["name"] not in gone]
                    continue
                if first.name.startswith("drop") or first.name in {"renameColumn", "foreign"}:
                    model.gap(src.ref(start + m.start()), f"$table->{first.name} is not applied")
                    continue
                for f in _column(first, calls[1:]):
                    entry["fields"] = [x for x in entry["fields"] if x["name"] != f["name"]]
                    entry["fields"].append(f)
    return tables


# --- the whole application ---------------------------------------------------------------------


def _api_prefix(root: Path) -> str:
    try:
        text = (root / "bootstrap" / "app.php").read_text(encoding="utf-8")
    except OSError:
        return "api"
    m = re.search(r"apiPrefix\s*:\s*['\"]([^'\"]*)['\"]", text)
    return m.group(1) if m else "api"


def extract(root: Path) -> dict[str, Any]:
    """The AppModel of the Laravel application at ``root``."""
    detected = detect(root) or {}
    model = AppModel(stack=f"laravel@{detected.get('version') or 'unknown'}")
    sources: dict[str, Source] = {}

    def source(rel: str) -> Source | None:
        if rel not in sources:
            path = root / rel
            loaded = load(root, path, hash_comments=True) if path.is_file() else None
            if loaded is None:
                return None
            sources[rel] = loaded
        return sources[rel]

    # Routes.
    routes: list[_Route] = []
    for name, prefix in (("web.php", ""), ("api.php", _api_prefix(root))):
        src = source(f"routes/{name}")
        if src is None:
            continue
        before = len(routes)
        _routes(src, 0, len(src.text), _Ctx(prefix=(prefix,) if prefix else ()), routes, model)
        for route in routes[before:]:
            route.uses = _uses(src)
    for path in sorted((root / "routes").glob("*.php")) if (root / "routes").is_dir() else []:
        if path.name not in {"web.php", "api.php", "console.php", "channels.php"}:
            model.gap(f"routes/{path.name}", "a route file Laravel does not load by default")

    # Models, tables and entities.
    tables = _migrations(root, model)
    entities_by_class = _models(root, model, source, tables)
    for table, entry in tables.items():
        if table in {e["table"] for e in model.entities}:
            continue
        target = model.framework_tables if table in FRAMEWORK_TABLES else model.entities
        name = "".join(p.title() for p in singular(table).split("_"))
        target.append(
            {
                "id": model.new_id("ENT" if target is model.entities else "TBL", name),
                "name": name,
                "table": table,
                "fields": entry["fields"],
                "relations": [],
                "constraints": entry["constraints"],
                "indexes": entry["indexes"],
                "provenance": provenance(entry["refs"], f"{EXTRACTOR}_migration", 0.9),
            }
        )
        if target is model.entities:
            model.gap(entry["refs"][0], f"table {table} has no Eloquent model", 0.8)

    _policies(root, model, source, entities_by_class)
    _jobs(root, model, source)
    _auth(root, model, detected)
    _config(root, model)

    # Endpoints, with what their controller actions validate, authorize and dispatch.
    referenced: set[tuple[str, str]] = set()
    for route in routes:
        _endpoint(route, model, source, referenced, entities_by_class)
    unmapped = _unrouted_actions(root, source, referenced)
    _screens(root, model)
    _sign_in(root, model)
    return model.to_dict(unmapped=unmapped)


_SEED_USER = re.compile(
    r"\bUser::(?:factory\(\)\s*->\s*)?(?:create|forceCreate|firstOrCreate)\(\s*\["
)
_SEED_FIELD = r"['\"]{name}['\"]\s*=>\s*(?:(?:Hash::make|bcrypt)\(\s*)?(['\"])([^'\"\\]*)\1"


def _sign_in(root: Path, model: AppModel) -> None:
    """How a user signs in (P6 slice 10), on the session scheme: the endpoint whose action calls
    ``Auth::attempt(`` with the fields it validates, the page in front of it, and the users the
    seeders create with literal credentials (``database/seeders``). A golden case signs the seeded
    user in on the source and on the target, so a source-format hash is proven to verify there."""
    scheme = next((s for s in model.auth_schemes if s["kind"] == "session"), None)
    if scheme is None:
        return
    for endpoint in model.endpoints:
        if endpoint["method"] != "POST":
            continue
        refs = endpoint["provenance"]["source_refs"]
        action = next((r for r in refs if "Controllers/" in r), None)
        if action is None or ":" not in action:
            continue
        path, _, span = action.rpartition(":")
        first, _, last = span.partition("-")
        lines = (root / path).read_text(encoding="utf-8", errors="replace").splitlines()
        body = "\n".join(lines[int(first) - 1 : int(last or first)])
        if "Auth::attempt(" not in body:
            continue
        wanted = (endpoint.get("request") or {}).get("schema_ref")
        schema = next((x for x in model.schemas if x["id"] == wanted), None)
        shape = (schema or {}).get("json_schema") or (schema or {}).get("schema") or {}
        names = list(shape.get("properties") or {})
        password = next((n for n in names if "password" in n), "password")
        identity = next((n for n in names if n != password and n not in {"remember"}), "email")
        page = next((e["path"] for e in model.endpoints
                     if e["method"] == "GET" and e["path"] == endpoint["path"]), None)  # fmt: skip
        scheme["sign_in"] = {
            "endpoint_id": endpoint["id"],
            "path": endpoint["path"],
            "page": page,
            "fields": {"identity": identity, "password": password},
        }
        break
    users = []
    seeders = root / "database" / "seeders"
    for file in sorted(seeders.glob("*.php")) if seeders.is_dir() else []:
        text = file.read_text(encoding="utf-8", errors="replace")
        for found in _SEED_USER.finditer(text):
            start = found.end() - 1
            array = text[start : close_of(text, start) + 1]
            email = re.search(_SEED_FIELD.format(name="email"), array)
            secret = re.search(_SEED_FIELD.format(name="password"), array)
            if email is None or secret is None:
                continue
            line = text.count("\n", 0, found.start()) + 1
            users.append({"identity": email.group(2), "password": secret.group(2),
                          "source_ref": f"{file.relative_to(root).as_posix()}:{line}"})  # fmt: skip
    if users:
        scheme["seed_users"] = users


def _screens(root: Path, model: AppModel) -> None:
    """A screen per page an endpoint renders, read from its Blade template, and the layouts the
    templates extend (:mod:`aifp.analysis.views`). A page whose template is missing is a gap."""
    layouts: dict[str, str | None] = {}

    def layout(view: str) -> str | None:
        if view in layouts:
            return layouts[view]
        template = views.blade_template(root, view)
        if template is None:
            layouts[view] = None
            return None
        read = views.read(template.read_text(encoding="utf-8", errors="replace"))
        rel = template.relative_to(root).as_posix()
        layout_id = model.new_id("LAYOUT", view)
        layouts[view] = layout_id
        model.layouts.append({
            "id": layout_id, "view": view, "template": rel, "title": read["title"],
            "navigation": read["links"], "actions": read["actions"],
            "signed_in_parts": read["signed_in_parts"],
            "provenance": provenance([rel], f"{EXTRACTOR}_views", 0.85),
        })  # fmt: skip
        return layout_id

    for endpoint in model.endpoints:
        view = next((r["view"] for r in endpoint.get("responses") or [] if r.get("view")), None)
        if view is None:
            continue
        template = views.blade_template(root, view)
        refs = endpoint["provenance"]["source_refs"]
        if template is None:
            model.gap(refs[0], f"the view {view} has no template in {views.VIEWS_DIR}", 0.7)
            continue
        rel = template.relative_to(root).as_posix()
        read = views.read(template.read_text(encoding="utf-8", errors="replace"))
        model.screens.append({
            "id": model.new_id("UI", view), "name": read["title"] or read["heading"] or view,
            "endpoint_id": endpoint["id"], "view": view, "template": rel,
            "layout_id": layout(read["extends"]) if read["extends"] else None,
            "heading": read["heading"], "fields": read["fields"], "actions": read["actions"],
            "links": read["links"],
            "provenance": provenance([rel, *refs[:1]], f"{EXTRACTOR}_views", 0.85),
        })  # fmt: skip


def _models(
    root: Path,
    model: AppModel,
    source: Any,
    tables: dict[str, dict[str, Any]],
) -> dict[str, str]:
    """Entities from the Eloquent models; returns entity IDs by model class name."""
    found: dict[str, str] = {}
    app = root / "app"
    for path in files(app, (".php",)) if app.is_dir() else []:
        rel = path.relative_to(root).as_posix()
        src = source(rel)
        if src is None:
            continue
        m = _CLASS.search(src.text)
        if m is None or m.group(2) is None:
            continue
        parent = m.group(2).rsplit("\\", 1)[-1]
        if parent not in {"Model", "Authenticatable", "Pivot", "User"} or (
            "/Models/" not in ("/" + rel) and parent != "Model"
        ):
            continue
        name = m.group(1)
        body = src.text[m.end() :]
        table_m = re.search(r"\$table\s*=\s*(['\"][^'\"]+['\"])", body)
        table = literal(table_m.group(1)) if table_m else None
        table = table or plural(snake(name))
        traits = {t.strip() for u in re.findall(r"^\s*use\s+([\w\s,\\]+);", body, re.M)
                  for t in u.split(",")}  # fmt: skip
        casts: dict[str, str] = {}
        casts_m = re.search(r"\$casts\s*=\s*(\[)", body)
        if casts_m:
            open_ = m.end() + casts_m.start(1)
            casts.update(
                {
                    k: literal(v) or v
                    for k, v in array_items(src.text[open_ : close_of(src.text, open_) + 1])
                    if k
                }
            )
        method = _method(src, "casts")
        if method is not None:
            arr = _return_array(method[2])
            if arr:
                casts.update({k: literal(v) or v for k, v in array_items(arr) if k})
        hidden = _property_list(src.text, "hidden")
        fillable = _property_list(src.text, "fillable")
        entry = tables.get(table)
        fields = [dict(f) for f in (entry["fields"] if entry else [])]
        if not fields:
            fields = [{"name": f, "type": "unknown", "nullable": True} for f in fillable]
            model.gap(src.ref(m.start()), f"no migration creates {table}; fields from $fillable",
                      0.5)  # fmt: skip
        for f in fields:
            cast = casts.get(f["name"])
            if cast == "hashed":
                f["semantic"] = "password_hash"
            elif cast:
                f["cast"] = cast
            if f["name"] in hidden:
                f["hidden"] = True
            if fillable and f["name"] in fillable:
                f["fillable"] = True
        if "SoftDeletes" in traits and not any(f.get("semantic") == "soft_delete"
                                               for f in fields):  # fmt: skip
            fields.append({"name": "deleted_at", "type": "datetime", "nullable": True,
                           "semantic": "soft_delete"})  # fmt: skip
        entity_id = model.new_id("ENT", name)
        found[name] = entity_id
        relations = []
        for r in _RELATION.finditer(body):
            target = r.group(3).rsplit("\\", 1)[-1] if r.group(3) else None
            kind = _RELATION_KIND[r.group(2)]
            fk = r.group(4)
            if fk is None and kind == "many_to_one":
                fk = f"{snake(r.group(1))}_id"
            elif fk is None and kind in {"one_to_many", "one_to_one"}:
                fk = f"{snake(name)}_id"
            relations.append({"name": r.group(1), "kind": kind, "target_model": target, "fk": fk})
        model.entities.append(
            {
                "id": entity_id,
                "name": name,
                "table": table,
                "fields": fields,
                "relations": relations,
                "constraints": entry["constraints"] if entry else [],
                "indexes": entry["indexes"] if entry else [],
                "traits": sorted(t for t in traits if t),
                "provenance": provenance(
                    [src.ref(m.start(), len(src.text) - 1), *(entry["refs"] if entry else [])],
                    f"{EXTRACTOR}_model",
                    0.9 if entry else 0.6,
                ),
            }
        )
    # Relation targets as entity IDs, with on_delete from the foreign key's column.
    by_table = {e["table"]: e for e in model.entities}
    for entity in model.entities:
        for relation in entity["relations"]:
            target = relation.pop("target_model", None)
            relation["target"] = found.get(target or "")
            holder = (
                entity
                if relation["kind"] == "many_to_one"
                else by_table.get(
                    next((e["table"] for e in model.entities if e["id"] == relation["target"]), "")
                )
            )
            column = next((f for f in (holder or {}).get("fields", [])
                           if f["name"] == relation.get("fk")), None)  # fmt: skip
            on_delete = ((column or {}).get("references") or {}).get("on_delete")
            if on_delete:
                relation["on_delete"] = on_delete
    return found


def _property_list(text: str, name: str) -> list[str]:
    m = re.search(rf"\${name}\s*=\s*(\[|array\()", text)
    if m is None:
        return []
    open_ = m.end() - 1
    return strings_in(text[open_ : close_of(text, open_) + 1])


def _policies(root: Path, model: AppModel, source: Any, entities: dict[str, str]) -> None:
    directory = root / "app" / "Policies"
    for path in sorted(directory.glob("*.php")) if directory.is_dir() else []:
        src = source(path.relative_to(root).as_posix())
        if src is None:
            continue
        cls = _CLASS.search(src.text)
        if cls is None:
            continue
        subject = cls.group(1).removesuffix("Policy")
        for m in re.finditer(r"public\s+function\s+(\w+)\s*\(([^)]*)\)", src.text):
            if m.group(1).startswith("__"):
                continue
            method = _method(src, m.group(1))
            body = method[2] if method else ""
            ret = re.search(r"\breturn\s+(.+?);", body, re.S)
            rule = " ".join(ret.group(1).split()) if ret else " ".join(body.split())
            model.policies.append(
                {
                    "id": model.new_id("POL", f"{subject}-{m.group(1)}"),
                    "subject": entities.get(subject),
                    "action": m.group(1),
                    "rule": rule,
                    "rule_lang": "php",
                    "provenance": provenance(
                        [src.ref(m.start(), m.start() + len(body))], f"{EXTRACTOR}_policy", 0.8
                    ),
                }
            )


_SCHEDULES = {
    "everyMinute": "* * * * *",
    "everyFiveMinutes": "*/5 * * * *",
    "hourly": "0 * * * *",
    "daily": "0 0 * * *",
    "weekly": "0 0 * * 0",
    "monthly": "0 0 1 * *",
}


def _jobs(root: Path, model: AppModel, source: Any) -> None:
    directory = root / "app" / "Jobs"
    for path in sorted(directory.glob("*.php")) if directory.is_dir() else []:
        src = source(path.relative_to(root).as_posix())
        cls = _CLASS.search(src.text) if src else None
        if src is None or cls is None or "ShouldQueue" not in (cls.group(3) or ""):
            continue
        model.jobs.append(
            {
                "id": model.new_id("JOB", cls.group(1)),
                "name": cls.group(1),
                "trigger": "queue",
                "queue": "default",
                "provenance": provenance([src.ref(cls.start())], f"{EXTRACTOR}_job", 0.9),
            }
        )
    console = source("routes/console.php")
    if console is None:
        return
    for m in re.finditer(r"Schedule::(job|command|call)\s*\(", console.text):
        calls, _ = _chain(console.text, m.start() + len("Schedule::"))
        target = calls[0].args if calls else ""
        name = re.search(r"new\s+([\w\\]+)", target)
        job = next((j for j in model.jobs if name and j["name"] == name.group(1).split("\\")[-1]),
                   None)  # fmt: skip
        cron = None
        for call in calls[1:]:
            if call.name in _SCHEDULES:
                cron = _SCHEDULES[call.name]
            elif call.name == "dailyAt":
                hm = (literal(call.args) or "0:0").split(":")
                cron = f"{int(hm[1])} {int(hm[0])} * * *"
            elif call.name == "cron":
                cron = literal(call.args)
        if job is not None:
            job["trigger"], job["cron"] = "schedule", cron
            job["provenance"]["source_refs"].append(console.ref(m.start()))
        else:
            model.gap(console.ref(m.start()), "a scheduled task that is not a queued job class")


def _auth(root: Path, model: AppModel, detected: dict[str, Any]) -> None:
    rounds = 12
    env = root / ".env.example"
    if env.is_file():
        m = re.search(r"^BCRYPT_ROUNDS=(\d+)", env.read_text(encoding="utf-8"), re.M)
        rounds = int(m.group(1)) if m else rounds
    algorithm = "bcrypt"
    hashing = root / "config" / "hashing.php"
    if hashing.is_file():
        m = re.search(r"'driver'\s*=>\s*env\([^,]+,\s*'(\w+)'\)|'driver'\s*=>\s*'(\w+)'",
                      hashing.read_text(encoding="utf-8"))  # fmt: skip
        algorithm = (m.group(1) or m.group(2)) if m else algorithm
    password = {"algorithm": algorithm, "prefix": "$2y$" if algorithm == "bcrypt" else None,
                "cost": rounds}  # fmt: skip
    model.auth_schemes.append(
        {"id": "AUTH-session", "kind": "session", "password_hash": password,
         "session": {"driver": "cookie"},
         "provenance": provenance(["composer.json"], f"{EXTRACTOR}_auth", 0.8)}
    )  # fmt: skip
    if "laravel/sanctum" in (detected.get("packages") or []):
        model.auth_schemes.append(
            {"id": "AUTH-sanctum", "kind": "token_and_session", "password_hash": password,
             "provenance": provenance(["composer.json"], f"{EXTRACTOR}_auth", 0.9)}
        )  # fmt: skip


def _config(root: Path, model: AppModel) -> None:
    env = root / ".env.example"
    if not env.is_file():
        return
    for n, line in enumerate(env.read_text(encoding="utf-8").splitlines(), 1):
        key, sep, value = line.partition("=")
        key = key.strip()
        if not sep or not key or key.startswith("#"):
            continue
        secret = bool(SECRET.search(key))
        entry: dict[str, Any] = {"key": key, "secret": secret, "source_ref": f".env.example:{n}"}
        if value.strip() and not secret:
            entry["default"] = value.strip()
        model.config.append(entry)


_JSON_RESPONSE = re.compile(r"\bresponse\(\s*\)\s*->\s*json\s*\(")
_ABORT = re.compile(r"\babort(_if|_unless)?\s*\(")
_PAGINATE = re.compile(r"->\s*paginate\s*\(\s*(\d*)")


def _responses(
    body: str,
    params: str,
    *,
    entities: dict[str, str],
    validated: bool,
    signed_in: bool,
    authorized: bool,
) -> list[dict[str, Any]]:
    """The answers an action gives (15 §6.1 ``responses``), read from its body: the status of
    each ``response()->json(...)`` (with Laravel's paginator and its page size when the action
    paginates), pages, redirects, ``noContent`` and ``abort``; then the framework's own answers:
    401 without sign-in, 403 when a policy denies, 404 for a bound model that does not exist and
    422 for invalid input."""
    out: list[dict[str, Any]] = []
    page = _PAGINATE.search(body)
    for m in _JSON_RESPONSE.finditer(body):
        args = split_top(body[m.end() : close_of(body, m.end() - 1)])
        entry: dict[str, Any] = {"status": int(args[1]) if len(args) > 1 and args[1].isdigit()
                                 else 200}  # fmt: skip
        if args and args[0].lower() == "null":
            entry["shape"] = "empty"
        elif page is not None and args and re.fullmatch(r"\$\w+", args[0]):
            # Model::$perPage defaults to 15 in Laravel.
            entry.update(shape="paginator", per_page=int(page.group(1) or 15))
        out.append(entry)
    if rendered := re.search(r"""\breturn\s+view\s*\(\s*(['"]([\w.\-]+)['"])?""", body):
        page_answer: dict[str, Any] = {"status": 200, "shape": "html"}
        if rendered.group(2):
            page_answer["view"] = rendered.group(2)  # its template becomes the endpoint's screen
        out.append(page_answer)
    if re.search(r"\b(?:redirect|back)\s*\(", body):
        out.append({"status": 302, "shape": "redirect"})
    if re.search(r"->\s*noContent\s*\(", body):
        out.append({"status": 204, "shape": "empty"})
    for m in _ABORT.finditer(body):
        args = split_top(body[m.end() : close_of(body, m.end() - 1)])
        code = (args[1] if len(args) > 1 else "") if m.group(1) else (args[0] if args else "")
        if code.isdigit():
            out.append({"status": int(code)})
    if signed_in:
        out.append({"status": 401, "when": "anonymous"})
    if authorized:
        out.append({"status": 403, "when": "denied"})
    if any(t in entities for t in re.findall(r"(\w+)\s+\$\w+", params)):
        out.append({"status": 404, "when": "not_found"})  # route model binding
    if validated:
        out.append({"status": 422, "when": "invalid"})
    unique: dict[str, dict[str, Any]] = {}
    for entry in out:
        unique.setdefault(json.dumps(entry, sort_keys=True), entry)
    return list(unique.values())


def _endpoint(
    route: _Route,
    model: AppModel,
    source: Any,
    referenced: set[tuple[str, str]],
    entities: dict[str, str],
) -> None:
    refs = [route.ref]
    handler = route.kind if route.kind != "controller" else None
    request = None
    authorization: list[str] = []
    side_effects: list[str] = []
    confidence = 0.9
    action_params, action_body = "", ""
    if route.kind == "controller" and route.controller and route.action:
        fqn = _fqn(route.controller, route.uses, "App\\Http\\Controllers")
        handler = f"{fqn}@{route.action}"
        rel = _path_of(fqn)
        src = source(rel)
        method = _method(src, route.action) if src else None
        if src is None or method is None:
            model.gap(route.ref, f"handler {handler} was not found in {rel}")
            confidence = 0.6
        else:
            referenced.add((rel, route.action))
            start, params, body = method
            action_params, action_body = params, body
            refs.append(src.ref(start, start + len(params) + len(body)))
            uses = _uses(src)
            namespace = _namespace(src)
            request = _request_schema(params, body, uses, namespace, model, source, src, start,
                                      fqn, route.action)  # fmt: skip
            for m in re.finditer(r"(?:\$this->authorize|Gate::authorize)\(\s*'(\w+)'", body):
                ability = m.group(1)
                found = next((p["id"] for p in model.policies if p["action"] == ability
                              and _subject_in(p, params, entities)), None)  # fmt: skip
                if found:
                    authorization.append(found)
                else:
                    model.gap(src.ref(start), f"authorize('{ability}') has no matching policy")
            for m in re.finditer(r"\b(\w+)::dispatch(?:Sync)?\(", body):
                job = next((j for j in model.jobs if j["name"] == m.group(1)), None)
                if job:
                    side_effects.append(job["id"])
                    job.setdefault("dispatched_by", []).append(f"{route.method} {route.path}")
    for mw in route.middleware:
        if mw.startswith("can:"):
            ability = mw[4:].split(",", 1)[0]
            found = next((p["id"] for p in model.policies if p["action"] == ability), None)
            if found:
                authorization.append(found)
    auth_mw = [m for m in route.middleware if m == "auth" or m.startswith("auth:")]
    scheme = None
    if auth_mw:
        guard = auth_mw[0].partition(":")[2]
        scheme = "AUTH-sanctum" if guard == "sanctum" else "AUTH-session"
    name = f"{handler.rsplit('@', 1)[0].rsplit(chr(92), 1)[-1].removesuffix('Controller')}-" \
           f"{route.action}" if route.kind == "controller" and handler else \
           f"{route.method}-{route.path}"  # fmt: skip
    if route.kind == "view":
        responses: list[dict[str, Any]] = [{"status": 200, "shape": "html"}]
        if route.action:
            responses[0]["view"] = route.action
    elif route.kind == "redirect":
        responses = [{"status": 302, "shape": "redirect"}]
    else:
        responses = _responses(
            action_body,
            action_params,
            entities=entities,
            validated=request is not None,
            signed_in=bool(auth_mw),
            authorized=bool(authorization),
        )
    endpoint: dict[str, Any] = {
        "id": model.new_id("EP", name),
        "method": route.method,
        "path": route.path,
        "name": route.name,
        "handler": handler,
        "middleware": list(route.middleware),
        "auth": {"scheme": scheme, "required": bool(auth_mw)},
        "authorization": list(dict.fromkeys(authorization)),
        "responses": responses,
        "side_effects": side_effects,
        "provenance": provenance(refs, f"{EXTRACTOR}_routes", confidence),
    }
    if request:
        endpoint["request"] = {"content_type": "application/json", "schema_ref": request}
    model.endpoints.append(endpoint)


def _subject_in(policy: dict[str, Any], params: str, entities: dict[str, str]) -> bool:
    """Does the action take a model the policy is about (``Post $post``)?"""
    return any(entities.get(t) == policy["subject"] for t in re.findall(r"(\w+)\s+\$\w+", params))


def _request_schema(
    params: str,
    body: str,
    uses: dict[str, str],
    namespace: str,
    model: AppModel,
    source: Any,
    controller: Source,
    start: int,
    fqn: str,
    action: str,
) -> str | None:
    """The schema an action validates against: its FormRequest's ``rules()`` or an inline
    ``$request->validate([...])``. Registered once per FormRequest class."""
    for type_name in re.findall(r"([\w\\]+)\s+\$\w+", params):
        type_fqn = _fqn(type_name, uses, namespace)
        if "\\Requests\\" not in "\\" + type_fqn + "\\" and not type_name.endswith("Request"):
            continue
        if type_name == "Request":
            continue
        short = type_fqn.rsplit("\\", 1)[-1]
        existing = next((str(s["id"]) for s in model.schemas if s.get("name") == short), None)
        if existing:
            return existing
        rel = _path_of(type_fqn)
        src = source(rel)
        rules_m = _method(src, "rules") if src else None
        arr = _return_array(rules_m[2]) if rules_m else None
        if src is None or rules_m is None or arr is None:
            model.gap(controller.ref(start), f"the rules of {short} are not a literal array")
            return None
        schema, _ = laravel_rules_schema(_rules(arr))
        schema_id = model.new_id("SCH", short)
        model.schemas.append(
            {"id": schema_id, "name": short, "json_schema": schema,
             "provenance": provenance([src.ref(rules_m[0], rules_m[0] + len(rules_m[2]))],
                                      f"{EXTRACTOR}_formrequest", 0.9)}
        )  # fmt: skip
        return schema_id
    m = re.search(r"->validate\(\s*(\[|array\()", body)
    if m is None:
        return None
    open_ = m.end() - 1
    arr = body[m.start(1) : close_of(body, open_) + 1]
    schema, _ = laravel_rules_schema(_rules(arr))
    short = f"{fqn.rsplit(chr(92), 1)[-1]}.{action}"
    schema_id = model.new_id("SCH", short)
    model.schemas.append(
        {"id": schema_id, "name": short, "json_schema": schema,
         "provenance": provenance([controller.ref(start)], f"{EXTRACTOR}_inline_validation", 0.85)}
    )  # fmt: skip
    return schema_id


def _unrouted_actions(root: Path, source: Any, referenced: set[tuple[str, str]]) -> list[str]:
    """Public controller actions no route reaches (15 §5.2 coverage check)."""
    directory = root / "app" / "Http" / "Controllers"
    unmapped: list[str] = []
    for path in files(directory, (".php",)) if directory.is_dir() else []:
        rel = path.relative_to(root).as_posix()
        src = source(rel)
        if src is None or re.search(r"\babstract\s+class\b", src.text):
            continue
        for m in re.finditer(r"public\s+function\s+(\w+)\s*\(", src.text):
            action = m.group(1)
            if action.startswith("__") and action != "__invoke":
                continue
            if (rel, action) not in referenced:
                unmapped.append(f"{rel}:{src.line(m.start())} {action} (no route reaches it)")
    return unmapped
