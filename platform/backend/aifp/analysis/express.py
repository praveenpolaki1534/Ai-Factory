"""Express source into the AppModel (15 §5.2, static half; mapping catalogue 15 §7.5).

What is read, and from where:

- **Detection**: a ``package.json`` at the root whose dependencies include ``express`` (and not
  ``@nestjs/core``); the Express major version, the language (TypeScript when the project has
  ``typescript`` or a ``tsconfig.json``) and the package manager from the lockfile.
- **Modules**: every ``.js``/``.cjs``/``.mjs``/``.ts`` file outside dependencies, tests, static
  assets and views; their ``require``/``import`` bindings and their exports (``module.exports``,
  ``exports.x``, ``export``), so a name used in a route is followed to the function it is.
- **Routes**: the applications (``express()``) and routers (``express.Router()``); every
  ``app.get(...)``/``router.post(...)``/``router.route(p).get(...)`` with its middleware, every
  ``use(path, ..., router)`` mount (prefixes compose, ``:param`` becomes ``{param}``), and the
  middleware a ``use`` puts before the routes registered after it, in source order.
- **Middleware**, by what its code does: a function that answers 401 signs in, a factory called
  with literals whose function answers 403 checks a role (a ``POL-`` per call), a function that
  calls ``validationResult`` ends the express-validator chains before it; the rest are listed.
- **Requests**: express-validator chains (``body('email').isEmail()``) as JSON schemas, with the
  sanitizers they apply kept; **responses**: ``res.status(n).json(...)``, ``sendStatus``,
  ``render`` (a page), ``redirect``, constant bodies, and what the middleware answers.
- **Knex migrations** (the knexfile's directory, default ``migrations/``) in file order as the
  entities: ``createTable``/``alterTable`` columns, modifiers, keys and indexes; Knex's own
  tables as framework tables.
- **Auth**: ``jsonwebtoken`` (the claims signed, the lifetime, the secret's variable) and the
  bcrypt cost; ``express-session``. **Jobs**: ``node-cron`` schedules. **Config**:
  ``.env.example`` and every ``process.env.X``. **Screens**: EJS templates the routes render.

Dynamic constructs (a path built at run time, routes registered in a loop, an ORM's models) are
gaps, never guessed.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from aifp.analysis import views
from aifp.analysis.appmodel import AppModel, provenance
from aifp.analysis.source import (
    QUOTES,
    Source,
    close_of,
    files,
    literal,
    load,
    singular,
    string_end,
)

EXTRACTOR = "static_express"
SUFFIXES = (".js", ".cjs", ".mjs", ".ts")
SKIPPED = frozenset(
    {
        "public",
        "static",
        "assets",
        "test",
        "tests",
        "__tests__",
        "spec",
        "coverage",
        "views",
        "data",
        "migrations",
        "seeds",
    }
)
VERBS = ("get", "post", "put", "patch", "delete")
VALIDATORS = frozenset({"body", "check", "query", "param", "header", "cookie"})
SANITIZERS = frozenset(
    {
        "trim",
        "ltrim",
        "rtrim",
        "escape",
        "unescape",
        "normalizeEmail",
        "toInt",
        "toFloat",
        "toBoolean",
        "toDate",
        "toLowerCase",
        "toUpperCase",
        "blacklist",
        "whitelist",
        "stripLow",
        "customSanitizer",
    }
)
ORMS = (
    "sequelize",
    "mongoose",
    "typeorm",
    "@prisma/client",
    "objection",
    "bookshelf",
    "@mikro-orm/core",
)
QUEUES = ("bull", "bullmq", "agenda", "bee-queue", "kue")
SECRET = re.compile(r"(KEY|SECRET|PASSWORD|TOKEN|PASS)$")
KNEX_TABLES = ("knex_migrations", "knex_migrations_lock")
_IDENT = r"[A-Za-z_$][\w$]*"
_PASSWORD_COLUMNS = frozenset(
    {
        "password",
        "password_hash",
        "password_digest",
        "passwd",
        "hashed_password",
        "encrypted_password",
    }
)


# --- detection ---------------------------------------------------------------------------------


def _package(root: Path) -> dict[str, Any] | None:
    path = root / "package.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def detect(root: Path) -> dict[str, Any] | None:
    package = _package(root)
    if package is None:
        return None
    deps: dict[str, str] = {
        **(package.get("devDependencies") or {}),
        **(package.get("dependencies") or {}),
    }
    if "express" not in (package.get("dependencies") or {}) or "@nestjs/core" in deps:
        return None
    major = re.search(r"(\d+)", str(deps["express"]))
    typescript = "typescript" in deps or (root / "tsconfig.json").is_file()
    manager = (
        "pnpm"
        if (root / "pnpm-lock.yaml").is_file()
        else "yarn"
        if (root / "yarn.lock").is_file()
        else "npm"
    )
    return {
        "stack": "express",
        "language": "typescript" if typescript else "javascript",
        "version": major.group(1) if major else None,
        "package_manager": manager,
        "evidence": ["package.json"],
        "packages": sorted(deps),
    }


# --- reading JavaScript ------------------------------------------------------------------------


def _skip_ws(text: str, i: int) -> int:
    while i < len(text) and text[i].isspace():
        i += 1
    return i


def _spans(text: str, start: int, end: int, sep: str = ",") -> list[tuple[int, int]]:
    """``text[start:end]`` split at ``sep`` outside brackets and strings, as stripped spans."""
    spans: list[tuple[int, int]] = []
    depth, i, first = 0, start, start
    while i < end:
        ch = text[i]
        if ch in QUOTES:
            i = string_end(text, i)
            continue
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif ch == sep and depth == 0:
            spans.append((first, i))
            first = i + 1
        i += 1
    spans.append((first, end))
    out = []
    for s, e in spans:
        while s < e and text[s].isspace():
            s += 1
        while e > s and text[e - 1].isspace():
            e -= 1
        if s < e:
            out.append((s, e))
    return out


_CONTINUES = ".?:+-*/%&|,=([<>!"


def expr_end(text: str, i: int) -> int:
    """Where the expression starting at ``i`` ends: a ``;``, ``,`` or closing bracket at its
    own level, or a line break the next line does not continue."""
    depth, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch in QUOTES:
            i = string_end(text, i)
            continue
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            if depth == 0:
                return i
            depth -= 1
        elif depth == 0 and ch in ";,":
            return i
        elif depth == 0 and ch == "\n":
            j = _skip_ws(text, i)
            if j >= n or text[j] not in _CONTINUES:
                return i
        i += 1
    return n


@dataclass
class _Fn:
    name: str | None
    params: list[str]
    body: str
    start: int  # of the whole function
    body_start: int
    end: int


def _param_names(text: str) -> list[str]:
    names = []
    for part in [p.strip() for p in text.split(",")]:
        m = re.match(rf"\s*(?:\.\.\.)?({_IDENT})", part)
        names.append(m.group(1) if m else part)
    return names


_FUNCTION = re.compile(rf"(?:async\s+)?function\b\s*\*?\s*({_IDENT})?\s*\(")
_ARROW_ONE = re.compile(rf"(?:async\s+)?({_IDENT})\s*=>")
_ARROW = re.compile(r"(?:async\s+)?\(")


def function_at(text: str, i: int) -> _Fn | None:
    """The function expression or declaration that starts at ``text[i]``, if one does."""
    i = _skip_ws(text, i)
    m = _FUNCTION.match(text, i)
    if m:
        close = close_of(text, m.end() - 1)
        brace = _skip_ws(text, close + 1)
        if brace >= len(text) or text[brace] not in "{:":
            return None
        if text[brace] == ":":  # a TypeScript return type
            brace = text.find("{", brace)
            if brace < 0:
                return None
        end = close_of(text, brace)
        return _Fn(
            m.group(1),
            _param_names(text[m.end() : close]),
            text[brace + 1 : end],
            i,
            brace + 1,
            end + 1,
        )
    m = _ARROW_ONE.match(text, i)
    if m:
        params, after = [m.group(1)], m.end()
    else:
        m = _ARROW.match(text, i)
        if m is None:
            return None
        close = close_of(text, m.end() - 1)
        arrow = re.compile(r"\s*(?::\s*[\w.<>\[\]|\s]+?)?\s*=>").match(text, close + 1)
        if arrow is None:
            return None
        params, after = _param_names(text[m.end() : close]), arrow.end()
    brace = _skip_ws(text, after)
    if brace < len(text) and text[brace] == "{":
        end = close_of(text, brace)
        return _Fn(None, params, text[brace + 1 : end], i, brace + 1, end + 1)
    end = expr_end(text, after)
    return _Fn(None, params, text[after:end], i, after, end)


def js_value(text: str) -> Any:
    """A JavaScript literal (string, number, boolean, null, or an object or array of those) as
    JSON; ``_NOT`` when it is anything else."""
    text = text.strip()
    if not text:
        return _NOT
    if text[0] in QUOTES:
        value = literal(text)
        return _NOT if value is None else value
    if re.fullmatch(r"-?\d+", text):
        return int(text)
    if re.fullmatch(r"-?\d*\.\d+", text):
        return float(text)
    if text in {"true", "false"}:
        return text == "true"
    if text == "null":
        return None
    if text[0] == "[" and close_of(text, 0) == len(text) - 1:
        items = [js_value(text[s:e]) for s, e in _spans(text, 1, len(text) - 1)]
        return _NOT if any(v is _NOT for v in items) else items
    if text[0] == "{" and close_of(text, 0) == len(text) - 1:
        out: dict[str, Any] = {}
        for s, e in _spans(text, 1, len(text) - 1):
            key, sep, value = _split_colon(text[s:e])
            name = literal(key) if key[:1] in QUOTES else key
            if not sep or name is None or not re.fullmatch(r"[\w$\-]+", name):
                return _NOT
            out[name] = js_value(value)
            if out[name] is _NOT:
                return _NOT
        return out
    return _NOT


_NOT = object()


def _split_colon(part: str) -> tuple[str, str, str]:
    """``key: value`` at the top level of an object member."""
    i, depth = 0, 0
    while i < len(part):
        ch = part[i]
        if ch in QUOTES:
            i = string_end(part, i)
            continue
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif ch == ":" and depth == 0:
            return part[:i].strip(), ":", part[i + 1 :].strip()
        i += 1
    return part.strip(), "", ""


def _chain(text: str, i: int) -> list[tuple[str, int, int]]:
    """``name(args).other(args)`` from ``i``: ``[(name, args start, args end)]``."""
    calls: list[tuple[str, int, int]] = []
    m = re.compile(rf"\s*({_IDENT})\s*\(").match(text, i)
    while m is not None:
        close = close_of(text, m.end() - 1)
        calls.append((m.group(1), m.end(), close))
        m = re.compile(rf"\s*\.\s*({_IDENT})\s*\(").match(text, close + 1)
    return calls


# --- modules -----------------------------------------------------------------------------------


@dataclass
class _Module:
    src: Source
    imports: dict[str, tuple[str, str | None]] = field(default_factory=dict)  # local → (target,
    exports: dict[str, int] = field(default_factory=dict)  # export) ; export → index of its value
    names: dict[str, int] = field(default_factory=dict)  # top-level name → index of its value
    routers: dict[str, bool] = field(default_factory=dict)  # name → is an application


@dataclass
class _Val:
    kind: str  # function | array | object | call | validator | router | external | unknown
    mod: _Module | None = None
    start: int = 0
    end: int = 0
    fn: _Fn | None = None
    items: list[_Val] = field(default_factory=list)
    callee: _Val | None = None
    args: list[tuple[int, int]] = field(default_factory=list)
    name: str = ""  # the expression as written
    router: tuple[str, str] | None = None

    @property
    def text(self) -> str:
        return self.mod.src.text[self.start : self.end] if self.mod else self.name


def _resolve_target(rel: str, spec: str, known: dict[str, _Module]) -> str:
    """A ``require``/``import`` specifier as a module path (relative ones), else the package."""
    if not spec.startswith("."):
        return spec
    base = Path(rel).parent
    parts: list[str] = []
    for piece in (base / spec).as_posix().split("/"):
        if piece == "..":
            if parts:
                parts.pop()
        elif piece not in {".", ""}:
            parts.append(piece)
    joined = "/".join(parts)
    for candidate in (
        joined,
        *(joined + s for s in SUFFIXES),
        *(f"{joined}/index{s}" for s in SUFFIXES),
    ):
        if candidate in known:
            return candidate
    return joined


_REQUIRE = r"require\(\s*['\"]([^'\"]+)['\"]\s*\)"
_DECL = re.compile(rf"(?<![\w$.])(?:var|let|const)\s+({_IDENT})\s*(?::\s*[\w.<>\[\]|]+\s*)?=(?!=)")
_DESTRUCTURE = re.compile(rf"(?<![\w$.])(?:var|let|const)\s*\{{([^}}]*)\}}\s*=\s*{_REQUIRE}")
_FUNC_DECL = re.compile(rf"(?<![\w$.])(?:export\s+)?(?:async\s+)?function\s*\*?\s*({_IDENT})\s*\(")
_IMPORT = re.compile(
    rf"(?<![\w$.])import\s+(?:({_IDENT})\s*,?\s*)?(?:\*\s+as\s+({_IDENT})|\{{([^}}]*)\}})?\s*"
    r"from\s+['\"]([^'\"]+)['\"]"
)


def _parse_module(src: Source, known: dict[str, _Module]) -> None:
    mod = known[src.path]
    text = src.text
    for m in _DESTRUCTURE.finditer(text):
        target = _resolve_target(src.path, m.group(2), known)
        for part in m.group(1).split(","):
            name, _, alias = part.partition(":")
            if name.strip():
                mod.imports[(alias or name).strip()] = (target, name.strip())
    for m in _IMPORT.finditer(text):
        target = _resolve_target(src.path, m.group(4), known)
        if m.group(1):
            mod.imports[m.group(1)] = (target, "default" if target in known else None)
        if m.group(2):
            mod.imports[m.group(2)] = (target, None)
        for part in (m.group(3) or "").split(","):
            name, _, alias = part.partition(" as ")
            if name.strip():
                mod.imports[(alias or name).strip()] = (target, name.strip())
    for m in _DECL.finditer(text):
        name, value = m.group(1), _skip_ws(text, m.end())
        required = re.compile(rf"{_REQUIRE}\s*(?:\.\s*({_IDENT}))?").match(text, value)
        if required and text[required.end() : expr_end(text, value)].strip() == "":
            target = _resolve_target(src.path, required.group(1), known)
            mod.imports[name] = (target, required.group(2))
            continue
        mod.names.setdefault(name, value)
        if re.compile(
            r"(?:\w+\s*\.\s*)?Router\s*\(|require\(\s*['\"]express['\"]\s*\)\s*\.\s*"
            r"Router\s*\("
        ).match(text, value):
            mod.routers[name] = False
    for m in _FUNC_DECL.finditer(text):
        mod.names.setdefault(
            m.group(1),
            m.start() + (m.group(0).find("export") + 7 if m.group(0).startswith("export") else 0),
        )
        if m.group(0).startswith("export"):
            mod.exports[m.group(1)] = m.start() + 7
    for name, value in list(mod.names.items()):
        call = re.compile(rf"({_IDENT})\s*\(\s*\)").match(text, value)
        if (call and mod.imports.get(call.group(1)) == ("express", None)) or (
            call and mod.imports.get(call.group(1)) == ("express", "default")
        ):
            mod.routers[name] = True
    for m in re.finditer(
        rf"(?<![\w$.])(?:module\.exports|exports)\s*\.\s*({_IDENT})\s*=(?!=)", text
    ):
        mod.exports[m.group(1)] = _skip_ws(text, m.end())
    for m in re.finditer(r"(?<![\w$.])(?:module\.exports\s*=(?!=)|export\s+default\s+)", text):
        mod.exports["default"] = _skip_ws(text, m.end())
    for m in re.finditer(rf"(?<![\w$.])export\s+(?:const|let|var)\s+({_IDENT})", text):
        if m.group(1) in mod.names:
            mod.exports[m.group(1)] = mod.names[m.group(1)]
    for m in re.finditer(r"(?<![\w$.])export\s*\{([^}]*)\}", text):
        for part in m.group(1).split(","):
            name, _, alias = part.partition(" as ")
            if name.strip() in mod.names:
                mod.exports[(alias or name).strip()] = mod.names[name.strip()]


class _Reader:
    """Follows names through a project's modules to the code they stand for."""

    def __init__(self, modules: dict[str, _Module]) -> None:
        self.modules = modules

    def at(self, mod: _Module, i: int, depth: int = 0) -> _Val:
        return self.span(mod, _skip_ws(mod.src.text, i), expr_end(mod.src.text, i), depth)

    def span(self, mod: _Module, s: int, e: int, depth: int = 0) -> _Val:
        text = mod.src.text
        s = min(_skip_ws(text, s), e)
        expr = text[s:e].strip()
        if depth > 12 or not expr:
            return _Val("unknown", mod, s, e, name=expr)
        fn = function_at(text, s)
        if fn is not None and fn.end >= e - (len(text[s:e]) - len(text[s:e].rstrip())):
            return _Val("function", mod, s, e, fn=fn, name=expr)
        if expr[0] == "[":
            close = close_of(text, s)
            return _Val(
                "array",
                mod,
                s,
                e,
                name=expr,
                items=[self.span(mod, a, b, depth + 1) for a, b in _spans(text, s + 1, close)],
            )
        if expr[0] == "{":
            return _Val("object", mod, s, e, name=expr)
        path = re.compile(rf"{_IDENT}(?:\s*\.\s*{_IDENT})*").match(text, s)
        if path is None:
            return _Val("unknown", mod, s, e, name=expr)
        parts = [p.strip() for p in path.group(0).split(".")]
        after = _skip_ws(text, path.end())
        if after < e and text[after] == "(":
            binding = mod.imports.get(parts[0])
            if (
                len(parts) == 1
                and binding
                and binding[0] == "express-validator"
                and (binding[1] in VALIDATORS)
            ):
                return _Val("validator", mod, s, e, name=expr)
            close = close_of(text, after)
            callee = self.path(mod, parts, s, path.end(), depth + 1)
            return _Val(
                "call", mod, s, e, callee=callee, args=_spans(text, after + 1, close), name=expr
            )
        return self.path(mod, parts, s, e, depth + 1)

    def path(self, mod: _Module, parts: list[str], s: int, e: int, depth: int) -> _Val:
        head, rest = parts[0], parts[1:]
        expr = ".".join(parts)
        if head in mod.routers and not rest:
            return _Val("router", mod, s, e, name=expr, router=(mod.src.path, head))
        if head in mod.names:
            value = self.at(mod, mod.names[head], depth)
            return self.member(value, rest, depth) if rest else value
        if head in mod.imports:
            target, export = mod.imports[head]
            other = self.modules.get(target)
            if other is None:
                return _Val(
                    "external",
                    None,
                    name=f"{target}:{'.'.join([export or '', *rest])}".replace(":.", ":"),
                )
            if export is None:
                if not rest:
                    return self.export(other, "default", depth)
                return self.member(self.export(other, rest[0], depth), rest[1:], depth)
            return self.member(self.export(other, export, depth), rest, depth)
        return _Val("external", None, name=expr)

    def export(self, mod: _Module, name: str, depth: int) -> _Val:
        if name in mod.routers and name in mod.exports:  # export const orders = Router()
            return _Val(
                "router",
                mod,
                mod.exports[name],
                mod.exports[name],
                name=name,
                router=(mod.src.path, name),
            )
        if name in mod.exports:
            return self.at(mod, mod.exports[name], depth + 1)
        if name != "default" and "default" in mod.exports:
            return self.member(self.at(mod, mod.exports["default"], depth + 1), [name], depth)
        return _Val("unknown", mod, name=f"{mod.src.path}:{name}")

    def member(self, value: _Val, rest: list[str], depth: int) -> _Val:
        for name in rest:
            if value.kind != "object" or value.mod is None:
                return _Val("unknown", value.mod, name=f"{value.name}.{name}")
            text = value.mod.src.text
            close = close_of(text, value.start)
            found = None
            for a, b in _spans(text, value.start + 1, close):
                key, sep, _ = _split_colon(text[a:b])
                if key.strip("'\"") == name:
                    colon = text.find(":", a)
                    found = (
                        self.span(value.mod, colon + 1, b, depth + 1)
                        if sep
                        else (self.path(value.mod, [name], a, b, depth + 1))
                    )
                    break
            if found is None:
                return _Val("unknown", value.mod, name=f"{value.name}.{name}")
            value = found
        return value

    def flatten(self, value: _Val) -> list[_Val]:
        if value.kind == "array":
            return [v for item in value.items for v in self.flatten(item)]
        return [value]


# --- routes ------------------------------------------------------------------------------------


@dataclass
class _Reg:
    kind: str  # route | use
    method: str
    path: str | None
    args: list[_Val]
    mod: _Module
    start: int
    end: int


def _path(raw: str) -> tuple[str, list[str]]:
    """An Express path as an AppModel path, and what it cannot express."""
    problems: list[str] = []

    def param(m: re.Match[str]) -> str:
        name, pattern, optional = m.group(1), m.group(2), m.group(3)
        if optional:
            problems.append(f"parameter {name} is optional")
        if pattern in {r"(\d+)", r"(\\d+)", "([0-9]+)"}:
            return f"{{{name}:int}}"
        if pattern:
            problems.append(f"parameter {name} has the pattern {pattern}")
        return f"{{{name}}}"

    path = re.sub(r":(\w+)(\([^)]*\))?(\?)?", param, raw)
    if "*" in path:
        problems.append("a wildcard path")
    return path, problems


def _join(*parts: str) -> str:
    segments = [s for p in parts for s in p.strip("/").split("/") if s]
    return "/" + "/".join(segments)


def _under(path: str, scope: str) -> bool:
    scope = "/" + scope.strip("/") if scope.strip("/") else ""
    return not scope or path == scope or path.startswith(scope + "/")


# --- what middleware does ----------------------------------------------------------------------


_STATUS_BODY = r"\.\s*status\s*\(\s*{status}\s*\)\s*\.\s*(?:json|send)\s*\("


def _body_of(body: str, status: int) -> Any:
    """The constant body a function answers ``status`` with, else ``_NOT``."""
    m = re.search(_STATUS_BODY.format(status=status), body)
    if m is None:
        return _NOT
    close = close_of(body, m.end() - 1)
    return js_value(body[m.end() : close])


def _answers(body: str, status: int) -> bool:
    return bool(
        re.search(rf"\.\s*status\s*\(\s*{status}\s*\)|sendStatus\s*\(\s*{status}\s*\)", body)
    )


def _inner_function(fn: _Fn) -> _Fn | None:
    m = re.search(r"\breturn\s+", fn.body)
    return function_at(fn.body, m.end()) if m else None


@dataclass
class _Effects:
    auth: bool = False
    anonymous_body: Any = _NOT
    roles: list[str] = field(default_factory=list)
    policies: list[str] = field(default_factory=list)
    denied_body: Any = _NOT
    validators: list[_Val] = field(default_factory=list)
    schema_name: str | None = None
    invalid_status: int | None = None
    middleware: list[str] = field(default_factory=list)


# --- request schemas ---------------------------------------------------------------------------


def _options(text: str) -> dict[str, Any]:
    value = js_value(text) if text.strip() else {}
    return value if isinstance(value, dict) else {}


def _list_literal(reader: _Reader, mod: _Module, text: str, start: int) -> list[Any] | None:
    value = js_value(text)
    if isinstance(value, list):
        return value
    if re.fullmatch(_IDENT, text.strip()):
        resolved = reader.path(mod, [text.strip()], start, start + len(text), 0)
        if resolved.kind == "array" and resolved.mod is not None:
            value = js_value(resolved.text)
            return value if isinstance(value, list) else None
    return None


def _schema(reader: _Reader, validators: list[_Val]) -> dict[str, Any] | None:
    """A JSON schema for the request body the express-validator chains check."""
    properties: dict[str, Any] = {}
    required: list[str] = []
    unexpressed: list[str] = []
    for chain in validators:
        assert chain.mod is not None
        text = chain.mod.src.text
        calls = _chain(text, chain.start)
        if not calls:
            continue
        kind = (chain.mod.imports.get(calls[0][0]) or ("", calls[0][0]))[1]
        if kind not in {"body", "check"}:
            continue
        name = literal(text[calls[0][1] : calls[0][2]].split(",")[0])
        if name is None or "." in name or "*" in name:
            unexpressed.append(" ".join(chain.text.split()))
            continue
        prop = properties.setdefault(name, {})
        optional = nullable = False
        for method, a, b in calls[1:]:
            args = text[a:b]
            opts = _options(args)
            if method == "optional":
                optional, nullable = (
                    True,
                    bool(opts.get("nullable") or opts.get("values") == "null"),
                )
            elif method == "isEmail":
                prop.update(type="string", format="email")
            elif method == "isString":
                prop["type"] = "string"
            elif method in {"isInt", "isFloat", "isNumeric", "isDecimal"}:
                prop["type"] = "integer" if method == "isInt" else "number"
                for key, schema_key in (("min", "minimum"), ("max", "maximum")):
                    if isinstance(opts.get(key), int | float):
                        prop[schema_key] = opts[key]
            elif method == "isBoolean":
                prop["type"] = "boolean"
            elif method in {"isISO8601", "isDate"}:
                prop.update(type="string", format="date-time" if method == "isISO8601" else "date")
            elif method == "isUUID":
                prop.update(type="string", format="uuid")
            elif method == "isURL":
                prop.update(type="string", format="uri")
            elif method == "isArray":
                prop["type"] = "array"
            elif method == "isObject":
                prop["type"] = "object"
            elif method == "isIn":
                values = _list_literal(reader, chain.mod, args, a)
                if values is not None:
                    prop["enum"] = values
                else:
                    prop.setdefault("x-rules", []).append(f"isIn({args.strip()})")
            elif method == "isLength":
                for key, schema_key in (("min", "minLength"), ("max", "maxLength")):
                    if isinstance(opts.get(key), int):
                        prop[schema_key] = opts[key]
            elif method == "notEmpty":
                prop["minLength"] = max(1, int(prop.get("minLength") or 0))
            elif method == "matches" and (m := re.fullmatch(r"\s*/(.+)/[a-z]*\s*", args)):
                prop["pattern"] = m.group(1)
            elif method == "exists":
                continue
            elif method in SANITIZERS:
                prop.setdefault("x-sanitizers", []).append(method)
            elif method in {"withMessage", "bail"}:
                continue
            else:
                prop.setdefault("x-rules", []).append(f"{method}({' '.join(args.split())})")
        if nullable and "type" in prop:
            prop["type"] = [prop["type"], "null"]
        if not optional and name not in required:
            required.append(name)
    if not properties and not unexpressed:
        return None
    schema: dict[str, Any] = {"type": "object", "properties": properties}
    if required:
        schema["required"] = required
    if unexpressed:
        schema["x-rules"] = unexpressed
    return schema


# --- responses ---------------------------------------------------------------------------------


def _responses(fn: _Fn, method: str) -> list[dict[str, Any]]:
    res = re.escape(fn.params[1]) if len(fn.params) > 1 and fn.params[1] else "res"
    body = fn.body
    out: list[dict[str, Any]] = []
    for m in re.finditer(
        rf"(?<![\w$.]){res}\s*\.\s*status\s*\(\s*(\d{{3}})\s*\)\s*\.\s*"
        r"(json|send|render|end|redirect)\s*\(",
        body,
    ):
        status, how = int(m.group(1)), m.group(2)
        args = body[m.end() : close_of(body, m.end() - 1)]
        out.append(_entry(status, how, args, body))
    for m in re.finditer(rf"(?<![\w$.]){res}\s*\.\s*sendStatus\s*\(\s*(\d{{3}})", body):
        status = int(m.group(1))
        out.append({"status": status, "shape": "empty"} if status == 204 else {"status": status})
    for m in re.finditer(rf"(?<![\w$.]){res}\s*\.\s*(json|send|render|redirect)\s*\(", body):
        args = body[m.end() : close_of(body, m.end() - 1)]
        status = 302 if m.group(1) == "redirect" else 200
        entry = _entry(status, m.group(1), args, body)
        if (
            entry.get("shape") is None
            and m.group(1) == "json"
            and method == "GET"
            and re.fullmatch(_IDENT, args.strip())
            and ".first(" not in body
        ):
            entry["shape"] = "list"
        out.append(entry)
    unique: dict[str, dict[str, Any]] = {}
    for entry in out:
        unique.setdefault(json.dumps(entry, sort_keys=True), entry)
    return list(unique.values())


def _entry(status: int, how: str, args: str, body: str) -> dict[str, Any]:
    entry: dict[str, Any] = {"status": status}
    parts = _spans(args, 0, len(args))
    if how == "render":
        entry["shape"] = "html"
        view = literal(args[parts[0][0] : parts[0][1]]) if parts else None
        if view:
            entry["view"] = view
        if len(parts) > 1:
            locals_ = js_value(args[parts[1][0] : parts[1][1]])
            if isinstance(locals_, dict) and isinstance(locals_.get("title"), str):
                entry["title"] = locals_["title"]
    elif how == "redirect":
        entry["shape"] = "redirect"
    elif how == "end" or (status == 204):
        entry["shape"] = "empty"
    elif parts and (value := js_value(args[parts[0][0] : parts[0][1]])) is not _NOT:
        entry["literal"] = value
    if status == 404:
        entry["when"] = "not_found"
    return entry


# --- the whole application ---------------------------------------------------------------------


class _Extraction:
    def __init__(self, root: Path, detected: dict[str, Any]) -> None:
        self.root = root
        self.detected = detected
        self.model = AppModel(stack=f"express@{detected.get('version') or 'unknown'}")
        self.modules: dict[str, _Module] = {}
        self.reader = _Reader(self.modules)
        self.regs: dict[tuple[str, str], list[_Reg]] = {}
        self.used_exports: set[tuple[str, str]] = set()
        self.policy_ids: dict[str, str] = {}
        self.schemas: dict[str, str] = {}
        self.auth_scheme: str | None = None
        self.views_dir = "views"
        self.engine: str | None = None
        self.unmapped: list[str] = []

    # -- reading ---------------------------------------------------------------------------

    def load(self) -> None:
        for path in files(self.root, SUFFIXES):
            rel = path.relative_to(self.root).as_posix()
            parts = rel.split("/")
            if any(p in SKIPPED for p in parts[:-1]) or re.search(
                r"\.(test|spec|d|min)\.\w+$", rel
            ):
                continue
            src = load(self.root, path)
            if src is not None:
                self.modules[rel] = _Module(src)
        for mod in self.modules.values():
            _parse_module(mod.src, self.modules)

    def registrations(self) -> None:
        for mod in self.modules.values():
            text = mod.src.text
            for name in mod.routers:
                key = (mod.src.path, name)
                regs = self.regs.setdefault(key, [])
                pattern = rf"(?<![\w$.]){re.escape(name)}\s*\.\s*(get|post|put|patch|delete|all|use|route)\s*\("  # noqa: E501
                for m in re.finditer(pattern, text):
                    close = close_of(text, m.end() - 1)
                    spans = _spans(text, m.end(), close)
                    verb = m.group(1)
                    if verb == "get" and len(spans) == 1:
                        continue  # app.get('setting')
                    if verb == "route":
                        raw = literal(text[spans[0][0] : spans[0][1]]) if spans else None
                        for call, a, b in self._route_chain(text, close):
                            if call not in VERBS and call != "all":
                                continue
                            args = [self.reader.span(mod, s, e) for s, e in _spans(text, a, b)]
                            regs.append(_Reg("route", call.upper(), raw, args, mod, m.start(), b))
                        continue
                    first = literal(text[spans[0][0] : spans[0][1]]) if spans else None
                    if verb == "use":
                        rest = spans[1:] if first is not None else spans
                        args = [self.reader.span(mod, s, e) for s, e in rest]
                        regs.append(_Reg("use", "", first, args, mod, m.start(), close))
                        continue
                    args = [self.reader.span(mod, s, e) for s, e in spans[1:]]
                    regs.append(_Reg("route", verb.upper(), first, args, mod, m.start(), close))
                    if first is None:
                        self.model.gap(
                            mod.src.ref(m.start()),
                            f"{name}.{verb}: a route whose path is not a literal",
                        )
                regs.sort(key=lambda r: r.start)
            for m in re.finditer(
                r"(?<![\w$.])(\w+)\s*\.\s*set\s*\(\s*['\"](views|view engine)['\"]"
                r"\s*,",
                text,
            ):
                close = close_of(text, text.find("(", m.start()))
                value = text[m.end() : close]
                if m.group(2) == "view engine":
                    self.engine = literal(value)
                else:
                    names = re.findall(r"['\"]([\w./\-]+)['\"]", value)
                    if names:
                        self.views_dir = names[-1].strip("./") or "views"

    def _route_chain(self, text: str, close: int) -> list[tuple[str, int, int]]:
        calls: list[tuple[str, int, int]] = []
        m = re.compile(rf"\s*\.\s*({_IDENT})\s*\(").match(text, close + 1)
        while m is not None:
            end = close_of(text, m.end() - 1)
            calls.append((m.group(1), m.end(), end))
            m = re.compile(rf"\s*\.\s*({_IDENT})\s*\(").match(text, end + 1)
        return calls

    # -- walking the route tree ------------------------------------------------------------

    def walk(
        self, key: tuple[str, str], prefix: str, inherited: list[_Val], seen: set[tuple[str, str]]
    ) -> None:
        if key in seen:
            return
        seen = {*seen, key}
        self.reached.add(key)
        scoped: list[tuple[str, _Val]] = []
        for reg in self.regs.get(key, []):
            items = [v for a in reg.args for v in self.reader.flatten(a)]
            rel = reg.path or ""
            applied = [v for scope, v in scoped if _under(_path(rel)[0], scope)]
            if reg.kind == "use":
                router_at = next((n for n, v in enumerate(items) if v.kind == "router"), None)
                if router_at is None:
                    for v in items:
                        if not self._error_handler(v):
                            scoped.append((rel, v))
                    continue
                for n, v in enumerate(items):
                    if v.kind == "router" and v.router is not None:
                        mount, problems = _path(rel)
                        for problem in problems:
                            self.model.gap(reg.mod.src.ref(reg.start), problem)
                        self.walk(
                            v.router, _join(prefix, mount), [*inherited, *applied, *items[:n]], seen
                        )
                continue
            if reg.path is None:
                continue
            if reg.method == "ALL":
                self.model.gap(
                    reg.mod.src.ref(reg.start),
                    f"{reg.path}: a route for every method (all) is not mapped",
                )
                continue
            self.endpoint(
                reg, prefix, [*inherited, *applied, *items[:-1]], items[-1] if items else None
            )

    def _error_handler(self, value: _Val) -> bool:
        return value.kind == "function" and value.fn is not None and len(value.fn.params) == 4

    # -- one endpoint -----------------------------------------------------------------------

    def effects(self, chain: list[_Val], ref: str) -> _Effects:
        out = _Effects()
        for value in chain:
            if value.kind == "validator":
                out.validators.append(value)
                continue
            if value.kind == "external":
                if "passport" in value.name and "authenticate" in value.name:
                    out.auth = True
                continue
            if value.kind == "call" and value.callee is not None:
                callee = value.callee
                if callee.kind == "external":
                    if "authenticate" in callee.name:
                        out.auth = True
                        out.middleware.append(" ".join(value.name.split()))
                    continue
                inner = _inner_function(callee.fn) if callee.fn else None
                if inner is not None and _answers(inner.body, 403):
                    assert value.mod is not None
                    args = [js_value(value.mod.src.text[s:e]) for s, e in value.args]
                    roles = [a for a in args if isinstance(a, str)]
                    out.roles += roles
                    out.policies.append(self.policy(value, callee, inner, roles))
                    if out.denied_body is _NOT:
                        out.denied_body = _body_of(inner.body, 403)
                    continue
                if inner is not None and _answers(inner.body, 401):
                    out.auth = True
                    out.anonymous_body = _body_of(inner.body, 401)
                    continue
                out.middleware.append(" ".join(value.name.split()))
                continue
            if value.kind == "function" and value.fn is not None:
                body = value.fn.body
                if "validationResult(" in body:
                    status = re.search(r"\.\s*status\s*\(\s*(\d{3})", body)
                    out.invalid_status = int(status.group(1)) if status else 400
                    continue
                if _answers(body, 401):
                    out.auth = True
                    if out.anonymous_body is _NOT:
                        out.anonymous_body = _body_of(body, 401)
                    continue
                if _answers(body, 403):
                    out.middleware.append(value.fn.name or value.name)
                    continue
                out.middleware.append(value.fn.name or " ".join(value.name.split()))
                continue
            if value.kind in {"unknown", "object"}:
                self.model.gap(ref, f"middleware {value.name or '?'} could not be followed")
        return out

    def policy(self, call: _Val, factory: _Val, inner: _Fn, roles: list[str]) -> str:
        label = " ".join(call.name.split())
        if label in self.policy_ids:
            return self.policy_ids[label]
        condition = re.search(r"\bif\s*\((.*?)\)\s*\{?[^}]*?status\s*\(\s*403", inner.body, re.S)
        rule = " ".join((condition.group(1) if condition else inner.body).split())
        assert factory.mod is not None
        assert factory.fn is not None
        policy_id = self.model.new_id("POL", label)
        self.policy_ids[label] = policy_id
        for role in roles:
            if not any(r["name"] == role for r in self.model.roles):
                self.model.roles.append({"id": self.model.new_id("ROLE", role), "name": role})
        self.model.policies.append(
            {
                "id": policy_id,
                "subject": None,
                "action": factory.fn.name or label,
                "rule": rule,
                "rule_lang": "javascript",
                "roles": roles,
                "provenance": provenance(
                    [factory.mod.src.ref(factory.fn.start, factory.fn.end - 1)],
                    f"{EXTRACTOR}_middleware",
                    0.85,
                ),
            }
        )
        return policy_id

    def endpoint(self, reg: _Reg, prefix: str, chain: list[_Val], handler: _Val | None) -> None:
        rel, problems = _path(reg.path or "")
        full = _join(prefix, rel)
        ref = reg.mod.src.ref(reg.start, reg.end)
        for problem in problems:
            self.model.gap(ref, f"{reg.method} {full}: {problem}")
        if handler is not None and handler.kind == "call":
            # A wrapper (asyncHandler(fn), catchAsync(fn)): the function it wraps.
            assert handler.mod is not None
            wrapped = [self.reader.span(handler.mod, s, e) for s, e in handler.args]
            handler = next((w for w in wrapped if w.kind == "function"), handler)
        fn = handler.fn if handler is not None and handler.kind == "function" else None
        if fn is None:
            self.model.gap(
                ref,
                f"{reg.method} {full}: the handler "
                f"{handler.name if handler else '?'} is not in the source",
            )
        named = (
            handler is not None
            and handler.kind == "function"
            and not (
                handler.mod is reg.mod
                and function_at(reg.mod.src.text, handler.start) is not None
                and handler.start >= reg.start
                and handler.start <= reg.end
            )
        )
        label = self._handler_label(reg, handler) if named and handler is not None else "closure"
        effects = self.effects(chain, ref)
        refs = [ref]
        if fn is not None and handler is not None and handler.mod is not None and named:
            refs.append(handler.mod.src.ref(fn.start, fn.end - 1))
        endpoint: dict[str, Any] = {
            "id": self.model.new_id(
                "EP", label.replace(".", "-") if label != "closure" else f"{reg.method}-{full}"
            ),
            "method": reg.method,
            "path": full,
            "name": None,
            "handler": label,
            "auth": {
                "scheme": self.auth_scheme if effects.auth else None,
                "required": effects.auth,
            },
            "authorization": list(dict.fromkeys(effects.policies)),
            "roles": list(dict.fromkeys(effects.roles)),
            "middleware": effects.middleware,
            "responses": [],
            "side_effects": [],
            "provenance": provenance(refs, f"{EXTRACTOR}_route", 0.9 if fn else 0.6),
        }
        schema = _schema(self.reader, effects.validators) if effects.validators else None
        if schema is not None:
            name = self._schema_name(reg, label, full)
            endpoint["request"] = {
                "content_type": "application/json",
                "schema_ref": self.schema(name, schema, effects, ref),
            }
        responses = _responses(fn, reg.method) if fn is not None else []
        if effects.auth:
            entry: dict[str, Any] = {"status": 401, "when": "anonymous"}
            if effects.anonymous_body is not _NOT:
                entry["literal"] = effects.anonymous_body
            responses.append(entry)
        if effects.roles:
            entry = {"status": 403, "when": "denied"}
            if effects.denied_body is not _NOT:
                entry["literal"] = effects.denied_body
            responses.append(entry)
        if effects.validators and effects.invalid_status:
            responses.append({"status": effects.invalid_status, "when": "invalid"})
        elif effects.validators:
            self.model.gap(
                ref,
                f"{reg.method} {full}: validation chains without a step that "
                "reads their result (validationResult)",
            )
        endpoint["responses"] = responses
        self.model.endpoints.append(endpoint)

    def _handler_label(self, reg: _Reg, handler: _Val) -> str:
        """``projects.list`` for ``projects.list`` in the route, ``name`` for a bare name."""
        text = reg.mod.src.text[reg.start : reg.end]
        m = list(re.finditer(rf"({_IDENT}(?:\s*\.\s*{_IDENT})?)\s*\)?\s*$", text.rstrip(") \n;")))
        label = (
            " ".join(m[-1].group(1).split()).replace(" ", "")
            if m
            else (handler.fn.name if handler.fn and handler.fn.name else "handler")
        )
        if handler.mod is not None:
            export = label.split(".")[-1]
            self.used_exports.add((handler.mod.src.path, export))
        return label

    def _schema_name(self, reg: _Reg, label: str, full: str) -> str:
        """The rules' variable (``registerRules``) when the route names one, else the route's."""
        text = reg.mod.src.text[reg.start : reg.end]
        names: list[str] = re.findall(rf"(?<![\w$.'\"])({_IDENT})\s*,", text)
        for name in names:
            if (
                name in reg.mod.names
                and reg.mod.src.text[_skip_ws(reg.mod.src.text, reg.mod.names[name])] == "["
            ):
                return name
        return f"{label}.body" if label != "closure" else f"{reg.method} {full}"

    def schema(self, name: str, schema: dict[str, Any], effects: _Effects, ref: str) -> str:
        if name in self.schemas:
            return self.schemas[name]
        schema_id = self.model.new_id("SCH", name)
        self.schemas[name] = schema_id
        refs = [v.mod.src.ref(v.start, v.end) for v in effects.validators if v.mod is not None]
        self.model.schemas.append(
            {
                "id": schema_id,
                "name": name,
                "json_schema": schema,
                "provenance": provenance([*refs[:1], ref], f"{EXTRACTOR}_validator", 0.85),
            }
        )
        return schema_id

    # -- everything else --------------------------------------------------------------------

    def auth(self) -> None:
        packages = set(self.detected.get("packages") or [])
        everything = "\n".join(m.src.text for m in self.modules.values())
        bcrypt = (
            "bcryptjs" if "bcryptjs" in packages else "bcrypt" if "bcrypt" in packages else None
        )
        password: dict[str, Any] | None = None
        if bcrypt:
            cost = re.search(
                r"\b(?:hash|hashSync|genSalt|genSaltSync)\s*\([^,()]*,\s*(\d+)\s*[,)]", everything
            ) or re.search(r"\bgenSalt(?:Sync)?\s*\(\s*(\d+)", everything)
            password = {
                "algorithm": "bcrypt",
                "prefix": "$2a$" if bcrypt == "bcryptjs" else "$2b$",
                "cost": int(cost.group(1)) if cost else 10,
                "library": bcrypt,
            }
        if "jsonwebtoken" in packages:
            token: dict[str, Any] = {"algorithm": "HS256"}
            for mod in self.modules.values():
                m = re.search(r"\b\w+\s*\.\s*sign\s*\(", mod.src.text)
                if m is None or "jsonwebtoken" not in {t for t, _ in mod.imports.values()}:
                    continue
                close = close_of(mod.src.text, m.end() - 1)
                spans = _spans(mod.src.text, m.end(), close)
                if spans:
                    claims = re.findall(rf"({_IDENT})\s*:", mod.src.text[spans[0][0] : spans[0][1]])
                    token["claims"] = claims
                if len(spans) > 1:
                    secret = self.reader.span(mod, *spans[1])
                    env = re.search(r"process\.env\.(\w+)", secret.text or secret.name)
                    if env:
                        token["secret_env"] = env.group(1)
                if len(spans) > 2:
                    options = mod.src.text[spans[2][0] : spans[2][1]]
                    for key in ("expiresIn", "algorithm"):
                        km = re.search(rf"\b{key}\s*:\s*([^,}}]+)", options)
                        if km is None:
                            continue
                        raw = km.group(1).strip()
                        value = js_value(raw)
                        if value is _NOT:
                            parts = raw.split(".")
                            resolved = self.reader.path(mod, parts, 0, 0, 0)
                            value = js_value(resolved.text) if resolved.mod else _NOT
                        if value is not _NOT:
                            token["expires_in" if key == "expiresIn" else "algorithm"] = value
                token["provenance_ref"] = mod.src.ref(m.start(), close)
                break
            ref = token.pop("provenance_ref", None)
            self.auth_scheme = "AUTH-jwt"
            scheme: dict[str, Any] = {
                "id": "AUTH-jwt",
                "kind": "bearer_jwt",
                "token": token,
                "provenance": provenance(
                    ["package.json", *([ref] if ref else [])], f"{EXTRACTOR}_auth", 0.8
                ),
            }
            if password:
                scheme["password_hash"] = password
            self.model.auth_schemes.append(scheme)
        if "express-session" in packages:
            self.auth_scheme = self.auth_scheme or "AUTH-session"
            scheme = {
                "id": "AUTH-session",
                "kind": "session",
                "provenance": provenance(["package.json"], f"{EXTRACTOR}_auth", 0.7),
            }
            if password:
                scheme["password_hash"] = password
            self.model.auth_schemes.append(scheme)
        if "passport" in packages:
            self.model.gap("package.json", "passport strategies are not read", 0.6)

    def entities(self) -> None:
        packages = set(self.detected.get("packages") or [])
        for orm in ORMS:
            if orm in packages:
                self.model.gap(
                    "package.json",
                    f"models defined with {orm} are not read; "
                    "entities come from Knex migrations only",
                    0.7,
                )
        directory, lock_table = "migrations", "knex_migrations"
        knexfile = next(
            (
                self.root / n
                for n in ("knexfile.js", "knexfile.ts", "knexfile.cjs")
                if (self.root / n).is_file()
            ),
            None,
        )
        if knexfile is not None:
            text = knexfile.read_text(encoding="utf-8", errors="replace")
            m = re.search(r"directory\s*:\s*['\"]([\w./\-]+)['\"]", text)
            directory = m.group(1).strip("./") if m else directory
            t = re.search(r"tableName\s*:\s*['\"](\w+)['\"]", text)
            lock_table = t.group(1) if t else lock_table
        folder = self.root / directory
        if not folder.is_dir():
            if "knex" in packages:
                self.model.gap("package.json", f"Knex is used but {directory}/ has no migrations")
            return
        tables: dict[str, dict[str, Any]] = {}
        for path in files(folder, SUFFIXES):
            src = load(self.root, path)
            if src is not None:
                _knex_migration(src, tables, self.model)
        password_hashed = bool(self.model.auth_schemes) or any(
            p in packages for p in ("bcrypt", "bcryptjs", "argon2")
        )
        ids = {table: self.model.new_id("ENT", _entity_name(table)) for table in tables}
        for entry in tables.values():
            for f in entry["fields"]:
                if password_hashed and f["name"] in _PASSWORD_COLUMNS:
                    f["semantic"] = "password_hash"
            relations: list[dict[str, Any]] = []
            for f in entry["fields"]:
                target = (f.get("references") or {}).get("table")
                if target in ids:
                    f["references"]["entity"] = ids[target]
                    relation = {
                        "name": f["name"].removesuffix("_id"),
                        "kind": "many_to_one",
                        "target": ids[target],
                        "fk": f["name"],
                    }
                    if f["references"].get("on_delete"):
                        relation["on_delete"] = f["references"]["on_delete"]
                    relations.append(relation)
            entry["relations"] = relations
        for table, entry in tables.items():
            for relation in list(entry["relations"]):
                holder_target = next(t for t, i in ids.items() if i == relation["target"])
                tables[holder_target].setdefault("reverse", []).append(
                    {
                        "name": table,
                        "kind": "one_to_many",
                        "target": ids[table],
                        "fk": relation["fk"],
                    }
                )
        for table, entry in tables.items():
            self.model.entities.append(
                {
                    "id": ids[table],
                    "name": _entity_name(table),
                    "table": table,
                    "fields": entry["fields"],
                    "relations": [*entry["relations"], *entry.get("reverse", [])],
                    "constraints": entry["constraints"],
                    "indexes": entry["indexes"],
                    "provenance": provenance(entry["refs"], f"{EXTRACTOR}_knex_migration", 0.9),
                }
            )
        for table in (lock_table, f"{lock_table}_lock"):
            self.model.framework_tables.append(
                {
                    "id": self.model.new_id("TBL", table),
                    "name": table,
                    "table": table,
                    "fields": [],
                    "provenance": provenance(
                        ["(framework) Knex migrations"], f"{EXTRACTOR}_knex", 0.9
                    ),
                }
            )

    def jobs(self) -> None:
        packages = set(self.detected.get("packages") or [])
        for mod in self.modules.values():
            text = mod.src.text
            for local, (target, export) in mod.imports.items():
                if target not in {"node-cron", "cron", "node-schedule"}:
                    continue
                pattern = (
                    rf"(?<![\w$.]){re.escape(local)}\s*\.\s*(schedule|scheduleJob)\s*\("
                    if export is None
                    else rf"\bnew\s+{re.escape(local)}\s*\("
                )
                for m in re.finditer(pattern, text):
                    close = close_of(text, m.end() - 1)
                    spans = _spans(text, m.end(), close)
                    expression = literal(text[spans[0][0] : spans[0][1]]) if spans else None
                    fn = function_at(text, spans[1][0]) if len(spans) > 1 else None
                    name = fn.name if fn and fn.name else Path(mod.src.path).stem
                    self.model.jobs.append(
                        {
                            "id": self.model.new_id("JOB", name),
                            "name": name,
                            "trigger": "schedule",
                            "cron": expression,
                            "provenance": provenance(
                                [mod.src.ref(m.start(), close)], f"{EXTRACTOR}_cron", 0.9
                            ),
                        }
                    )
                    if expression is None:
                        self.model.gap(mod.src.ref(m.start()), "a schedule that is not a literal")
            for m in re.finditer(r"(?<![\w$.])setInterval\s*\(", text):
                self.model.gap(
                    mod.src.ref(m.start()),
                    "a timer (setInterval) runs work in the web process",
                    0.6,
                )
        for queue in QUEUES:
            if queue in packages:
                self.model.gap("package.json", f"{queue} queue workers are not read", 0.6)

    def config(self) -> None:
        seen: set[str] = set()
        env = self.root / ".env.example"
        if env.is_file():
            for n, line in enumerate(env.read_text(encoding="utf-8").splitlines(), 1):
                key, sep, value = line.partition("=")
                key = key.strip()
                if not sep or not key or key.startswith("#"):
                    continue
                secret = bool(SECRET.search(key))
                entry: dict[str, Any] = {
                    "key": key,
                    "secret": secret,
                    "source_ref": f".env.example:{n}",
                }
                if value.strip() and not secret:
                    entry["default"] = value.strip()
                self.model.config.append(entry)
                seen.add(key)
        for mod in self.modules.values():
            text = mod.src.text
            for m in re.finditer(r"process\.env\.(\w+)(\s*\|\|\s*(['\"][^'\"]*['\"]))?", text):
                key = m.group(1)
                if key in seen:
                    continue
                seen.add(key)
                secret = bool(SECRET.search(key))
                entry = {"key": key, "secret": secret, "source_ref": mod.src.ref(m.start())}
                if m.group(3) and not secret:
                    entry["default"] = literal(m.group(3))
                self.model.config.append(entry)

    def screens(self) -> None:
        pages = [
            e for e in self.model.endpoints if any(r.get("view") for r in e.get("responses") or [])
        ]
        if not pages:
            return
        if (self.engine or "ejs") != "ejs":
            self.model.gap("app", f"pages rendered with {self.engine} templates are not read")
            return
        layouts: dict[str, str | None] = {}

        def layout(view: str) -> str | None:
            if view in layouts:
                return layouts[view]
            template = views.ejs_template(self.root, self.views_dir, view)
            if template is None:
                layouts[view] = None
                return None
            read = views.read(template.read_text(encoding="utf-8", errors="replace"), dialect="ejs")
            rel = template.relative_to(self.root).as_posix()
            layouts[view] = self.model.new_id("LAYOUT", view)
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

        for endpoint in pages:
            response = next(r for r in endpoint["responses"] if r.get("view"))
            view = str(response["view"])
            refs = endpoint["provenance"]["source_refs"]
            template = views.ejs_template(self.root, self.views_dir, view)
            if template is None:
                self.model.gap(refs[0], f"the view {view} has no template in {self.views_dir}", 0.7)
                continue
            rel = template.relative_to(self.root).as_posix()
            read = views.read(template.read_text(encoding="utf-8", errors="replace"), dialect="ejs")
            self.model.screens.append(
                {
                    "id": self.model.new_id("UI", view),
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

    def run(self) -> dict[str, Any]:
        self.load()
        self.auth()
        self.registrations()
        self.reached: set[tuple[str, str]] = set()
        apps = [k for k in self.regs if self.modules[k[0]].routers.get(k[1])]
        if not apps:
            self.model.gap("package.json", "no Express application (express()) was found")
        for key in apps:
            self.walk(key, "", [], set())
        for key, regs in self.regs.items():
            if key not in self.reached and regs:
                mod = self.modules[key[0]]
                self.unmapped.append(
                    f"{mod.src.ref(mod.names.get(key[1], 0))} router {key[1]} (never mounted)"
                )
        self.unmapped += self._unrouted()
        self.entities()
        self.jobs()
        self.config()
        self.screens()
        return self.model.to_dict(unmapped=self.unmapped)

    def _unrouted(self) -> list[str]:
        """Exported functions of the modules handlers come from that no route reaches."""
        out: list[str] = []
        sources = {path for path, _ in self.used_exports}
        for path in sorted(sources):
            mod = self.modules[path]
            for name, index in mod.exports.items():
                if name == "default" or (path, name) in self.used_exports:
                    continue
                if function_at(mod.src.text, index) is not None:
                    out.append(f"{mod.src.ref(index)} {Path(path).stem}.{name} (no route)")
        return out


def _entity_name(table: str) -> str:
    return "".join(p.title() for p in singular(table).split("_"))


# --- Knex migrations ---------------------------------------------------------------------------

_KNEX_DEFAULT_LENGTH = 255


def _knex_column(kind: str, args: list[str]) -> list[dict[str, Any]]:
    name = literal(args[0]) if args else None
    if kind in {"increments", "bigIncrements"}:
        return [
            {
                "name": name or "id",
                "type": "integer",
                "pk": True,
                "generated": "auto_increment",
                "nullable": False,
            }
        ]
    if kind == "timestamps":
        flags = [a.strip() for a in args]
        not_null = len(flags) > 1 and flags[1] == "true"
        out = []
        for column in ("created_at", "updated_at"):
            f: dict[str, Any] = {"name": column, "type": "datetime", "nullable": not not_null}
            if not_null:
                f["default"] = "now"
            out.append(f)
        return out
    if name is None:
        return []
    f = {"name": name, "nullable": True}
    if kind in {"string", "varchar"}:
        f["type"] = "string"
        f["max_length"] = (
            int(args[1]) if len(args) > 1 and args[1].strip().isdigit() else (_KNEX_DEFAULT_LENGTH)
        )
    elif kind in {"text", "mediumtext", "longtext"}:
        f["type"] = "text"
    elif kind in {"integer", "bigInteger", "bigint", "tinyint", "smallint", "mediumint"}:
        f["type"] = "integer"
    elif kind == "decimal":
        f["type"] = "decimal"
        precision = args[1].strip() if len(args) > 1 else "8"
        scale = args[2].strip() if len(args) > 2 else "2"
        if precision.isdigit() and scale.isdigit():
            f["precision"], f["scale"] = int(precision), int(scale)
    elif kind in {"float", "double", "real"}:
        f["type"] = "float"
    elif kind in {"boolean", "bool"}:
        f["type"] = "boolean"
    elif kind in {"datetime", "timestamp"}:
        f["type"] = "datetime"
        if len(args) > 1 and re.search(r"useTz\s*:\s*true", args[1]):
            f["timezone"] = "offset"
    elif kind in {"date", "time"}:
        f["type"] = kind
    elif kind in {"json", "jsonb"}:
        f["type"] = "json"
    elif kind == "uuid":
        f["type"] = "uuid"
    elif kind == "binary":
        f["type"] = "binary"
    elif kind in {"enu", "enum"}:
        f["type"] = "string"
        values = js_value(args[1]) if len(args) > 1 else _NOT
        f["enum"] = values if isinstance(values, list) else []
    elif kind == "specificType":
        f["type"] = literal(args[1]) if len(args) > 1 else "unknown"
    else:
        f["type"] = kind  # kept as written; the mapping step decides
    return [f]


def _knex_migration(src: Source, tables: dict[str, dict[str, Any]], model: AppModel) -> None:
    text = src.text
    up = re.search(r"(?:exports\.up|export\s+(?:async\s+)?function\s+up|\bup)\s*[=(]", text)
    start = up.start() if up else 0
    down = re.search(r"(?:exports\.down|export\s+(?:async\s+)?function\s+down)\b", text)
    end = down.start() if down and down.start() > start else len(text)
    for m in re.finditer(
        r"\.\s*(createTable|createTableIfNotExists|alterTable|table|dropTable|"
        r"dropTableIfExists|renameTable)\s*\(",
        text[start:end],
    ):
        at = start + m.end() - 1
        close = close_of(text, at)
        spans = _spans(text, at + 1, close)
        table = literal(text[spans[0][0] : spans[0][1]]) if spans else None
        ref = src.ref(start + m.start(), close)
        if table is None:
            model.gap(ref, "a schema change on a table whose name is not a literal")
            continue
        if m.group(1).startswith("drop"):
            tables.pop(table, None)
            continue
        if m.group(1) == "renameTable":
            model.gap(ref, f"renameTable({table}) is not applied")
            continue
        fn = function_at(text, spans[1][0]) if len(spans) > 1 else None
        if fn is None or not fn.params:
            model.gap(ref, f"the columns of {table} are not in a callback")
            continue
        entry = tables.setdefault(
            table, {"fields": [], "indexes": [], "constraints": [], "refs": []}
        )
        entry["refs"].append(ref)
        var = re.escape(fn.params[0])
        body_at = fn.body_start
        statements = list(
            re.finditer(rf"(?<![\w$.]){var}\s*\.\s*({_IDENT})\s*\(", text[body_at : fn.end - 1])
        )
        for st in statements:
            calls = _chain(text, body_at + st.start() + len(st.group(0).split(".")[0]) + 1)
            if not calls:
                continue
            kind, a, b = calls[0]
            args = [text[s:e] for s, e in _spans(text, a, b)]
            if kind in {"unique", "index", "primary"} and args and args[0].lstrip().startswith("["):
                columns = js_value(args[0])
                columns = columns if isinstance(columns, list) else []
                if kind == "index":
                    entry["indexes"].append({"fields": columns})
                elif kind == "unique":
                    entry["constraints"].append({"kind": "unique", "fields": columns})
                else:
                    for f in entry["fields"]:
                        if f["name"] in columns:
                            f["pk"], f["nullable"] = True, False
                continue
            if kind in {"dropColumn", "dropColumns"}:
                gone = {literal(x) for x in args}
                entry["fields"] = [f for f in entry["fields"] if f["name"] not in gone]
                continue
            if kind == "foreign" and args:
                column = literal(args[0])
                target = next((f for f in entry["fields"] if f["name"] == column), None)
                if target is not None:
                    _modifiers(target, [(c, text[x:y]) for c, x, y in calls[1:]])
                continue
            if kind.startswith("drop") or kind in {"renameColumn", "setNullable", "dropNullable"}:
                model.gap(src.ref(body_at + st.start()), f"{kind} on {table} is not applied")
                continue
            if kind in {"unique", "index"} and args:
                column = literal(args[0])
                if kind == "unique":
                    entry["constraints"].append({"kind": "unique", "fields": [column]})
                else:
                    entry["indexes"].append({"fields": [column]})
                continue
            for f in _knex_column(kind, args):
                _modifiers(f, [(c, text[x:y]) for c, x, y in calls[1:]])
                entry["fields"] = [x for x in entry["fields"] if x["name"] != f["name"]]
                entry["fields"].append(f)


def _modifiers(f: dict[str, Any], modifiers: list[tuple[str, str]]) -> None:
    for name, args in modifiers:
        first = args.split(",")[0].strip()
        if name in {"notNullable", "notNull"}:
            f["nullable"] = False
        elif name == "nullable":
            f["nullable"] = True
        elif name == "unique":
            f["unique"] = True
        elif name == "index":
            f["indexed"] = True
        elif name == "primary":
            f["pk"], f["nullable"] = True, False
        elif name == "defaultTo":
            value = js_value(first)
            f["default"] = "now" if "fn.now" in first else (first if value is _NOT else value)
        elif name == "references":
            target = literal(first) or ""
            table, _, column = target.rpartition(".")
            f["references"] = {"table": table or None, "column": column or "id"}
        elif name == "inTable":
            f.setdefault("references", {"column": "id"})["table"] = literal(first)
        elif name == "onDelete":
            f.setdefault("references", {})["on_delete"] = (
                (literal(first) or "").lower().replace(" ", "_")
            )


def extract(root: Path) -> dict[str, Any]:
    """The AppModel of the Express application at ``root``."""
    return _Extraction(root, detect(root) or {}).run()
