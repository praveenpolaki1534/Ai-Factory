"""What in a task's diff needs a person's approval before it lands (08 §A12; gap analysis G-14).

Two detectors over the files a task changed. Both are pure: they read text and return findings,
and the approvals they lead to are raised by :mod:`aifp.orchestrator.approvals`.

**Destructive database changes** (:func:`destructive_operations`). In a migration file, the
operations that destroy data an earlier version of the application wrote:

- a dropped table or column, a ``DELETE`` or ``TRUNCATE``, and a column whose type changes in
  a way that is not known to be a widening (``alter_type``);
- in Alembic operations (``op.drop_table``, ``op.drop_column``, ``op.alter_column(type_=)``,
  ``batch_alter_table``), in raw SQL (a ``.sql`` migration such as Prisma's or Flyway's, and SQL
  passed to ``execute``/``raw``/``statement``/``Sql``), in Knex (``dropTable``,
  ``dropColumn``, ``del``/``truncate``), in Laravel (``Schema::drop``, ``dropColumn``,
  ``DB::table()->delete()``) and in EF Core (``DropTable``, ``DropColumn``).

Not reported, because nothing that existed is lost:

- anything in the migration's way back (``downgrade``, ``down``, ``Down``): only the forward
  direction runs on the data;
- an operation on a table the same migration creates (a column dropped from it, rows moved
  through a temporary table);
- comments, and words in a docstring or a message: SQL counts only in a ``.sql`` file or in the
  argument of a call that executes it.

A migration that was changed is reported for the operations it did not have before.

**Major dependency upgrades** (:func:`dependency_changes`). In a manifest (``package.json``,
``requirements*.txt``, ``pyproject.toml``, ``composer.json``, ``*.csproj``), packages whose
major version changed (for ``0.x`` versions the minor, which is where they break), and packages
that an earlier validated version had, that were then removed, and that come back now
(``earlier``: the manifest at that version). A changed range within one major, a new package and
a removed one are not reported.

Both are regular expressions and small parsers over text the agent wrote, not an execution of
it: a migration that builds its SQL at run time is not seen, and an unknown type change is
reported rather than assumed safe.
"""

from __future__ import annotations

import json
import re
import tomllib
from dataclasses import dataclass
from fnmatch import fnmatch
from typing import Any

# --- destructive database changes ----------------------------------------------------------------

DROP_TABLE, DROP_COLUMN, ALTER_TYPE, DELETE, TRUNCATE = (
    "drop_table",
    "drop_column",
    "alter_type",
    "delete",
    "truncate",
)
MIGRATION_GLOBS = (
    "*/migrations/versions/*.py",  # Alembic
    "*/alembic/versions/*.py",
    "*/prisma/migrations/*/migration.sql",  # Prisma
    "*/db/migration/*.sql",  # Flyway
    "*/migrations/*.sql",
    "*/migrations/*.js",  # Knex
    "*/migrations/*.ts",
    "*/migrations/*.cjs",
    "*/migrations/*.mjs",
    "*/database/migrations/*.php",  # Laravel
    "*/Migrations/*.cs",  # EF Core
)


@dataclass(frozen=True, slots=True, order=True)
class Operation:
    table: str
    operation: str
    column: str | None = None

    def as_dict(self) -> dict[str, str]:
        found = {"table": self.table, "operation": self.operation}
        if self.column is not None:
            found["column"] = self.column
        return found


def is_migration(path: str) -> bool:
    """Whether ``path`` (repository-relative, ``/``) is a migration file of a stack the adapters
    know. EF Core's snapshot and designer files describe the model, not a change."""
    if path.endswith((".Designer.cs", "ModelSnapshot.cs")):
        return False
    name = path.rsplit("/", 1)[-1]
    if name.startswith("U") and name.endswith(".sql") and "/db/migration/" in f"/{path}":
        return False  # a Flyway undo script
    return any(fnmatch(f"/{path}", glob) for glob in MIGRATION_GLOBS)


_IDENT = r"[`\"'\[]?([A-Za-z_][\w$]*)[`\"'\]]?"
_TABLE = rf"(?:{_IDENT}\s*\.\s*)?{_IDENT}"  # an optional schema, then the table
_ALTER = re.compile(
    rf"\bALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?{_TABLE}(.*)", re.IGNORECASE | re.DOTALL
)
_NOT_A_COLUMN = (
    r"(?!(?:CONSTRAINT|INDEX|DEFAULT|NOT|PRIMARY|FOREIGN|KEY|CHECK|UNIQUE|IDENTITY|EXPRESSION"
    r"|PARTITION)\b)"
)
_DROP_COLUMN = re.compile(
    rf"\bDROP\s+(?:COLUMN\s+)?{_NOT_A_COLUMN}(?:IF\s+EXISTS\s+)?{_IDENT}", re.IGNORECASE
)
_RETYPE = re.compile(
    rf"\bALTER\s+(?:COLUMN\s+)?{_IDENT}\s+(?:SET\s+DATA\s+)?TYPE\b"
    rf"|\bMODIFY\s+(?:COLUMN\s+)?{_IDENT}\s+\w",
    re.IGNORECASE,
)
_STATEMENTS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (DROP_TABLE, re.compile(rf"\bDROP\s+TABLE\s+(?:IF\s+EXISTS\s+)?{_TABLE}", re.IGNORECASE)),
    (DELETE, re.compile(rf"\bDELETE\s+FROM\s+(?:ONLY\s+)?{_TABLE}", re.IGNORECASE)),
    (TRUNCATE, re.compile(rf"\bTRUNCATE\s+(?:TABLE\s+)?(?:ONLY\s+)?{_TABLE}", re.IGNORECASE)),
)
_SQL_CREATED = re.compile(
    rf"\bCREATE\s+(?:(?:GLOBAL\s+|LOCAL\s+)?(?:TEMP|TEMPORARY)\s+|UNLOGGED\s+)?TABLE\s+"
    rf"(?:IF\s+NOT\s+EXISTS\s+)?{_TABLE}",
    re.IGNORECASE,
)


# A value in single quotes: what it says is data, not a statement ('do not DROP TABLE x').
_SQL_LITERAL = re.compile(r"'(?:[^']|'')*'")


def _last(match: re.Match[str]) -> str:
    """The last name a pattern captured: the table of ``schema.table``, the column of a clause."""
    return next(g for g in reversed(match.groups()) if g)


def _sql_operations(sql: str) -> tuple[list[Operation], set[str]]:
    """Destructive statements in ``sql`` and the tables it creates."""
    sql = _SQL_LITERAL.sub("''", _strip(sql, line=("--",), block=True, triple=False))
    found: list[Operation] = []
    created: set[str] = set()
    for statement in sql.split(";"):
        created |= {_last(m) for m in _SQL_CREATED.finditer(statement)}
        altered = _ALTER.search(statement)
        if altered is not None:
            table, clauses = altered.group(2), altered.group(3)
            found += [
                Operation(table, DROP_COLUMN, _last(m)) for m in _DROP_COLUMN.finditer(clauses)
            ]
            found += [Operation(table, ALTER_TYPE, _last(m)) for m in _RETYPE.finditer(clauses)]
            continue
        for operation, pattern in _STATEMENTS:
            found += [Operation(_last(m), operation) for m in pattern.finditer(statement)]
    return found, created


def _strip(text: str, *, line: tuple[str, ...], block: bool, triple: bool = True) -> str:
    """``text`` without comments, leaving string literals alone (a ``--`` or ``#`` inside a
    quoted string is not a comment). ``triple``: the language has triple-quoted strings."""
    out: list[str] = []
    i, n = 0, len(text)
    quote: str | None = None
    while i < n:
        ch = text[i]
        if quote is not None:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if text.startswith(quote, i):
                out.append(quote[1:])
                i += len(quote)
                quote = None
                continue
            i += 1
            continue
        if triple and text.startswith(('"""', "'''"), i):
            quote = text[i : i + 3]
            out.append(quote)
            i += 3
            continue
        if ch in "\"'`":
            quote = ch
            out.append(ch)
            i += 1
            continue
        if block and text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = n if end < 0 else end + 2
            out.append(" ")
            continue
        if any(text.startswith(mark, i) for mark in line):
            end = text.find("\n", i)
            i = n if end < 0 else end
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _call_args(code: str, start: int) -> str:
    """The text between the parenthesis at ``start`` and its match (strings respected)."""
    depth, i, n = 0, start, len(code)
    quote: str | None = None
    while i < n:
        ch = code[i]
        if quote is not None:
            if ch == "\\":
                i += 2
                continue
            if code.startswith(quote, i):
                i += len(quote)
                quote = None
                continue
        elif code.startswith(('"""', "'''"), i):
            quote = code[i : i + 3]
            i += 3
            continue
        elif ch in "\"'`":
            quote = ch
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
            if depth == 0:
                return code[start + 1 : i]
        i += 1
    return code[start + 1 :]


def _forward(code: str, up: re.Pattern[str], down: re.Pattern[str]) -> str | None:
    """The part of a migration that runs forward: from where ``up`` starts to where ``down``
    starts (or to the end, when the way back comes first or is missing). ``None`` when the file
    has no forward part."""
    start = up.search(code)
    if start is None:
        return None
    back = down.search(code, start.end())
    return code[start.end() : back.start() if back else len(code)]


_STRING = r"""(?:[rRbBuUfF]{0,2})(?:\"\"\"(.*?)\"\"\"|'''(.*?)'''|"((?:[^"\\\n]|\\.)*)"|'((?:[^'\\\n]|\\.)*)'|`((?:[^`\\]|\\.)*)`)"""  # noqa: E501
_STRINGS = re.compile(_STRING, re.DOTALL)
_NAME = r"""["'`]([^"'`]+)["'`]"""


def _executed_sql(code: str, callers: re.Pattern[str]) -> str:
    """Every string literal inside the arguments of a call that executes SQL, as statements."""
    parts: list[str] = []
    for match in callers.finditer(code):
        args = _call_args(code, match.end() - 1)
        parts += [
            next((g for g in m.groups() if g is not None), "") for m in _STRINGS.finditer(args)
        ]
    return ";\n".join(part.replace("\\n", "\n") for part in parts)


def _first(pattern: str, text: str) -> str | None:
    match = re.search(pattern, text, re.DOTALL)
    return match.group(1) if match else None


# What a type change must match to be a widening that loses nothing (old -> new, lower case).
_INT_ORDER = ("smallinteger", "integer", "biginteger")


def _widens(old: str | None, new: str | None) -> bool:
    """Whether changing a column from ``old`` to ``new`` (SQLAlchemy type expressions) is known
    to keep every value: a longer string, a string to text, a larger integer. Unknown: no."""
    if not old or not new:
        return False

    def parse(expr: str) -> tuple[str, int | None]:
        match = re.match(r"\s*(?:\w+\.)*(\w+)\s*(?:\(\s*(?:length\s*=\s*)?(\d+)?)?", expr)
        if match is None:
            return "", None
        return match.group(1).lower(), int(match.group(2)) if match.group(2) else None

    (old_name, old_len), (new_name, new_len) = parse(old), parse(new)
    strings = {"string", "varchar", "unicode", "nvarchar"}
    texts = {"text", "unicodetext"}
    if old_name in strings and new_name in texts:
        return True
    if old_name in strings and new_name in strings:
        return new_len is None or (old_len is not None and new_len >= old_len)
    if old_name in _INT_ORDER and new_name in _INT_ORDER:
        return _INT_ORDER.index(new_name) >= _INT_ORDER.index(old_name)
    return old_name == new_name and old_len == new_len


def _alembic(code: str) -> tuple[list[Operation], set[str]]:
    body = _forward(
        code,
        re.compile(r"^def\s+upgrade\s*\(", re.MULTILINE),
        re.compile(r"^def\s+downgrade\s*\(", re.MULTILINE),
    )
    if body is None:
        return [], set()
    found: list[Operation] = []
    for match in re.finditer(rf"\bop\.drop_table\(\s*{_NAME}", body):
        found.append(Operation(match.group(1), DROP_TABLE))
    for match in re.finditer(rf"\bop\.drop_column\(\s*{_NAME}\s*,\s*{_NAME}", body):
        found.append(Operation(match.group(1), DROP_COLUMN, match.group(2)))
    for match in re.finditer(r"\bop\.alter_column\(", body):
        args = _call_args(body, match.end() - 1)
        names = re.match(rf"\s*{_NAME}\s*,\s*{_NAME}", args)
        new = _first(r"\btype_\s*=\s*([^,\n]+(?:\([^)]*\))?)", args)
        if names is None or new is None:
            continue
        old = _first(r"\bexisting_type\s*=\s*([^,\n]+(?:\([^)]*\))?)", args)
        if not _widens(old, new):
            found.append(Operation(names.group(1), ALTER_TYPE, names.group(2)))
    for match in re.finditer(rf"\bop\.batch_alter_table\(\s*{_NAME}[^)]*\)\s+as\s+(\w+)\s*:", body):
        table, alias = match.group(1), match.group(2)
        suite = body[match.end() :]
        block = suite[: _dedent_end(body, match.start(), suite)]
        for column in re.finditer(rf"\b{alias}\.drop_column\(\s*{_NAME}", block):
            found.append(Operation(table, DROP_COLUMN, column.group(1)))
        for altered in re.finditer(rf"\b{alias}\.alter_column\(", block):
            args = _call_args(block, altered.end() - 1)
            name = re.match(rf"\s*{_NAME}", args)
            new = _first(r"\btype_\s*=\s*([^,\n]+(?:\([^)]*\))?)", args)
            old = _first(r"\bexisting_type\s*=\s*([^,\n]+(?:\([^)]*\))?)", args)
            if name is not None and new is not None and not _widens(old, new):
                found.append(Operation(table, ALTER_TYPE, name.group(1)))
    created = set(re.findall(rf"\bop\.create_table\(\s*{_NAME}", body))
    sql, made = _sql_operations(_executed_sql(body, re.compile(r"\b\w+\.execute\(")))
    return found + sql, created | made


def _dedent_end(body: str, start: int, suite: str) -> int:
    """How much of ``suite`` (the text after a ``with ...:`` at ``start``) is inside the block:
    up to the first line indented no deeper than the ``with`` itself."""
    line_start = body.rfind("\n", 0, start) + 1
    indent = len(body[line_start:start]) - len(body[line_start:start].lstrip())
    offset = suite.find("\n") + 1
    for match in re.finditer(r"^([ \t]*)\S", suite[offset:], re.MULTILINE):
        if len(match.group(1)) <= indent:
            return offset + match.start()
    return len(suite)


def _scoped(body: str, opener: re.Pattern[str], inner: re.Pattern[str]) -> list[tuple[str, str]]:
    """``(table, name)`` for every name ``inner`` captures inside a call that ``opener`` starts
    (it ends at the call's parenthesis) and whose first argument is the table."""
    found: list[tuple[str, str]] = []
    for match in opener.finditer(body):
        args = _call_args(body, match.end() - 1)
        table = re.match(rf"\s*{_NAME}\s*,", args)
        if table is None:
            continue
        for hit in inner.finditer(args):
            found += [(table.group(1), name) for name in re.findall(_NAME, hit.group(1))]
    return found


def _knex(code: str) -> tuple[list[Operation], set[str]]:
    code = _strip(code, line=("//",), block=True)
    body = _forward(
        code,
        re.compile(r"\b(?:exports\.up\s*=|export\s+(?:async\s+)?function\s+up\b|\bup\s*[:(=])"),
        re.compile(
            r"\b(?:exports\.down\s*=|export\s+(?:async\s+)?function\s+down\b|\bdown\s*[:(=])"
        ),
    )
    if body is None:
        return [], set()
    found = [
        Operation(t, DROP_TABLE) for t in re.findall(rf"\.dropTable(?:IfExists)?\(\s*{_NAME}", body)
    ]
    opener = re.compile(r"\.(?:alterTable|table)\(")
    for table, column in _scoped(body, opener, re.compile(r"\.dropColumns?\(([^)]*)\)")):
        found.append(Operation(table, DROP_COLUMN, column))
    for table, verb in re.findall(rf"\bknex\(\s*{_NAME}\s*\)[^;]*?\.(del|delete|truncate)\(", body):
        found.append(Operation(table, TRUNCATE if verb == "truncate" else DELETE))
    created = set(re.findall(rf"\.createTable\(\s*{_NAME}", body))
    sql, made = _sql_operations(_executed_sql(body, re.compile(r"\.(?:raw|query)\(")))
    return found + sql, created | made


def _laravel(code: str) -> tuple[list[Operation], set[str]]:
    code = _strip(code, line=("//", "#"), block=True)
    body = _forward(
        code, re.compile(r"\bfunction\s+up\s*\("), re.compile(r"\bfunction\s+down\s*\(")
    )
    if body is None:
        return [], set()
    found = [
        Operation(t, DROP_TABLE)
        for t in re.findall(rf"\bSchema::drop(?:IfExists)?\(\s*{_NAME}", body)
    ]
    opener = re.compile(r"\bSchema::table\(")
    for table, column in _scoped(body, opener, re.compile(r"->dropColumn\(([^)]*)\)")):
        found.append(Operation(table, DROP_COLUMN, column))
    for table, verb in re.findall(
        rf"\bDB::table\(\s*{_NAME}\s*\)[^;]*?->(delete|truncate)\(", body
    ):
        found.append(Operation(table, TRUNCATE if verb == "truncate" else DELETE))
    created = set(re.findall(rf"\bSchema::create\(\s*{_NAME}", body))
    sql, made = _sql_operations(
        _executed_sql(body, re.compile(r"\bDB::(?:statement|unprepared|delete|update)\("))
    )
    return found + sql, created | made


def _efcore(code: str) -> tuple[list[Operation], set[str]]:
    code = _strip(code, line=("//",), block=True)
    body = _forward(
        code,
        re.compile(r"\boverride\s+void\s+Up\s*\("),
        re.compile(r"\boverride\s+void\s+Down\s*\("),
    )
    if body is None:
        return [], set()
    found: list[Operation] = []
    for match in re.finditer(r"\.DropTable\(", body):
        name = _first(r'name:\s*"([^"]+)"', _call_args(body, match.end() - 1))
        if name:
            found.append(Operation(name, DROP_TABLE))
    for match in re.finditer(r"\.DropColumn\(", body):
        args = _call_args(body, match.end() - 1)
        name, table = _first(r'name:\s*"([^"]+)"', args), _first(r'table:\s*"([^"]+)"', args)
        if name and table:
            found.append(Operation(table, DROP_COLUMN, name))
    created = {
        name
        for m in re.finditer(r"\.CreateTable\(", body)
        if (name := _first(r'name:\s*"([^"]+)"', _call_args(body, m.end() - 1)))
    }
    sql, made = _sql_operations(_executed_sql(body, re.compile(r"\.Sql\(")))
    return found + sql, created | made


def _operations(path: str, text: str) -> set[Operation]:
    if path.endswith(".sql"):
        found, created = _sql_operations(text)
    elif path.endswith(".py"):
        found, created = _alembic(_strip(text, line=("#",), block=False))
    elif path.endswith(".php"):
        found, created = _laravel(text)
    elif path.endswith(".cs"):
        found, created = _efcore(text)
    else:
        found, created = _knex(text)
    lowered = {name.lower() for name in created}
    return {op for op in found if op.table.lower() not in lowered}


def destructive_operations(path: str, text: str, before: str | None = None) -> list[Operation]:
    """The operations in the migration at ``path`` that destroy existing data, sorted; for a
    migration that existed (``before``), only the ones it did not have."""
    if not is_migration(path):
        return []
    earlier = _operations(path, before) if before else set()
    return sorted(_operations(path, text) - earlier)


# --- major dependency upgrades -------------------------------------------------------------------

NPM, PIP, COMPOSER, NUGET = "npm", "pip", "composer", "nuget"
_NPM_SECTIONS = ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies")
_VERSION = re.compile(r"(\d+)(?:\.(\d+|[xX*]))?(?:\.(\d+|[xX*]))?")
_PIP_LINE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:\[[^\]]*\])?\s*(.*)$")
_CSPROJ = re.compile(
    r"<PackageReference\b(?=[^>]*\bInclude\s*=\s*\"([^\"]+)\")"
    r"(?:(?=[^>]*\bVersion\s*=\s*\"([^\"]+)\")[^>]*>|[^>]*>\s*<Version>([^<]+)</Version>)",
    re.IGNORECASE | re.DOTALL,
)


@dataclass(frozen=True, slots=True, order=True)
class Change:
    ecosystem: str
    name: str
    old: str  # the version range before ("from" in the approval's payload)
    new: str

    def as_dict(self) -> dict[str, str]:
        return {"ecosystem": self.ecosystem, "name": self.name, "from": self.old, "to": self.new}


def ecosystem_of(path: str) -> str | None:
    """The package ecosystem of a manifest path, or ``None`` when it is not a manifest."""
    name = path.rsplit("/", 1)[-1]
    if name == "package.json":
        return NPM
    if name == "composer.json":
        return COMPOSER
    if name == "pyproject.toml" or re.fullmatch(r"requirements[\w.-]*\.txt", name):
        return PIP
    if name.endswith(".csproj"):
        return NUGET
    return None


def breaking_version(spec: str) -> tuple[int, int] | None:
    """What identifies a version range's compatibility line: ``(major, 0)``, or
    ``(0, minor)`` below 1.0 where a minor release may break. ``None`` when the range names no
    version (``*``, ``latest``, a URL, a workspace link)."""
    if re.search(r"://|^(?:git|file|link|workspace|npm|github)[:+]|^(?:\.{1,2}|~)?/", spec.strip()):
        return None
    match = _VERSION.search(spec)
    if match is None:
        return None
    major = int(match.group(1))
    minor = match.group(2)
    return (major, 0) if major else (0, int(minor) if minor and minor.isdigit() else 0)


def _json_deps(
    text: str, sections: tuple[str, ...], *, skip: re.Pattern[str] | None = None
) -> dict[str, str]:
    try:
        data = json.loads(text)
    except ValueError:
        return {}
    found: dict[str, str] = {}
    for section in sections:
        deps = data.get(section) if isinstance(data, dict) else None
        if not isinstance(deps, dict):
            continue
        for name, spec in deps.items():
            if isinstance(spec, str) and not (skip and skip.match(str(name))):
                found.setdefault(str(name), spec)
    return found


def _pip_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _requirement(line: str) -> tuple[str, str] | None:
    line = line.split(" #", 1)[0].split(";", 1)[0].strip()
    if not line or line.startswith(("#", "-", "git+", "http:", "https:", ".", "/")) or "@" in line:
        return None
    match = _PIP_LINE.match(line)
    if match is None:
        return None
    return _pip_name(match.group(1)), match.group(2).strip()


def _toml_deps(text: str) -> dict[str, str]:
    try:
        data = tomllib.loads(text)
    except (tomllib.TOMLDecodeError, ValueError):
        return {}
    found: dict[str, str] = {}
    project = data.get("project") if isinstance(data.get("project"), dict) else {}
    listed: list[Any] = list(project.get("dependencies") or [])
    optional = project.get("optional-dependencies")
    if isinstance(optional, dict):
        listed += [d for group in optional.values() if isinstance(group, list) for d in group]
    groups = data.get("dependency-groups")
    if isinstance(groups, dict):
        listed += [d for group in groups.values() if isinstance(group, list) for d in group]
    for item in listed:
        parsed = _requirement(item) if isinstance(item, str) else None
        if parsed is not None:
            found.setdefault(*parsed)
    poetry = (
        ((data.get("tool") or {}).get("poetry") or {}) if isinstance(data.get("tool"), dict) else {}
    )
    tables = [poetry.get("dependencies"), poetry.get("dev-dependencies")]
    tables += [
        g.get("dependencies") for g in (poetry.get("group") or {}).values() if isinstance(g, dict)
    ]
    for table in tables:
        if not isinstance(table, dict):
            continue
        for name, spec in table.items():
            if name == "python":
                continue
            version = spec.get("version") if isinstance(spec, dict) else spec
            if isinstance(version, str):
                found.setdefault(_pip_name(str(name)), version)
    return found


def dependencies(path: str, text: str) -> dict[str, str]:
    """``{package: version range}`` of a manifest; empty for text that does not parse."""
    ecosystem = ecosystem_of(path)
    if ecosystem == NPM:
        return _json_deps(text, _NPM_SECTIONS)
    if ecosystem == COMPOSER:
        platform = re.compile(r"^(?:php|hhvm|composer-(?:plugin|runtime)-api|(?:ext|lib)-.+)$")
        return _json_deps(text, ("require", "require-dev"), skip=platform)
    if ecosystem == NUGET:
        return {
            m.group(1): (m.group(2) or m.group(3) or "").strip() for m in _CSPROJ.finditer(text)
        }
    if ecosystem == PIP and path.endswith(".toml"):
        return _toml_deps(text)
    if ecosystem == PIP:
        return dict(filter(None, (_requirement(line) for line in text.splitlines())))
    return {}


def dependency_changes(
    path: str, text: str, before: str | None, earlier: str | None = None
) -> list[Change]:
    """Packages of the manifest at ``path`` whose major version changed since ``before``, and
    packages absent from ``before`` that ``earlier`` (the manifest at the last validated
    version) had: removed in between and back now. Sorted; empty for a new manifest."""
    ecosystem = ecosystem_of(path)
    if ecosystem is None:
        return []
    now = dependencies(path, text)
    base = dependencies(path, before) if before else {}
    old = dependencies(path, earlier) if earlier else {}
    found: set[Change] = set()
    for name, spec in now.items():
        if name in base:
            was, becomes = breaking_version(base[name]), breaking_version(spec)
            if was is not None and becomes is not None and was != becomes:
                found.add(Change(ecosystem, name, base[name], spec))
        elif before is not None and name in old:
            found.add(Change(ecosystem, name, f"{old[name]} (removed, added again)", spec))
    return sorted(found)
