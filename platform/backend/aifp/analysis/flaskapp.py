"""Flask source into the AppModel (15 §5.2, static half; mapping catalogue 15 §7.5).

Python is parsed with :mod:`ast`, so the reading is exact where the code is declarative:

- **Detection**: ``flask`` among the requirements (``requirements*.txt``, ``pyproject.toml``,
  ``Pipfile``, ``setup.py``); its major version, the package manager, the pinned packages.
- **Modules**: every ``.py`` file outside environments, tests and migrations, with their imports
  (absolute and relative, also inside functions such as an application factory).
- **Routes**: ``Flask(...)`` applications and ``Blueprint(...)`` objects (``url_prefix``, also
  from ``register_blueprint``, nested blueprints compose), ``@x.route(path, methods=[...])`` and
  ``@x.get/post/...``, and ``add_url_rule``. Converters become typed parameters
  (``<int:id>`` is ``{id:int}``; Flask answers 404 to another type). Only the decorators below a
  route decorator wrap the view: one above it is reported, since it guards nothing.
- **Decorators and hooks**, by what they do: ``login_required`` (Flask-Login) and
  ``jwt_required`` sign in; a decorator of the project that aborts with 403 checks a role (a
  ``POL-`` per decorator, roles from the ``is_<role>`` it tests); a blueprint's
  ``before_request`` that aborts with 401 signs in every route of the blueprint.
- **Requests**: Marshmallow schemas a view ``load``\\s (fields, ``required``, ``allow_none``,
  ``dump_only``, ``Length``/``Range``/``OneOf``/``Regexp``, ``partial=True``); **responses**:
  ``return body, status``, ``jsonify``, dict and list bodies, ``abort(n)``, ``get_or_404``,
  ``render_template`` (a page) and ``redirect``, with the bodies the application's error
  handlers give (``@app.errorhandler(404)``, ``ValidationError``, ``unauthorized_handler``).
- **Models** (Flask-SQLAlchemy and declarative SQLAlchemy, 1.x ``Column`` and 2.0
  ``Mapped``/``mapped_column`` styles): tables (``__tablename__`` or Flask-SQLAlchemy's snake case
  name), columns, keys, ``ForeignKey``, ``relationship``/``backref``, ``__table_args__``; the
  Alembic (Flask-Migrate) revisions that create each table as provenance.
- **Auth**: Flask-Login sessions, Flask-JWT-Extended, the Werkzeug password hash method (or
  bcrypt). **Jobs**: click/``app.cli`` commands, Celery tasks, APScheduler jobs. **Config**:
  ``.env.example``/``.flaskenv`` and every ``os.environ``/``os.getenv``. **Screens**: Jinja
  templates the views render, with the template they extend as their layout.

What the code builds at run time (a path from a variable, a view class's dispatch, models from
another ORM) is a gap, never guessed.
"""

from __future__ import annotations

import ast
import contextlib
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from aifp.analysis import views
from aifp.analysis.appmodel import AppModel, provenance
from aifp.analysis.source import MAX_FILE_BYTES, SKIPPED_DIRS, snake

EXTRACTOR = "static_flask"
SKIPPED = frozenset(
    {
        *SKIPPED_DIRS,
        "venv",
        ".venv",
        "env",
        ".env",
        "__pycache__",
        "tests",
        "test",
        "migrations",
        "alembic",
        "instance",
        "site-packages",
        ".tox",
        ".mypy_cache",
        "static",
        "templates",
    }
)
ROUTE_VERBS = {"get": "GET", "post": "POST", "put": "PUT", "patch": "PATCH", "delete": "DELETE"}
METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
SECRET = re.compile(r"(KEY|SECRET|PASSWORD|TOKEN|PASS)$")
CONVERTERS = {"int": "int", "float": "float", "uuid": "uuid"}
ORMS = ("peewee", "pony", "mongoengine", "flask-mongoengine", "pymongo", "tortoise-orm")
_PASSWORD_COLUMNS = frozenset(
    {
        "password",
        "password_hash",
        "password_digest",
        "passwd",
        "hashed_password",
        "encrypted_password",
        "pw_hash",
    }
)
_FIELD_TYPES: dict[str, dict[str, Any]] = {
    "Str": {"type": "string"},
    "String": {"type": "string"},
    "Int": {"type": "integer"},
    "Integer": {"type": "integer"},
    "Float": {"type": "number"},
    "Number": {"type": "number"},
    "Decimal": {"type": "number"},
    "Bool": {"type": "boolean"},
    "Boolean": {"type": "boolean"},
    "Email": {"type": "string", "format": "email"},
    "Url": {"type": "string", "format": "uri"},
    "URL": {"type": "string", "format": "uri"},
    "UUID": {"type": "string", "format": "uuid"},
    "DateTime": {"type": "string", "format": "date-time"},
    "AwareDateTime": {"type": "string", "format": "date-time"},
    "NaiveDateTime": {"type": "string", "format": "date-time"},
    "Date": {"type": "string", "format": "date"},
    "Time": {"type": "string", "format": "time"},
    "List": {"type": "array"},
    "Nested": {"type": "object"},
    "Dict": {"type": "object"},
    "Mapping": {"type": "object"},
}
_COLUMN_TYPES = {
    "Integer": "integer",
    "BigInteger": "integer",
    "SmallInteger": "integer",
    "INTEGER": "integer",
    "String": "string",
    "Unicode": "string",
    "VARCHAR": "string",
    "CHAR": "string",
    "Text": "text",
    "UnicodeText": "text",
    "TEXT": "text",
    "Boolean": "boolean",
    "Numeric": "decimal",
    "DECIMAL": "decimal",
    "Float": "float",
    "Double": "float",
    "DateTime": "datetime",
    "TIMESTAMP": "datetime",
    "Date": "date",
    "Time": "time",
    "JSON": "json",
    "JSONB": "json",
    "Enum": "string",
    "LargeBinary": "binary",
    "Uuid": "uuid",
    "UUID": "uuid",
    "Interval": "interval",
}
_ANNOTATION_TYPES = {
    "int": "integer",
    "str": "string",
    "bool": "boolean",
    "float": "float",
    "Decimal": "decimal",
    "datetime": "datetime",
    "date": "date",
    "time": "time",
    "dict": "json",
    "bytes": "binary",
    "UUID": "uuid",
}


# --- detection ---------------------------------------------------------------------------------


def _requirement_lines(root: Path) -> list[str]:
    lines: list[str] = []
    for path in sorted(root.glob("requirements*.txt")):
        try:
            lines += path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
    pyproject = root / "pyproject.toml"
    if pyproject.is_file():
        try:
            data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError):
            data = {}
        lines += list((data.get("project") or {}).get("dependencies") or [])
        poetry = ((data.get("tool") or {}).get("poetry") or {}).get("dependencies") or {}
        lines += [f"{k}{'==' + v if isinstance(v, str) else ''}" for k, v in poetry.items()]
    for name in ("Pipfile", "setup.py"):
        path = root / name
        if path.is_file():
            lines += re.findall(
                r"['\"]?([A-Za-z][\w.\-]*)['\"]?\s*[=<>~]=?",
                path.read_text(encoding="utf-8", errors="replace"),
            )
    return lines


def _packages(lines: list[str]) -> dict[str, str]:
    """Package names (lower case) with their pinned or minimum version."""
    out: dict[str, str] = {}
    for line in lines:
        line = line.split("#", 1)[0].split(";", 1)[0].strip()
        m = re.match(r"([A-Za-z][\w.\-]*)(?:\[[^\]]*\])?\s*(?:[=<>~!]=?\s*([\w.*]+))?", line)
        if m:
            out[m.group(1).lower().replace("_", "-")] = m.group(2) or ""
    return out


def detect(root: Path) -> dict[str, Any] | None:
    packages = _packages(_requirement_lines(root))
    if "flask" not in packages:
        return None
    major = re.match(r"(\d+)", packages["flask"])
    manager = (
        "uv"
        if (root / "uv.lock").is_file()
        else "poetry"
        if (root / "poetry.lock").is_file()
        else "pipenv"
        if (root / "Pipfile").is_file()
        else "pip"
    )
    return {
        "stack": "flask",
        "language": "python",
        "version": major.group(1) if major else None,
        "package_manager": manager,
        "evidence": sorted(p.name for p in root.glob("requirements*.txt")) or ["pyproject.toml"],
        "packages": sorted(packages),
        "versions": packages,
    }


# --- modules -----------------------------------------------------------------------------------


@dataclass
class _Module:
    name: str  # dotted
    path: str  # relative, POSIX
    tree: ast.Module
    text: str
    imports: dict[str, tuple[str, str | None]] = field(
        default_factory=dict
    )  # local → (module, name)
    assigns: dict[str, ast.expr] = field(default_factory=dict)  # top-level name → value
    functions: dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = field(default_factory=dict)
    classes: dict[str, ast.ClassDef] = field(default_factory=dict)

    def ref(self, node: ast.AST) -> str:
        first = getattr(node, "lineno", 1)
        last = getattr(node, "end_lineno", first) or first
        return f"{self.path}:{first}" if first == last else f"{self.path}:{first}-{last}"

    def source(self, node: ast.AST) -> str:
        return " ".join((ast.get_source_segment(self.text, node) or "").split())


def _dotted(node: ast.AST) -> str | None:
    """``a.b.c`` for a name or attribute chain."""
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        return ".".join([node.id, *reversed(parts)])
    return None


def _const(node: ast.AST | None) -> Any:
    """A literal's value (``ast.literal_eval``), else ``_NOT``."""
    if node is None:
        return _NOT
    try:
        return ast.literal_eval(node)
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
        return _NOT


_NOT = object()


def _kw(call: ast.Call, name: str) -> ast.expr | None:
    return next((k.value for k in call.keywords if k.arg == name), None)


def _module_name(rel: str) -> str:
    parts = rel.removesuffix(".py").split("/")
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _method_branches(nodes: list[ast.AST]) -> dict[str, set[int]]:
    """The nodes inside ``if request.method == 'POST':`` (or ``in (...)``) blocks, by method."""
    out: dict[str, set[int]] = {}
    for node in nodes:
        if not isinstance(node, ast.If) or not isinstance(node.test, ast.Compare):
            continue
        test = node.test
        if _dotted(test.left) != "request.method" or len(test.ops) != 1:
            continue
        value = _const(test.comparators[0])
        if isinstance(test.ops[0], ast.Eq) and isinstance(value, str):
            methods = [value.upper()]
        elif isinstance(test.ops[0], ast.In) and isinstance(value, list | tuple):
            methods = [str(v).upper() for v in value]
        else:
            continue
        inside = {id(n) for stmt in node.body for n in ast.walk(stmt)}
        for m in methods:
            out.setdefault(m, set()).update(inside)
    return out


def _own_nodes(fn: ast.AST) -> list[ast.AST]:
    """The nodes of a function's body, without those of the functions and classes inside it."""
    out: list[ast.AST] = []
    stack = list(ast.iter_child_nodes(fn))
    while stack:
        node = stack.pop()
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda | ast.ClassDef):
            continue
        out.append(node)
        stack.extend(ast.iter_child_nodes(node))
    return out


# --- request schemas ---------------------------------------------------------------------------


def _validator(call: ast.AST, prop: dict[str, Any], mod: _Module) -> None:
    if isinstance(call, ast.List | ast.Tuple):
        for item in call.elts:
            _validator(item, prop, mod)
        return
    name = _dotted(call.func) if isinstance(call, ast.Call) else None
    kind = (name or "").rsplit(".", 1)[-1]
    if not isinstance(call, ast.Call) or kind not in {"Length", "Range", "OneOf", "Regexp"}:
        prop.setdefault("x-rules", []).append(mod.source(call))
        return
    values = {k.arg: _const(k.value) for k in call.keywords}
    if kind == "Length":
        if isinstance(values.get("equal"), int):
            prop["minLength"] = prop["maxLength"] = values["equal"]
        for key, target in (("min", "minLength"), ("max", "maxLength")):
            if isinstance(values.get(key), int):
                prop[target] = values[key]
    elif kind == "Range":
        for key, target in (("min", "minimum"), ("max", "maximum")):
            if isinstance(values.get(key), int | float):
                prop[target] = values[key]
    elif kind == "OneOf":
        choices = _const(call.args[0]) if call.args else values.get("choices", _NOT)
        if isinstance(choices, list | tuple):
            prop["enum"] = list(choices)
        else:
            prop.setdefault("x-rules", []).append(mod.source(call))
    elif kind == "Regexp":
        pattern = _const(call.args[0]) if call.args else _NOT
        if isinstance(pattern, str):
            prop["pattern"] = pattern


def marshmallow_schema(cls: ast.ClassDef, mod: _Module, *, partial: bool) -> dict[str, Any]:
    properties: dict[str, Any] = {}
    required: list[str] = []
    for stmt in cls.body:
        if not isinstance(stmt, ast.Assign) or not isinstance(stmt.value, ast.Call):
            continue
        if len(stmt.targets) != 1 or not isinstance(stmt.targets[0], ast.Name):
            continue
        kind = (_dotted(stmt.value.func) or "").rsplit(".", 1)[-1]
        if kind not in _FIELD_TYPES and kind not in {"Raw", "Field", "Method", "Function"}:
            continue
        options = {k.arg: _const(k.value) for k in stmt.value.keywords}
        if options.get("dump_only") is True:
            continue
        name = (
            options.get("data_key")
            if isinstance(options.get("data_key"), str)
            else (stmt.targets[0].id)
        )
        prop: dict[str, Any] = dict(_FIELD_TYPES.get(kind, {}))
        validate = _kw(stmt.value, "validate")
        if validate is not None:
            _validator(validate, prop, mod)
        if options.get("allow_none") is True and "type" in prop:
            prop["type"] = [prop["type"], "null"]
        if options.get("required") is True and not partial:
            required.append(str(name))
        properties[str(name)] = prop
    rules = [
        mod.source(d)
        for stmt in cls.body
        if isinstance(stmt, ast.FunctionDef)
        for d in stmt.decorator_list
        if (_dotted(d.func) if isinstance(d, ast.Call) else _dotted(d) or "")
        in {"validates", "validates_schema"}
    ]
    schema: dict[str, Any] = {"type": "object", "properties": properties}
    if required:
        schema["required"] = required
    if rules:
        schema["x-rules"] = rules
    return schema


# --- the whole application ---------------------------------------------------------------------


@dataclass
class _Target:
    """A Flask application or blueprint."""

    module: str
    var: str
    kind: str  # app | blueprint
    name: str
    prefix: str
    node: ast.AST
    mounts: list[tuple[str, str | None]] = field(default_factory=list)  # (module.var, prefix)
    guards: list[dict[str, Any]] = field(default_factory=list)  # before_request effects


def _join(*parts: str) -> str:
    segments = [s for p in parts for s in p.strip("/").split("/") if s]
    return "/" + "/".join(segments)


def _path(rule: str) -> tuple[str, list[str], bool]:
    """A Flask rule as an AppModel path, its problems, and whether a converter constrains it."""
    problems: list[str] = []
    constrained = False

    def param(m: re.Match[str]) -> str:
        nonlocal constrained
        converter, name = m.group(1), m.group(2)
        if converter in CONVERTERS:
            constrained = True
            return f"{{{name}:{CONVERTERS[converter]}}}"
        if converter == "path":
            problems.append(f"parameter {name} takes a whole path")
        elif converter not in {None, "string"}:
            problems.append(f"parameter {name} uses the {converter} converter")
        return f"{{{name}}}"

    return re.sub(r"<(?:(\w+)(?:\([^)]*\))?:)?(\w+)>", param, rule), problems, constrained


class _Extraction:
    def __init__(self, root: Path, detected: dict[str, Any]) -> None:
        self.root = root
        self.detected = detected
        self.packages = set(detected.get("packages") or [])
        self.model = AppModel(stack=f"flask@{detected.get('version') or 'unknown'}")
        self.modules: dict[str, _Module] = {}
        self.targets: dict[str, _Target] = {}
        self.error_bodies: dict[int, Any] = {}
        self.invalid_status: int | None = None
        self.unauthorized: dict[str, Any] = {"status": 401}
        self.policies: dict[str, str] = {}
        self.schemas: dict[str, str] = {}
        self.unmapped: list[str] = []
        self.auth_scheme: str | None = None

    # -- reading ---------------------------------------------------------------------------

    def load(self) -> None:
        for path in sorted(self.root.rglob("*.py")):
            rel = path.relative_to(self.root).as_posix()
            parts = rel.split("/")
            if (
                any(p in SKIPPED for p in parts[:-1])
                or parts[-1].startswith("test_")
                or (parts[-1] in {"conftest.py", "setup.py"})
            ):
                continue
            try:
                if path.stat().st_size > MAX_FILE_BYTES:
                    continue
                text = path.read_text(encoding="utf-8-sig")
                tree = ast.parse(text, filename=rel)
            except (OSError, UnicodeDecodeError, SyntaxError, ValueError):
                self.model.gap(rel, "a Python file that could not be parsed", 0.6)
                continue
            mod = _Module(_module_name(rel), rel, tree, text)
            self.modules[mod.name] = mod
        for mod in self.modules.values():
            package = mod.name if mod.path.endswith("__init__.py") else mod.name.rpartition(".")[0]
            for node in ast.walk(mod.tree):
                if isinstance(node, ast.ImportFrom):
                    base = node.module or ""
                    if node.level:
                        parent = package.split(".") if package else []
                        parent = (
                            parent[: len(parent) - (node.level - 1)] if node.level > 1 else parent
                        )
                        base = ".".join([*parent, *([node.module] if node.module else [])])
                    for alias in node.names:
                        local = alias.asname or alias.name
                        if f"{base}.{alias.name}" in self.modules:
                            mod.imports[local] = (f"{base}.{alias.name}", None)
                        else:
                            mod.imports[local] = (base, alias.name)
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        mod.imports[alias.asname or alias.name.split(".")[0]] = (
                            alias.name if alias.asname else alias.name.split(".")[0],
                            None,
                        )
            for stmt in mod.tree.body:
                if isinstance(stmt, ast.Assign):
                    for target in stmt.targets:
                        if isinstance(target, ast.Name):
                            mod.assigns[target.id] = stmt.value
                elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                    if stmt.value is not None:
                        mod.assigns[stmt.target.id] = stmt.value
                elif isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef):
                    mod.functions[stmt.name] = stmt
                elif isinstance(stmt, ast.ClassDef):
                    mod.classes[stmt.name] = stmt

    def resolve(self, mod: _Module, name: str, depth: int = 0) -> tuple[_Module, str] | None:
        """The module and top-level name a local name stands for (following imports)."""
        if depth > 8:
            return None
        if name in mod.assigns or name in mod.functions or name in mod.classes:
            return mod, name
        if name in mod.imports:
            target, export = mod.imports[name]
            other = self.modules.get(target)
            if other is not None and export is not None:
                return self.resolve(other, export, depth + 1)
        return None

    def origin(self, mod: _Module, name: str) -> str:
        """The package a name was imported from (``flask_login``), or ``""``."""
        target = mod.imports.get(name.split(".")[0])
        return target[0] if target else ""

    # -- applications and blueprints -----------------------------------------------------

    def find_targets(self) -> None:
        for mod in self.modules.values():
            for node in ast.walk(mod.tree):
                if not (isinstance(node, ast.Assign) and isinstance(node.value, ast.Call)):
                    continue
                if len(node.targets) != 1 or not isinstance(node.targets[0], ast.Name):
                    continue
                func = (_dotted(node.value.func) or "").rsplit(".", 1)[-1]
                var = node.targets[0].id
                if func == "Flask":
                    self.targets[f"{mod.name}.{var}"] = _Target(mod.name, var, "app", "", "", node)
                elif func in {"Blueprint", "APIBlueprint"}:
                    bp_name = _const(node.value.args[0]) if node.value.args else _NOT
                    prefix = _const(_kw(node.value, "url_prefix"))
                    self.targets[f"{mod.name}.{var}"] = _Target(
                        mod.name,
                        var,
                        "blueprint",
                        bp_name if isinstance(bp_name, str) else var,
                        prefix if isinstance(prefix, str) else "",
                        node,
                    )
        for mod in self.modules.values():
            for node in ast.walk(mod.tree):
                if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                    continue
                if node.func.attr != "register_blueprint" or not node.args:
                    continue
                owner = self.target_of(mod, node.func.value)
                child = self.target_of(mod, node.args[0])
                if owner is None or child is None:
                    self.model.gap(
                        mod.ref(node), "a blueprint registration that could not be followed"
                    )
                    continue
                prefix = _const(_kw(node, "url_prefix"))
                owner.mounts.append(
                    (f"{child.module}.{child.var}", prefix if isinstance(prefix, str) else None)
                )

    def target_of(self, mod: _Module, node: ast.AST) -> _Target | None:
        name = _dotted(node)
        if name is None or "." in name:
            return None
        if f"{mod.name}.{name}" in self.targets:
            return self.targets[f"{mod.name}.{name}"]
        found = self.resolve(mod, name)
        if found is not None:
            return self.targets.get(f"{found[0].name}.{found[1]}")
        return None

    # -- error handlers, sign-in answers --------------------------------------------------

    def handlers(self) -> None:
        for mod in self.modules.values():
            for fn in ast.walk(mod.tree):
                if not isinstance(fn, ast.FunctionDef | ast.AsyncFunctionDef):
                    continue
                for dec in fn.decorator_list:
                    call = dec if isinstance(dec, ast.Call) else None
                    name = _dotted(call.func if call else dec) or ""
                    if name.endswith(".errorhandler") or name.endswith(".app_errorhandler"):
                        arg = call.args[0] if call and call.args else None
                        code = _const(arg)
                        answers = self.returns(fn, mod)
                        if isinstance(code, int):
                            if answers and answers[0].get("literal", _NOT) is not _NOT:
                                self.error_bodies[code] = answers[0]["literal"]
                        elif arg is not None and (_dotted(arg) or "").endswith("ValidationError"):
                            self.invalid_status = answers[0]["status"] if answers else 400
                    elif name.endswith(".unauthorized_handler"):
                        answers = self.returns(fn, mod)
                        if answers:
                            self.unauthorized = {
                                k: v
                                for k, v in answers[0].items()
                                if k in {"status", "literal", "shape"}
                            }
            for node in ast.walk(mod.tree):
                if (
                    isinstance(node, ast.Assign)
                    and any((_dotted(t) or "").endswith(".login_view") for t in node.targets)
                    and self.unauthorized == {"status": 401}
                ):
                    self.unauthorized = {"status": 302, "shape": "redirect"}

    # -- responses -------------------------------------------------------------------------

    def body(self, node: ast.AST | None, mod: _Module, entry: dict[str, Any]) -> None:
        if node is None:
            return
        if isinstance(node, ast.Call):
            name = (_dotted(node.func) or "").rsplit(".", 1)[-1]
            if name == "jsonify":
                if node.keywords and not node.args:
                    values = {k.arg: _const(k.value) for k in node.keywords}
                    if all(v is not _NOT for v in values.values()) and None not in values:
                        entry["literal"] = values
                elif len(node.args) == 1:
                    self.body(node.args[0], mod, entry)
            elif name == "render_template":
                entry["shape"] = "html"
                view = _const(node.args[0]) if node.args else _NOT
                if isinstance(view, str):
                    entry["view"] = view
                title = _const(_kw(node, "title"))
                if isinstance(title, str):
                    entry["title"] = title
            elif name == "redirect":
                entry["status"] = 302 if entry["status"] == 200 else entry["status"]
                entry["shape"] = "redirect"
            elif name == "dump" and _const(_kw(node, "many")) is True:
                entry["shape"] = "list"
            return
        if isinstance(node, ast.ListComp):
            entry["shape"] = "list"
            return
        value = _const(node)
        if value == "" and entry["status"] == 204:
            entry["shape"] = "empty"
        elif value is not _NOT and isinstance(value, dict | list):
            entry["literal"] = value

    def returns(self, fn: ast.AST, mod: _Module, method: str | None = None) -> list[dict[str, Any]]:
        """What ``fn`` answers; for ``method``, only what that method reaches in a view that
        branches on ``request.method``."""
        nodes = _own_nodes(fn)
        branches = _method_branches(nodes) if method else {}
        if method and method in branches:
            nodes = [n for n in nodes if id(n) in branches[method]]
        elif branches:
            elsewhere = set().union(*branches.values())
            nodes = [n for n in nodes if id(n) not in elsewhere]
        out: list[dict[str, Any]] = []
        for node in nodes:
            if isinstance(node, ast.Return) and node.value is not None:
                value: ast.AST | None = node.value
                status = 200
                if isinstance(value, ast.Tuple) and len(value.elts) >= 2:
                    code = _const(value.elts[1])
                    status = code if isinstance(code, int) else 200
                    value = value.elts[0]
                entry: dict[str, Any] = {"status": status}
                self.body(value, mod, entry)
                if status == 404:
                    entry["when"] = "not_found"
                out.append(entry)
            elif isinstance(node, ast.Call):
                name = (_dotted(node.func) or "").rsplit(".", 1)[-1]
                if name == "abort" and node.args and isinstance(_const(node.args[0]), int):
                    code = int(_const(node.args[0]))
                    entry = {"status": code}
                    if code in self.error_bodies:
                        entry["literal"] = self.error_bodies[code]
                    if code == 404:
                        entry["when"] = "not_found"
                    out.append(entry)
                elif name in {"get_or_404", "first_or_404", "one_or_404"}:
                    entry = {"status": 404, "when": "not_found"}
                    if 404 in self.error_bodies:
                        entry["literal"] = self.error_bodies[404]
                    out.append(entry)
        return out

    # -- decorators ------------------------------------------------------------------------

    def decorator(self, mod: _Module, dec: ast.expr) -> dict[str, Any]:
        """What a view decorator does: ``{auth}``, ``{roles, policy}`` or ``{name}``."""
        call = dec if isinstance(dec, ast.Call) else None
        name = _dotted(call.func if call else dec) or mod.source(dec)
        short = name.rsplit(".", 1)[-1]
        origin = self.origin(mod, name)
        if short in {"login_required", "fresh_login_required"} and "flask_login" in origin:
            return {"auth": True}
        if short in {"jwt_required", "auth_required", "token_required"} and origin.startswith(
            ("flask_jwt_extended", "flask_security", "flask_httpauth")
        ):
            return {"auth": True}
        found = self.resolve(mod, name.split(".")[0]) if "." not in name else None
        fn = found[0].functions.get(found[1]) if found else None
        if fn is None or found is None:
            return {"name": name}
        owner = found[0]
        inner = next((n for n in fn.body if isinstance(n, ast.FunctionDef)), None)
        if call is not None and inner is not None:  # a factory: its decorator is inside
            inner = next((n for n in inner.body if isinstance(n, ast.FunctionDef)), inner)
        checked = inner or fn
        answers = self.returns(checked, owner)
        codes = {a["status"] for a in answers}
        if 403 in codes:
            condition = next((n.test for n in _own_nodes(checked) if isinstance(n, ast.If)), None)
            text = owner.source(condition) if condition is not None else ""
            roles = re.findall(r"\bis_(\w+)\b", text)
            roles = [r for r in roles if r not in {"authenticated", "active", "anonymous"}]
            if call is not None:
                roles += [v for v in (_const(a) for a in call.args) if isinstance(v, str)]
            if not roles:
                roles = [short.removesuffix("_required")]
            return {
                "roles": roles,
                "policy": self.policy(name, fn, owner, text, roles),
                "denied": self.error_bodies.get(403, _NOT),
            }
        if 401 in codes:
            return {"auth": True}
        return {"name": name}

    def policy(
        self,
        name: str,
        fn: ast.FunctionDef | ast.AsyncFunctionDef,
        mod: _Module,
        rule: str,
        roles: list[str],
    ) -> str:
        if name in self.policies:
            return self.policies[name]
        policy_id = self.model.new_id("POL", name)
        self.policies[name] = policy_id
        for role in roles:
            if not any(r["name"] == role for r in self.model.roles):
                self.model.roles.append({"id": self.model.new_id("ROLE", role), "name": role})
        self.model.policies.append(
            {
                "id": policy_id,
                "subject": None,
                "action": fn.name,
                "rule": rule or fn.name,
                "rule_lang": "python",
                "roles": roles,
                "provenance": provenance([mod.ref(fn)], f"{EXTRACTOR}_decorator", 0.85),
            }
        )
        return policy_id

    def guards(self) -> None:
        """``@bp.before_request`` hooks that refuse anonymous requests guard the whole target."""
        for mod in self.modules.values():
            for fn in ast.walk(mod.tree):
                if not isinstance(fn, ast.FunctionDef | ast.AsyncFunctionDef):
                    continue
                for dec in fn.decorator_list:
                    name = _dotted(dec) or ""
                    if not name.endswith(".before_request"):
                        continue
                    target = self.target_of(mod, ast.Name(id=name.split(".")[0]))
                    codes = {a["status"] for a in self.returns(fn, mod)}
                    text = mod.source(fn)
                    if target is not None and (
                        401 in codes or "login_manager.unauthorized" in text
                    ):
                        target.guards.append({"auth": True})

    # -- endpoints -------------------------------------------------------------------------

    def routes(self) -> None:
        mounted: dict[str, list[tuple[str, list[dict[str, Any]], str]]] = {}
        apps = [t for t in self.targets.values() if t.kind == "app"]
        if not apps:
            self.model.gap("(project)", "no Flask application (Flask(__name__)) was found")

        def walk(
            key: str,
            prefix: str,
            override: str | None,
            guards: list[dict[str, Any]],
            names: str,
            seen: frozenset[str],
        ) -> None:
            """``override``: the ``url_prefix`` given to ``register_blueprint``, which replaces
            the blueprint's own."""
            if key in seen:
                return
            target = self.targets[key]
            own = override if override is not None else target.prefix
            here = _join(prefix, own) if target.kind == "blueprint" else prefix
            name = f"{names}.{target.name}".strip(".") if target.kind == "blueprint" else ""
            guarded = [*guards, *target.guards]
            mounted.setdefault(key, []).append((here, guarded, name))
            for child, child_prefix in target.mounts:
                if child in self.targets:
                    walk(child, here, child_prefix, guarded, name, seen | {key})

        for app in apps:
            walk(f"{app.module}.{app.var}", "", None, [], "", frozenset())
        for key, target in self.targets.items():
            if key not in mounted and target.kind == "blueprint":
                mod = self.modules[target.module]
                self.unmapped.append(
                    f"{mod.ref(target.node)} blueprint {target.name} (never registered)"
                )
        for mod in self.modules.values():
            for fn in ast.walk(mod.tree):
                if isinstance(fn, ast.FunctionDef | ast.AsyncFunctionDef):
                    self.view(mod, fn, mounted)

    def view(
        self,
        mod: _Module,
        fn: ast.FunctionDef | ast.AsyncFunctionDef,
        mounted: dict[str, list[tuple[str, list[dict[str, Any]], str]]],
    ) -> None:
        decorators = fn.decorator_list
        for index, dec in enumerate(decorators):
            if not isinstance(dec, ast.Call) or not isinstance(dec.func, ast.Attribute):
                continue
            verb = dec.func.attr
            if verb not in {"route", *ROUTE_VERBS}:
                continue
            target = self.target_of(mod, dec.func.value)
            if target is None:
                continue
            rule = _const(dec.args[0]) if dec.args else _NOT
            if not isinstance(rule, str):
                self.model.gap(mod.ref(dec), "a route whose rule is not a literal")
                continue
            if verb == "route":
                methods = _const(_kw(dec, "methods"))
                methods = (
                    [str(m).upper() for m in methods]
                    if isinstance(methods, list | tuple)
                    else ["GET"]
                )
            else:
                methods = [ROUTE_VERBS[verb]]
            for above in decorators[:index]:
                effect = self.decorator(mod, above)
                if effect.get("auth") or effect.get("roles"):
                    self.model.gap(
                        mod.ref(above),
                        f"{mod.source(above)} is above the route "
                        f"decorator of {fn.name}, so it does not guard the view",
                    )
            effects = [
                self.decorator(mod, d)
                for d in decorators[index + 1 :]
                if not (
                    isinstance(d, ast.Call)
                    and isinstance(d.func, ast.Attribute)
                    and d.func.attr in {"route", *ROUTE_VERBS}
                )
            ]
            key = f"{target.module}.{target.var}"
            places = mounted.get(key)
            if not places:
                continue
            for prefix, guards, bp_name in places:
                for method in methods:
                    if method not in METHODS:
                        continue
                    self.endpoint(
                        mod,
                        fn,
                        dec,
                        method,
                        rule,
                        prefix,
                        [*guards, *effects],
                        bp_name,
                        len(methods) > 1 or len(places) > 1,
                    )

    def endpoint(
        self,
        mod: _Module,
        fn: ast.FunctionDef | ast.AsyncFunctionDef,
        dec: ast.Call,
        method: str,
        rule: str,
        prefix: str,
        effects: list[dict[str, Any]],
        bp_name: str,
        several: bool,
    ) -> None:
        path, problems, constrained = _path(rule)
        full = _join(prefix, path)
        ref = mod.ref(dec)
        for problem in problems:
            self.model.gap(ref, f"{method} {full}: {problem}")
        signed_in = any(e.get("auth") for e in effects) or any(e.get("roles") for e in effects)
        roles = [r for e in effects for r in e.get("roles", [])]
        stem = mod.name.rsplit(".", 1)[-1] if not mod.path.endswith("__init__.py") else "app"
        handler = f"{stem}.{fn.name}"
        endpoint_name = f"{bp_name}.{fn.name}" if bp_name else fn.name
        endpoint: dict[str, Any] = {
            "id": self.model.new_id(
                "EP", f"{bp_name or 'app'}-{fn.name}" + (f"-{method}" if several else "")
            ),
            "method": method,
            "path": full,
            "name": endpoint_name,
            "handler": handler,
            "auth": {"scheme": self.auth_scheme if signed_in else None, "required": signed_in},
            "authorization": list(dict.fromkeys(e["policy"] for e in effects if e.get("policy"))),
            "roles": list(dict.fromkeys(roles)),
            "middleware": [e["name"] for e in effects if e.get("name")],
            "responses": [],
            "side_effects": [],
            "provenance": provenance([ref, mod.ref(fn)], f"{EXTRACTOR}_route", 0.9),
        }
        responses = self.returns(fn, mod, method)
        schema = self.request_schema(mod, fn)
        if schema is not None:
            endpoint["request"] = {"content_type": "application/json", "schema_ref": schema}
            if self.invalid_status:
                responses.append({"status": self.invalid_status, "when": "invalid"})
            else:
                self.model.gap(
                    ref, f"{method} {full}: a ValidationError no error handler catches answers 500"
                )
        if signed_in:
            entry = {**self.unauthorized, "when": "anonymous"}
            responses.append(entry)
        if roles:
            denied = next((e.get("denied", _NOT) for e in effects if e.get("roles")), _NOT)
            entry = {"status": 403, "when": "denied"}
            if denied is not _NOT:
                entry["literal"] = denied
            responses.append(entry)
        if constrained:
            responses.append({"status": 404, "when": "constraint"})
        unique: dict[str, dict[str, Any]] = {}
        for entry in responses:
            unique.setdefault(repr(sorted(entry.items(), key=lambda kv: kv[0])), entry)
        endpoint["responses"] = list(unique.values())
        self.model.endpoints.append(endpoint)

    def request_schema(self, mod: _Module, fn: ast.AST) -> str | None:
        for node in _own_nodes(fn):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
                continue
            if node.func.attr != "load":
                continue
            owner = node.func.value
            cls: tuple[_Module, ast.ClassDef] | None = None
            if isinstance(owner, ast.Call):  # BookSchema().load(...)
                found = self.resolve(mod, _dotted(owner.func) or "")
                if found and found[1] in found[0].classes:
                    cls = (found[0], found[0].classes[found[1]])
            elif isinstance(owner, ast.Name):  # book_schema.load(...)
                found = self.resolve(mod, owner.id)
                value = found[0].assigns.get(found[1]) if found else None
                if found and isinstance(value, ast.Call):
                    inner = self.resolve(found[0], _dotted(value.func) or "")
                    if inner and inner[1] in inner[0].classes:
                        cls = (inner[0], inner[0].classes[inner[1]])
            if cls is None:
                continue
            partial = _const(_kw(node, "partial")) is True
            name = f"{cls[1].name}.partial" if partial else cls[1].name
            if name not in self.schemas:
                schema_id = self.model.new_id("SCH", name)
                self.schemas[name] = schema_id
                self.model.schemas.append(
                    {
                        "id": schema_id,
                        "name": name,
                        "json_schema": marshmallow_schema(cls[1], cls[0], partial=partial),
                        "provenance": provenance(
                            [cls[0].ref(cls[1])], f"{EXTRACTOR}_marshmallow", 0.85
                        ),
                    }
                )
            return self.schemas[name]
        return None

    # -- models ----------------------------------------------------------------------------

    def entities(self) -> None:
        for orm in ORMS:
            if orm in self.packages:
                self.model.gap("requirements", f"models defined with {orm} are not read", 0.7)
        models: list[tuple[_Module, ast.ClassDef]] = []
        for mod in self.modules.values():
            for node in ast.walk(mod.tree):
                if not isinstance(node, ast.ClassDef):
                    continue
                bases = [_dotted(b) or "" for b in node.bases]
                mapped = any(
                    b.endswith(".Model") or b in {"Model", "Base", "DeclarativeBase"} for b in bases
                )
                has_columns = any(isinstance(s, ast.Assign | ast.AnnAssign) for s in node.body)
                if mapped and node.name != "Base" and has_columns:
                    models.append((mod, node))
            for node in ast.walk(mod.tree):
                if (
                    isinstance(node, ast.Call)
                    and (_dotted(node.func) or "").endswith(".Table")
                    and (node.args and isinstance(_const(node.args[0]), str))
                ):
                    self.model.gap(
                        mod.ref(node), f"the association table {_const(node.args[0])} is not read"
                    )
        hashed = any(
            p in self.packages
            for p in ("werkzeug", "flask", "bcrypt", "flask-bcrypt", "passlib", "argon2-cffi")
        )
        tables: dict[str, str] = {}
        built: list[tuple[_Module, ast.ClassDef, dict[str, Any], list[tuple[str, ast.Call]]]] = []
        for mod, cls in models:
            table = next(
                (
                    _const(s.value)
                    for s in cls.body
                    if isinstance(s, ast.Assign)
                    and any(isinstance(t, ast.Name) and t.id == "__tablename__" for t in s.targets)
                ),
                _NOT,
            )
            name = table if isinstance(table, str) else snake(cls.name)
            fields: list[dict[str, Any]] = []
            relations: list[tuple[str, ast.Call]] = []
            constraints: list[dict[str, Any]] = []
            indexes: list[dict[str, Any]] = []
            for stmt in cls.body:
                target, value, annotation = None, None, None
                if (
                    isinstance(stmt, ast.Assign)
                    and len(stmt.targets) == 1
                    and isinstance(stmt.targets[0], ast.Name)
                ):
                    target, value = stmt.targets[0].id, stmt.value
                elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                    target, value, annotation = stmt.target.id, stmt.value, stmt.annotation
                if target is None:
                    continue
                if target == "__table_args__":
                    for item in value.elts if isinstance(value, ast.Tuple | ast.List) else []:
                        if not isinstance(item, ast.Call):
                            continue
                        kind = (_dotted(item.func) or "").rsplit(".", 1)[-1]
                        columns = [c for c in (_const(a) for a in item.args) if isinstance(c, str)]
                        if kind == "UniqueConstraint":
                            constraints.append({"kind": "unique", "fields": columns})
                        elif kind == "Index":
                            indexes.append({"fields": columns[1:]})
                    continue
                call = value if isinstance(value, ast.Call) else None
                func = (_dotted(call.func) or "").rsplit(".", 1)[-1] if call else ""
                if func in {"relationship", "relation"} and call is not None:
                    relations.append((target, call))
                    continue
                if func not in {"Column", "mapped_column"} and not (
                    annotation is not None and "Mapped" in ast.unparse(annotation) and call is None
                ):
                    continue
                f = self.column(target, call, annotation, mod)
                if f is not None:
                    if hashed and f["name"] in _PASSWORD_COLUMNS:
                        f["semantic"] = "password_hash"
                    fields.append(f)
            entity_id = self.model.new_id("ENT", cls.name)
            tables[name] = entity_id
            entity: dict[str, Any] = {
                "id": entity_id,
                "name": cls.name,
                "table": name,
                "fields": fields,
                "relations": [],
                "constraints": constraints,
                "indexes": indexes,
                "provenance": provenance([mod.ref(cls)], f"{EXTRACTOR}_model", 0.9),
            }
            self.model.entities.append(entity)
            built.append((mod, cls, entity, relations))
        by_class = {e["name"]: e for e in self.model.entities}
        for f_entity in self.model.entities:
            for f in f_entity["fields"]:
                ref = f.get("references")
                if ref and ref.get("table") in tables:
                    ref["entity"] = tables[ref["table"]]
        for _mod, _cls, entity, relations in built:
            for attr, call in relations:
                target_name = _const(call.args[0]) if call.args else _NOT
                other = by_class.get(target_name) if isinstance(target_name, str) else None
                if other is None:
                    continue
                own_fk = next(
                    (
                        f["name"]
                        for f in entity["fields"]
                        if (f.get("references") or {}).get("table") == other["table"]
                    ),
                    None,
                )
                their_fk = next(
                    (
                        f["name"]
                        for f in other["fields"]
                        if (f.get("references") or {}).get("table") == entity["table"]
                    ),
                    None,
                )
                single = _const(_kw(call, "uselist")) is False
                kind = "many_to_one" if own_fk else ("one_to_one" if single else "one_to_many")
                entity["relations"].append(
                    {"name": attr, "kind": kind, "target": other["id"], "fk": own_fk or their_fk}
                )
                backref = _kw(call, "backref")
                back_name = _const(backref) if backref is not None else _NOT
                if isinstance(backref, ast.Call) and backref.args:
                    back_name = _const(backref.args[0])
                if isinstance(back_name, str):
                    back_kind = "one_to_many" if kind == "many_to_one" else "many_to_one"
                    other["relations"].append(
                        {
                            "name": back_name,
                            "kind": back_kind,
                            "target": entity["id"],
                            "fk": own_fk or their_fk,
                        }
                    )
        self.migrations(tables)

    def column(
        self, name: str, call: ast.Call | None, annotation: ast.expr | None, mod: _Module
    ) -> dict[str, Any] | None:
        f: dict[str, Any] = {"name": name}
        args = list(call.args) if call else []
        if args and isinstance(_const(args[0]), str):
            f["column"] = _const(args.pop(0))
        kind_node = next(
            (
                a
                for a in args
                if not (isinstance(a, ast.Call) and (_dotted(a.func) or "").endswith("ForeignKey"))
            ),
            None,
        )
        type_name = None
        if kind_node is not None:
            type_name = (
                _dotted(kind_node.func if isinstance(kind_node, ast.Call) else kind_node) or ""
            ).rsplit(".", 1)[-1]
        nullable_hint = None
        if type_name is None and annotation is not None:
            text = ast.unparse(annotation)
            inner = re.search(r"Mapped\[(.*)\]", text)
            inner_text = inner.group(1) if inner else text
            nullable_hint = "Optional[" in inner_text or "None" in inner_text
            base = re.sub(r"Optional\[|\]|\s*\|\s*None", "", inner_text).strip()
            f["type"] = _ANNOTATION_TYPES.get(base.rsplit(".", 1)[-1], base or "unknown")
        else:
            f["type"] = _COLUMN_TYPES.get(type_name or "", type_name or "unknown")
        if isinstance(kind_node, ast.Call):
            values = [_const(a) for a in kind_node.args]
            if (
                type_name in {"String", "Unicode", "VARCHAR", "CHAR"}
                and values
                and isinstance(values[0], int)
            ):
                f["max_length"] = values[0]
            elif type_name in {"Numeric", "DECIMAL"}:
                precision = values[0] if values else _const(_kw(kind_node, "precision"))
                scale = values[1] if len(values) > 1 else _const(_kw(kind_node, "scale"))
                if isinstance(precision, int) and isinstance(scale, int):
                    f["precision"], f["scale"] = precision, scale
            elif type_name == "DateTime" and _const(_kw(kind_node, "timezone")) is True:
                f["timezone"] = "offset"
            elif type_name == "Enum":
                choices = [v for v in values if isinstance(v, str)]
                if choices:
                    f["enum"] = choices
                elif kind_node.args:
                    f["enum_class"] = mod.source(kind_node.args[0])
        options = {k.arg: k.value for k in (call.keywords if call else [])}
        pk = _const(options.get("primary_key")) is True
        nullable = _const(options.get("nullable"))
        f["nullable"] = (
            nullable
            if isinstance(nullable, bool)
            else bool(nullable_hint)
            if nullable_hint is not None
            else not pk
        )
        if pk:
            f["pk"] = True
            f["nullable"] = False
            if f["type"] == "integer":
                f["generated"] = "auto_increment"
        for flag in ("unique", "index"):
            if _const(options.get(flag)) is True:
                f["unique" if flag == "unique" else "indexed"] = True
        for key in ("default", "server_default"):
            if key in options:
                value = _const(options[key])
                text = mod.source(options[key])
                f["default"] = (
                    value
                    if value is not _NOT
                    else ("now" if re.search(r"utcnow|\bnow\b|func\.now", text) else text)
                )
        for arg in call.args if call else []:
            if isinstance(arg, ast.Call) and (_dotted(arg.func) or "").endswith("ForeignKey"):
                target = _const(arg.args[0]) if arg.args else _NOT
                if isinstance(target, str) and "." in target:
                    table, column = target.rsplit(".", 1)
                    f["references"] = {"table": table, "column": column}
                    on_delete = _const(_kw(arg, "ondelete"))
                    if isinstance(on_delete, str):
                        f["references"]["on_delete"] = on_delete.lower().replace(" ", "_")
        return f

    def migrations(self, tables: dict[str, str]) -> None:
        versions = next(
            (
                p
                for p in (self.root / "migrations" / "versions", self.root / "alembic" / "versions")
                if p.is_dir()
            ),
            None,
        )
        if versions is None:
            return
        created: dict[str, str] = {}
        for path in sorted(versions.glob("*.py")):
            rel = path.relative_to(self.root).as_posix()
            text = path.read_text(encoding="utf-8", errors="replace")
            upgrade = text.split("def downgrade", 1)[0]
            for m in re.finditer(r"op\.create_table\(\s*['\"](\w+)['\"]", upgrade):
                created.setdefault(m.group(1), f"{rel}:{upgrade.count(chr(10), 0, m.start()) + 1}")
        for entity in self.model.entities:
            if entity["table"] in created:
                entity["provenance"]["source_refs"].append(created[entity["table"]])
        for table, ref in created.items():
            if table not in tables:
                self.model.gap(
                    ref, f"table {table} is created by a migration but has no model", 0.8
                )
        self.model.framework_tables.append(
            {
                "id": self.model.new_id("TBL", "alembic_version"),
                "name": "alembic_version",
                "table": "alembic_version",
                "fields": [],
                "provenance": provenance(
                    ["(framework) Alembic (Flask-Migrate)"], f"{EXTRACTOR}_alembic", 0.9
                ),
            }
        )

    # -- auth, jobs, config ----------------------------------------------------------------

    def auth(self) -> None:
        versions = self.detected.get("versions") or {}
        method = None
        for mod in self.modules.values():
            for node in ast.walk(mod.tree):
                if isinstance(node, ast.Call) and (_dotted(node.func) or "").endswith(
                    "generate_password_hash"
                ):
                    explicit = _const(_kw(node, "method"))
                    if isinstance(explicit, str):
                        method = explicit
                    elif method is None:
                        werkzeug = versions.get("werkzeug") or ""
                        major = re.match(r"(\d+)\.(\d+)", werkzeug)
                        method = (
                            "scrypt:32768:8:1"
                            if not major or int(major.group(1)) >= 3
                            else "pbkdf2:sha256:600000"
                            if (int(major.group(1)), int(major.group(2))) >= (2, 3)
                            else "pbkdf2:sha256:260000"
                        )
        password: dict[str, Any] | None = None
        if method:
            password = {
                "algorithm": method.split(":", 1)[0],
                "format": "werkzeug",
                "method": method,
            }
        elif {"bcrypt", "flask-bcrypt"} & self.packages:
            password = {"algorithm": "bcrypt", "prefix": "$2b$"}
        if "flask-login" in self.packages:
            self.auth_scheme = "AUTH-session"
            scheme: dict[str, Any] = {
                "id": "AUTH-session",
                "kind": "session",
                "session": {"driver": "signed_cookie", "secret_config": "SECRET_KEY"},
                "provenance": provenance(
                    self.detected.get("evidence") or [], f"{EXTRACTOR}_auth", 0.8
                ),
            }
            if password:
                scheme["password_hash"] = password
            self.model.auth_schemes.append(scheme)
        if "flask-jwt-extended" in self.packages:
            self.auth_scheme = self.auth_scheme or "AUTH-jwt"
            jwt: dict[str, Any] = {
                "id": "AUTH-jwt",
                "kind": "bearer_jwt",
                "provenance": provenance(
                    self.detected.get("evidence") or [], f"{EXTRACTOR}_auth", 0.8
                ),
            }
            if password:
                jwt["password_hash"] = password
            self.model.auth_schemes.append(jwt)
        for name in ("flask-httpauth", "flask-security", "flask-security-too", "authlib"):
            if name in self.packages:
                self.model.gap("requirements", f"{name} is not read", 0.6)

    def jobs(self) -> None:
        for mod in self.modules.values():
            for fn in ast.walk(mod.tree):
                if not isinstance(fn, ast.FunctionDef | ast.AsyncFunctionDef):
                    continue
                for dec in fn.decorator_list:
                    call = dec if isinstance(dec, ast.Call) else None
                    name = _dotted(call.func if call else dec) or ""
                    click_command = name == "click.command" or (
                        name == "command" and self.origin(mod, name) == "click"
                    )
                    if name.endswith("cli.command") or click_command:
                        label = _const(call.args[0]) if call and call.args else _NOT
                        self.job(mod, fn, label if isinstance(label, str) else fn.name, "command")
                    elif name.endswith((".task", "shared_task")):
                        self.job(mod, fn, fn.name, "queue")
                    elif name.endswith("scheduler.task") and call is not None:
                        self.job(mod, fn, fn.name, "schedule", self.cron(call))
            for node in ast.walk(mod.tree):
                if isinstance(node, ast.Call) and (_dotted(node.func) or "").endswith(".add_job"):
                    func = _dotted(node.args[0]) if node.args else None
                    self.job(mod, node, func or "job", "schedule", self.cron(node))

    def cron(self, call: ast.Call) -> str | None:
        trigger = _const(call.args[1]) if len(call.args) > 1 else _const(_kw(call, "trigger"))
        if isinstance(call.args[0] if call.args else None, ast.Constant):
            trigger = _const(call.args[0])
        if trigger != "cron":
            return None
        parts = []
        for key in ("minute", "hour", "day", "month", "day_of_week"):
            value = _const(_kw(call, key))
            parts.append(str(value) if value is not _NOT else "*")
        return " ".join(parts)

    def job(
        self, mod: _Module, node: ast.AST, name: str, trigger: str, cron: str | None = None
    ) -> None:
        job: dict[str, Any] = {
            "id": self.model.new_id("JOB", name),
            "name": name,
            "trigger": trigger,
            "provenance": provenance([mod.ref(node)], f"{EXTRACTOR}_job", 0.9),
        }
        if cron:
            job["cron"] = cron
        self.model.jobs.append(job)

    def config(self) -> None:
        seen: set[str] = set()
        for env_name in (".env.example", ".flaskenv", ".env.sample"):
            env = self.root / env_name
            if not env.is_file():
                continue
            for n, line in enumerate(env.read_text(encoding="utf-8").splitlines(), 1):
                key, sep, value = line.partition("=")
                key = key.strip().removeprefix("export ").strip()
                if not sep or not key or key.startswith("#") or key in seen:
                    continue
                seen.add(key)
                secret = bool(SECRET.search(key))
                entry: dict[str, Any] = {
                    "key": key,
                    "secret": secret,
                    "source_ref": f"{env_name}:{n}",
                }
                if value.strip() and not secret:
                    entry["default"] = value.strip()
                self.model.config.append(entry)
        config_py = self.root / "config.py"
        extra = [config_py] if config_py.is_file() else []
        sources = [(m.path, m.tree) for m in self.modules.values()]
        for path in extra:
            rel = path.relative_to(self.root).as_posix()
            if rel not in {p for p, _ in sources}:
                with contextlib.suppress(SyntaxError, ValueError):
                    sources.append((rel, ast.parse(path.read_text(encoding="utf-8"))))
        for rel, tree in sources:
            for node in ast.walk(tree):
                env_key: Any = None
                env_default: Any = _NOT
                if isinstance(node, ast.Call) and (_dotted(node.func) or "") in {
                    "os.environ.get",
                    "os.getenv",
                    "environ.get",
                    "getenv",
                }:
                    env_key = _const(node.args[0]) if node.args else None
                    env_default = _const(node.args[1]) if len(node.args) > 1 else _NOT
                elif isinstance(node, ast.Subscript) and _dotted(node.value) in {
                    "os.environ",
                    "environ",
                }:
                    env_key = _const(node.slice)
                if not isinstance(env_key, str) or env_key in seen:
                    continue
                seen.add(env_key)
                hidden = bool(SECRET.search(env_key))
                lineno = getattr(node, "lineno", None) or 1
                item: dict[str, Any] = {
                    "key": env_key,
                    "secret": hidden,
                    "source_ref": f"{rel}:{lineno}",
                }
                if env_default is not _NOT and not hidden and env_default is not None:
                    item["default"] = env_default
                self.model.config.append(item)

    # -- screens ---------------------------------------------------------------------------

    def template(self, view: str) -> Path | None:
        if not re.fullmatch(r"[\w\-.]+(/[\w\-.]+)*", view) or ".." in view:
            return None
        for folder in sorted(self.root.rglob("templates")):
            parts = folder.relative_to(self.root).parts
            if any(p in SKIPPED_DIRS or p in {".venv", "venv", "site-packages"} for p in parts):
                continue
            path = folder / view
            if path.is_file() and path.stat().st_size <= MAX_FILE_BYTES:
                return path
        return None

    def screens(self) -> None:
        layouts: dict[str, str | None] = {}

        def layout(view: str) -> str | None:
            if view in layouts:
                return layouts[view]
            path = self.template(view)
            if path is None:
                layouts[view] = None
                return None
            read = views.read(path.read_text(encoding="utf-8", errors="replace"), dialect="jinja")
            rel = path.relative_to(self.root).as_posix()
            layouts[view] = self.model.new_id("LAYOUT", view.removesuffix(".html"))
            self.model.layouts.append(
                {
                    "id": layouts[view],
                    "view": view,
                    "template": rel,
                    "title": read["title"],
                    "navigation": read["links"],
                    "actions": read["actions"],
                    "signed_in_parts": read["signed_in_parts"],
                    "provenance": provenance([rel], f"{EXTRACTOR}_views", 0.85),
                }
            )
            return layouts[view]

        for endpoint in self.model.endpoints:
            if endpoint["method"] != "GET":
                continue
            response = next((r for r in endpoint["responses"] if r.get("view")), None)
            if response is None:
                continue
            view = str(response["view"])
            path = self.template(view)
            refs = endpoint["provenance"]["source_refs"]
            if path is None:
                self.model.gap(refs[0], f"the template {view} is not in a templates folder", 0.7)
                continue
            rel = path.relative_to(self.root).as_posix()
            read = views.read(path.read_text(encoding="utf-8", errors="replace"), dialect="jinja")
            self.model.screens.append(
                {
                    "id": self.model.new_id("UI", view.removesuffix(".html")),
                    "name": response.get("title") or read["title"] or read["heading"] or view,
                    "endpoint_id": endpoint["id"],
                    "view": view,
                    "template": rel,
                    "layout_id": layout(read["extends"]) if read["extends"] else None,
                    "heading": read["heading"],
                    "fields": read["fields"],
                    "actions": read["actions"],
                    "links": read["links"],
                    "provenance": provenance([rel, *refs[:1]], f"{EXTRACTOR}_views", 0.85),
                }
            )

    def unrouted(self) -> None:
        """Public functions of the view modules that no route reaches."""
        routed = {(e["provenance"]["source_refs"][1]) for e in self.model.endpoints}
        view_modules = {r.split(":", 1)[0] for r in routed}
        for mod in self.modules.values():
            if mod.path not in view_modules:
                continue
            for fn in mod.functions.values():
                if fn.name.startswith("_") or mod.ref(fn) in routed or fn.decorator_list:
                    continue
                if any(
                    isinstance(n, ast.Return)
                    and isinstance(n.value, ast.Call)
                    and (_dotted(n.value.func) or "").endswith(("jsonify", "render_template"))
                    for n in _own_nodes(fn)
                ):
                    self.unmapped.append(f"{mod.ref(fn)} {fn.name} (no route)")

    def run(self) -> dict[str, Any]:
        self.load()
        self.find_targets()
        self.handlers()
        self.auth()
        self.guards()
        self.routes()
        self.entities()
        self.jobs()
        self.config()
        self.screens()
        self.unrouted()
        return self.model.to_dict(unmapped=self.unmapped)


def extract(root: Path) -> dict[str, Any]:
    """The AppModel of the Flask application at ``root``."""
    return _Extraction(root, detect(root) or {}).run()
