"""Deterministic writers for ``project_summary`` and ``convention`` memory (14 §5; no model call).

Context layer L2 was mostly empty: nothing wrote the project summary or the conventions, so an
agent learned what the project is and how its code is laid out by reading the repository again
in every task, ``.ai-factory/RULES.md`` was never projected and ``DESCRIPTION.md`` fell back to
the project row. These two entries are computed from what the platform already stores:

- the project row (name, description, technology stack);
- the code index of a ref (:mod:`aifp.indexing`): files, top-level symbols, the packages files
  import and the files most imported by others;
- the modules of the architect's stored architecture (``project_modules``);
- the stack adapters' commands for the checked-out tree (:class:`StackFact`, filled in by
  :func:`aifp.orchestrator.remember.stack_facts`), when the caller has one.

``project_summary`` says what the app is, its stack, the top-level layout, the modules with one
line each, the entry points and how the tests run. ``convention`` states **observed facts only**
("components live in ``frontend/src/components``; shared components that exist: Button, Card"):
where each layer's folder is, how files and symbols are named, which UI packages and shared
components exist, how the API is called, where tests and migrations live. It never states a
rule nobody set; counts say how strong an observation is.

Both are capped (:data:`SUMMARY_MAX_TOKENS`, :data:`CONVENTION_MAX_TOKENS`: together they fit
the L2 ceiling with room for a role's notes), sorted, and free of dates and ids, so the same
code gives the same bytes and :func:`aifp.context.memory.put` writes a new version only when
something changed. :func:`refresh` is called before a checkpoint's ``.ai-factory/`` projection
and after ``main`` is indexed, which is what follows a source import (both in
:mod:`aifp.orchestrator.remember`); not after every merge, since L2 is in the cached prefix of
every call.

This package sits beside the index and the adapters in the layering and imports neither: the
index is read with SQL in the caller's transaction, and the adapters' facts are passed in.

Names from an imported repository are untrusted: paths and symbol names made of anything but
ordinary identifier characters are left out, and free text (the description, a module's
responsibility) the injection scanner flags is left out too.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.context import memory
from aifp.context.memory import MemoryKind
from aifp.core.logging import get_logger, redact_text
from aifp.llm.tokens import DEFAULT_HEURISTIC, Heuristic
from aifp.security.injection_scan import redact, scan_text

log = get_logger(__name__)

SUMMARY_MAX_TOKENS = 700
CONVENTION_MAX_TOKENS = 550
RUN_REF_PREFIX = "aif/run/"  # as aifp.indexing.index: a run takes over the last run's index
MAX_INDEX_ROWS = 6000  # files and symbols read from the index for one refresh
MAX_NAMES = 30  # names listed in one line before "(+N more)"
MAX_MODULES = 12
MIN_SAMPLE = 3  # a naming pattern is reported from at least this many names
DOMINANT_SHARE = 0.6
CODE_LANGUAGES = frozenset(
    {
        "python",
        "typescript",
        "javascript",
        "php",
        "csharp",
        "java",
        "kotlin",
        "go",
        "ruby",
        "rust",
        "vue",
        "svelte",
    }
)
SCRIPTS = frozenset({"typescript", "javascript"})
JSX_SUFFIXES = (".tsx", ".jsx")
LAYER_DIRS = (
    "api",
    "components",
    "controllers",
    "features",
    "hooks",
    "layouts",
    "middleware",
    "models",
    "pages",
    "repositories",
    "routers",
    "routes",
    "schemas",
    "services",
    "store",
    "stores",
    "utils",
    "views",
)
TEST_DIRS = frozenset({"test", "tests", "__tests__", "e2e"})
MIGRATION_DIRS = frozenset({"migrations", "alembic", "Migrations"})
ENTRY_FILES = frozenset(
    {
        "main.py",
        "app.py",
        "manage.py",
        "wsgi.py",
        "asgi.py",
        "main.ts",
        "main.tsx",
        "main.jsx",
        "main.js",
        "server.ts",
        "server.js",
        "Program.cs",
        "artisan",
    }
)
# Packages whose import says which UI kit the screens are built with, and how the API is called.
UI_PACKAGES = (
    "@mui/",
    "antd",
    "@chakra-ui/",
    "@radix-ui/",
    "@mantine/",
    "@headlessui/",
    "@heroicons/",
    "@fluentui/",
    "react-bootstrap",
    "bootstrap",
    "lucide-react",
    "class-variance-authority",
    "styled-components",
    "@emotion/",
    "primereact",
    "vuetify",
    "element-plus",
)
API_PACKAGES = (
    "axios",
    "@tanstack/react-query",
    "swr",
    "ky",
    "graphql-request",
    "@apollo/client",
    "httpx",
    "requests",
    "aiohttp",
)
API_FILE_WORDS = frozenset({"api", "client", "http", "apiclient", "request", "fetcher"})
_IDENT = re.compile(r"^[A-Za-z_$][\w$]{0,79}$")
_PATH = re.compile(r"^[\w@.+()\[\] -]+(?:/[\w@.+()\[\] -]+)*$")
_PACKAGE = re.compile(r"^@?[\w.-]+(?:/[\w.-]+)?$")
_STYLES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("snake_case", re.compile(r"^_?[a-z][a-z0-9]*(?:_[a-z0-9]+)+$")),
    ("kebab-case", re.compile(r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)+$")),
    ("UPPER_CASE", re.compile(r"^[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*$")),
    ("PascalCase", re.compile(r"^[A-Z][a-z0-9]+(?:[A-Z][a-z0-9]*)*$")),
    ("camelCase", re.compile(r"^[a-z][a-z0-9]*(?:[A-Z][a-z0-9]*)+$")),
)


@dataclass(frozen=True, slots=True)
class CodeFile:
    path: str
    language: str | None = None
    is_test: bool = False


@dataclass(frozen=True, slots=True)
class CodeSymbol:
    path: str
    kind: str
    name: str


@dataclass(frozen=True, slots=True)
class ModuleFact:
    """A module of the architect's stored architecture."""

    name: str
    description: str = ""
    paths: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class StackFact:
    """What a stack adapter says about the tree: how its tests run and how it migrates."""

    label: str  # "Backend" or "Frontend"
    key: str  # the adapter's key, e.g. "fastapi"
    root: str = "."
    test_command: str = ""
    migration_tool: str | None = None


@dataclass(frozen=True, slots=True)
class ProjectFacts:
    name: str
    description: str | None = None
    tech_stack: Mapping[str, Any] = field(default_factory=dict)
    files: tuple[CodeFile, ...] = ()
    symbols: tuple[CodeSymbol, ...] = ()
    packages: tuple[tuple[str, int], ...] = ()  # (package, files that import it)
    imported: tuple[tuple[str, int], ...] = ()  # (project file, files that import it)
    modules: tuple[ModuleFact, ...] = ()
    stacks: tuple[StackFact, ...] = ()


# --- small helpers ----------------------------------------------------------------------------


def _safe_text(raw: str | None, limit: int) -> str:
    """Free text as one line, credentials redacted; empty when the scanner flags it."""
    line = " ".join(str(raw or "").split())
    if not line or scan_text(line, strict=True).verdict != "clean":
        return ""
    line = redact_text(redact(line)[0])
    return line if len(line) <= limit else line[: limit - 1].rstrip() + "…"


def _code(path: str) -> str:
    return f"`{path}`"


def _listed(names: Sequence[str], limit: int = MAX_NAMES) -> str:
    shown = ", ".join(names[:limit])
    return shown + (f" (+{len(names) - limit} more)" if len(names) > limit else "")


def _files(n: int) -> str:
    return f"{n} file" + ("" if n == 1 else "s")


def _parent(path: str) -> str:
    return path.rpartition("/")[0]


def _cap(lines: list[str], max_tokens: int, heuristic: Heuristic) -> str:
    """The lines joined, with whole lines dropped from the end until the text fits."""
    kept = list(lines)
    while kept and heuristic.text_tokens(len("\n".join(kept))) > max_tokens:
        kept.pop()
    while kept and (not kept[-1].strip() or kept[-1].startswith("## ")):
        kept.pop()  # no heading left without its section
    return "\n".join(kept)


def _clean(facts: ProjectFacts) -> tuple[list[CodeFile], list[CodeSymbol]]:
    """Source files and symbols with ordinary names, sorted; the projection's own files and
    anything with an odd name are left out."""
    files = sorted(
        (
            f
            for f in facts.files
            if _PATH.match(f.path) and len(f.path) <= 200 and not f.path.startswith(".ai-factory/")
        ),
        key=lambda f: f.path,
    )
    paths = {f.path for f in files}
    symbols = sorted(
        (s for s in facts.symbols if s.path in paths and _IDENT.match(s.name)),
        key=lambda s: (s.path, s.name, s.kind),
    )
    return files, symbols


def package_name(ref: str) -> str:
    """The package an unresolved import edge names: ``npm:@mui/material`` → ``@mui/material``,
    ``py:httpx.client`` → ``httpx`` (a Python import names a module inside the package)."""
    kind, _, name = ref.partition(":")
    return name.split(".")[0] if kind == "py" else name


def naming_style(name: str) -> str | None:
    """``snake_case``, ``kebab-case``, ``UPPER_CASE``, ``PascalCase`` or ``camelCase``; None for
    a single lower-case word (it fits several) and for anything mixed."""
    return next((style for style, pattern in _STYLES if pattern.match(name)), None)


def dominant_style(names: Iterable[str]) -> tuple[str, int, int] | None:
    """``(style, how many follow it, how many were classified)`` when one style covers at least
    :data:`DOMINANT_SHARE` of at least :data:`MIN_SAMPLE` classifiable names."""
    styles = Counter(style for name in names if (style := naming_style(name)) is not None)
    total = sum(styles.values())
    if total < MIN_SAMPLE:
        return None
    style, count = min(styles.items(), key=lambda item: (-item[1], item[0]))
    return (style, count, total) if count / total >= DOMINANT_SHARE else None


def _stem(path: str) -> str:
    """A file's name without extensions and test affixes: ``OrderList.test.tsx`` → ``OrderList``."""
    stem = PurePosixPath(path).name.split(".")[0]
    return stem.removeprefix("test_").removesuffix("_test")


def _group(file: CodeFile) -> str | None:
    if file.language == "python":
        return "Python"
    if file.language in SCRIPTS:
        jsx = file.path.endswith(JSX_SUFFIXES)
        return "React component (.tsx/.jsx)" if jsx else "TypeScript/JavaScript"
    return file.language.capitalize() if file.language in CODE_LANGUAGES else None


# --- project_summary --------------------------------------------------------------------------


def _layout(files: Sequence[CodeFile]) -> list[str]:
    tops: dict[str, list[CodeFile]] = {}
    for file in files:
        top, _, rest = file.path.partition("/")
        tops.setdefault(top if rest else "", []).append(file)
    lines = []
    for top in sorted(t for t in tops if t)[:12]:
        inside = tops[top]
        languages = Counter(f.language for f in inside if f.language in CODE_LANGUAGES)
        main = ", ".join(
            lang for lang, _ in sorted(languages.items(), key=lambda i: (-i[1], i[0]))[:2]
        )
        children = sorted({f.path.split("/")[1] for f in inside if f.path.count("/") >= 2})
        line = f"- {_code(top + '/')}: {_files(len(inside))}" + (f", {main}" if main else "")
        if children:
            line += "; contains " + _listed(children, 8)
        lines.append(line)
    if tops.get(""):
        lines.append("- at the root: " + _listed([f.path for f in tops[""]], 10))
    return lines


def _symbols_under(symbols: Sequence[CodeSymbol], prefixes: Sequence[str], limit: int) -> list[str]:
    names = {
        s.name
        for s in symbols
        if s.kind in {"class", "component", "function", "hook", "route", "model"}
        and any(s.path == p or s.path.startswith(p.rstrip("/") + "/") for p in prefixes)
    }
    return sorted(names)[:limit]


def _plain(path: str) -> str:
    """A module path without glob characters: ``backend/app/orders/**`` → ``backend/app/orders``."""
    parts = []
    for part in path.replace("\\", "/").strip("/").split("/"):
        if any(c in part for c in "*?["):
            break
        parts.append(part)
    return "/".join(parts)


def _modules(
    facts: ProjectFacts, files: Sequence[CodeFile], symbols: Sequence[CodeSymbol]
) -> list[str]:
    lines = []
    if facts.modules:
        for module in sorted(facts.modules, key=lambda m: m.name)[:MAX_MODULES]:
            name = _safe_text(module.name, 80)
            if not name:
                continue
            paths = sorted({p for raw in module.paths if (p := _plain(raw)) and _PATH.match(p)})
            line = f"- **{name}**"
            if paths:
                line += " (" + ", ".join(_code(p) for p in paths[:4]) + ")"
            about = _safe_text(module.description, 140)
            defines = _symbols_under(symbols, paths, 4)
            detail = [about.rstrip(".")] if about else []
            if defines:
                detail.append("defines " + ", ".join(defines))
            if detail:
                line += ": " + "; ".join(detail)
            lines.append(line)
        return lines
    # No architecture stored (an imported project): the directories that hold the code.
    folders = Counter(
        _parent(f.path) for f in files if f.language in CODE_LANGUAGES and not f.is_test
    )
    busiest = sorted(folders.items(), key=lambda item: (-item[1], item[0]))[:MAX_MODULES]
    for folder, count in sorted(busiest):
        if not folder:
            continue
        defines = _symbols_under(symbols, [folder], 5)
        line = f"- {_code(folder + '/')}: {_files(count)}"
        lines.append(line + (", defines " + ", ".join(defines) if defines else ""))
    return lines


def _entry_points(files: Sequence[CodeFile]) -> list[str]:
    found = [
        f.path
        for f in files
        if not f.is_test
        and (
            PurePosixPath(f.path).name in ENTRY_FILES
            or PurePosixPath(f.path).name.endswith("Application.java")
        )
    ]
    return sorted(found, key=lambda p: (p.count("/"), p))[:8]


def _stack_lines(facts: ProjectFacts, files: Sequence[CodeFile]) -> list[str]:
    lines = [
        f"- **{str(key).replace('_', ' ').replace('-', ' ').strip().capitalize()}:** {value}"
        for key, value in sorted(facts.tech_stack.items())
        if isinstance(value, str | int | float)
        and not isinstance(value, bool)
        and _safe_text(str(value), 120) == " ".join(str(value).split())
        and str(value).strip()
        and _IDENT.match(str(key).replace("-", "_"))
    ]
    for stack in facts.stacks:
        where = "the repository root" if stack.root == "." else _code(stack.root + "/")
        lines.append(f"- **{stack.label} (detected):** {stack.key}, in {where}")
    languages = Counter(f.language for f in files if f.language in CODE_LANGUAGES)
    if languages:
        counted = sorted(languages.items(), key=lambda i: (-i[1], i[0]))[:5]
        lines.append(
            "- **Languages:** " + ", ".join(f"{lang} ({_files(n)})" for lang, n in counted)
        )
    return lines


def _test_lines(facts: ProjectFacts, files: Sequence[CodeFile]) -> list[str]:
    lines = [
        f"- {stack.label} ({stack.key}): `{stack.test_command}`"
        + ("" if stack.root == "." else f", run in {_code(stack.root + '/')}")
        for stack in facts.stacks
        if stack.test_command
    ]
    tests = [f for f in files if f.is_test]
    if tests:
        lines.append(f"- Test files in the code index: {len(tests)}")
    return lines


def project_summary(facts: ProjectFacts, *, heuristic: Heuristic = DEFAULT_HEURISTIC) -> str:
    """The ``project_summary`` text (Markdown in the ``/aif`` DESCRIPTION.md layout)."""
    files, symbols = _clean(facts)
    lines = ["## Overview", _safe_text(facts.description, 600) or "Not described yet."]
    for heading, section in (
        ("Tech Stack", _stack_lines(facts, files)),
        ("Tests", _test_lines(facts, files)),
        ("Entry Points", [f"- {_code(p)}" for p in _entry_points(files)]),
        ("Layout", _layout(files)),
        ("Modules", _modules(facts, files, symbols)),
    ):
        if section:
            lines += ["", f"## {heading}", *section]
    return _cap(lines, SUMMARY_MAX_TOKENS, heuristic)


# --- convention -------------------------------------------------------------------------------


def _layer_folders(files: Sequence[CodeFile]) -> list[str]:
    """``routers: `backend/app/routers` (5 files)`` for each known layer folder that exists."""
    counts: Counter[tuple[str, str]] = Counter()
    for file in files:
        if file.is_test or file.language not in CODE_LANGUAGES:
            continue
        parts = file.path.split("/")[:-1]
        for depth, part in enumerate(parts):
            if part in LAYER_DIRS:
                counts[(part, "/".join(parts[: depth + 1]))] += 1
    found = []
    for layer in LAYER_DIRS:
        places = sorted(
            ((path, n) for (name, path), n in counts.items() if name == layer),
            key=lambda item: (-item[1], item[0]),
        )
        if places:
            shown = ", ".join(f"{_code(path)} ({_files(n)})" for path, n in places[:2])
            found.append(f"{layer}: {shown}")
    return found


def _file_naming(files: Sequence[CodeFile]) -> list[str]:
    groups: dict[str, list[str]] = {}
    for file in files:
        group = _group(file)
        if group is not None and not file.is_test:
            groups.setdefault(group, []).append(_stem(file.path))
    out = []
    for group in sorted(groups):
        found = dominant_style(groups[group])
        if found is not None:
            out.append(f"{group} files are {found[0]} ({found[1]} of {found[2]})")
    return out


def _symbol_naming(files: Sequence[CodeFile], symbols: Sequence[CodeSymbol]) -> list[str]:
    language = {f.path: f.language for f in files}
    groups: dict[tuple[str, str], list[str]] = {}
    for symbol in symbols:
        lang = language.get(symbol.path)
        label = (
            "Python" if lang == "python" else "TypeScript/JavaScript" if lang in SCRIPTS else None
        )
        if label is None or symbol.kind not in {"function", "class", "component", "hook"}:
            continue
        kind = {"class": "classes", "function": "functions", "hook": "hooks"}.get(
            symbol.kind, "components"
        )
        groups.setdefault((label, kind), []).append(symbol.name)
    out = []
    for label, kind in sorted(groups):
        found = dominant_style(groups[(label, kind)])
        if found is not None:
            out.append(f"{label} {kind} are {found[0]} ({found[1]} of {found[2]})")
    return out


def _components(files: Sequence[CodeFile], symbols: Sequence[CodeSymbol]) -> list[str]:
    folders: Counter[str] = Counter()
    for file in files:
        parts = file.path.split("/")[:-1]
        if "components" in parts and not file.is_test:
            folders["/".join(parts[: parts.index("components") + 1])] += 1
    lines = []
    for folder, count in sorted(folders.items(), key=lambda item: (-item[1], item[0]))[:2]:
        names = sorted(
            {s.name for s in symbols if s.kind == "component" and s.path.startswith(folder + "/")}
        )
        line = f"- UI components live in {_code(folder)} ({_files(count)})"
        if names:
            line += f"; {len(names)} shared component" + ("" if len(names) == 1 else "s")
            line += " that exist: " + _listed(names)
        lines.append(line)
    return lines


def _package_lines(facts: ProjectFacts, files: Sequence[CodeFile]) -> list[str]:
    def matching(wanted: Sequence[str]) -> list[str]:
        grouped: Counter[str] = Counter()
        for package, importers in facts.packages:
            if not _PACKAGE.match(package):
                continue
            for want in wanted:
                if package == want or (want.endswith("/") and package.startswith(want)):
                    grouped[want + "*" if want.endswith("/") else want] += importers
        ranked = sorted(grouped.items(), key=lambda item: (-item[1], item[0]))[:6]
        return [f"{name} (imported in {_files(n)})" for name, n in ranked]

    lines = []
    ui = matching(UI_PACKAGES)
    if ui:
        lines.append("- UI packages in use: " + ", ".join(ui))
    tailwind = sorted(
        f.path for f in files if PurePosixPath(f.path).name.startswith("tailwind.config.")
    )
    if tailwind:
        lines.append(f"- Tailwind CSS is configured ({_code(tailwind[0])})")
    api = matching(API_PACKAGES)
    if api:
        lines.append("- HTTP and data-fetching packages in use: " + ", ".join(api))
    known = {f.path for f in files}
    clients = [
        (path, n)
        for path, n in facts.imported
        if path in known
        and n >= 2
        and (
            _stem(path).lower() in API_FILE_WORDS
            or bool(API_FILE_WORDS.intersection(p.lower() for p in path.split("/")[:-1]))
        )
    ]
    for path, n in sorted(clients, key=lambda item: (-item[1], item[0]))[:2]:
        lines.append(f"- API client: {_code(path)} is imported by {_files(n)}")
    return lines


def _test_pattern(path: str) -> str | None:
    name = PurePosixPath(path).name
    for pattern, label in (
        (r"^test_.*\.py$", "test_*.py"),
        (r".*_test\.py$", "*_test.py"),
        (r".*\.test\.[cm]?[jt]sx?$", "*.test.*"),
        (r".*\.spec\.[cm]?[jt]sx?$", "*.spec.*"),
        (r".*Tests?\.(cs|java|kt)$", "*Test(s).*"),
        (r".*Test\.php$", "*Test.php"),
    ):
        if re.match(pattern, name):
            return label
    return None


def _test_conventions(files: Sequence[CodeFile]) -> list[str]:
    tests = [f for f in files if f.is_test and f.language in CODE_LANGUAGES]
    if not tests:
        return []
    folders: Counter[str] = Counter()
    beside = 0
    for file in tests:
        parts = file.path.split("/")[:-1]
        at = next((i for i, part in enumerate(parts) if part in TEST_DIRS), None)
        if at is None:
            beside += 1
        else:
            folders["/".join(parts[: at + 1])] += 1
    patterns = Counter(p for f in tests if (p := _test_pattern(f.path)) is not None)
    lines = []
    for folder, count in sorted(folders.items(), key=lambda item: (-item[1], item[0]))[:3]:
        lines.append(f"- Tests live in {_code(folder)} ({_files(count)})")
    if beside:
        lines.append(f"- Test files next to the code they test: {beside}")
    if patterns:
        named = sorted(patterns.items(), key=lambda item: (-item[1], item[0]))[:3]
        lines.append(
            "- Test files are named " + ", ".join(f"`{p}` ({_files(n)})" for p, n in named)
        )
    return lines


def _migrations(facts: ProjectFacts, files: Sequence[CodeFile]) -> list[str]:
    folders: Counter[str] = Counter()
    for file in files:
        parts = file.path.split("/")[:-1]
        at = next((i for i, part in enumerate(parts) if part in MIGRATION_DIRS), None)
        if at is not None:
            folders["/".join(parts)] += 1
    tools = sorted({s.migration_tool for s in facts.stacks if s.migration_tool})
    if not folders and not tools:
        return []
    line = "- Database migrations"
    if tools:
        line += f" use {', '.join(tools)}"
    if folders:
        folder, count = min(folders.items(), key=lambda item: (-item[1], item[0]))
        line += f"; migration files are in {_code(folder)} ({_files(count)})"
    return [line]


def convention(facts: ProjectFacts, *, heuristic: Heuristic = DEFAULT_HEURISTIC) -> str:
    """The ``convention`` text: what the code does today, as facts. Empty without source files."""
    files, symbols = _clean(facts)
    if not any(f.language in CODE_LANGUAGES for f in files):
        return ""
    lines: list[str] = []
    layers = _layer_folders(files)
    if layers:
        lines.append("- Layer folders: " + "; ".join(layers[:12]))
    lines += _components(files, symbols)
    lines += _package_lines(facts, files)
    naming = [*_file_naming(files), *_symbol_naming(files, symbols)]
    if naming:
        lines.append("- Naming: " + "; ".join(naming))
    lines += _test_conventions(files)
    lines += _migrations(facts, files)
    if not lines:
        return ""
    head = (
        "Observed in the code as indexed (facts about what exists, not rules; follow them "
        "unless the task says otherwise, and reuse what is listed before adding a new one):"
    )
    return _cap([head, *lines], CONVENTION_MAX_TOKENS, heuristic)


# --- gathering and writing --------------------------------------------------------------------


async def gather(
    session: AsyncSession, project_id: UUID, ref: str, stacks: Sequence[StackFact] = ()
) -> ProjectFacts | None:
    """What the writers need, read in the caller's tenant transaction; None without the project.
    ``ref`` picks the code index (a run branch falls back to the latest run index, as
    :func:`aifp.indexing.index.find` does); without an index the facts carry the project row
    and the modules only."""
    project = (
        await session.execute(
            text("SELECT name, description, tech_stack FROM projects WHERE id = :p"),
            {"p": project_id},
        )
    ).one_or_none()
    if project is None:
        return None
    modules = [
        ModuleFact(name=str(row[0]), description=str(row[1] or ""), paths=tuple(row[2] or ()))
        for row in await session.execute(
            text(
                "SELECT m.name, m.description, m.paths FROM project_modules m "
                "WHERE m.architecture_id = (SELECT id FROM project_architectures "
                "  WHERE project_id = :p ORDER BY (status = 'approved') DESC, version DESC "
                "  LIMIT 1) ORDER BY m.module_key"
            ),
            {"p": project_id},
        )
    ]
    files: list[CodeFile] = []
    symbols: list[CodeSymbol] = []
    packages: list[tuple[str, int]] = []
    imported: list[tuple[str, int]] = []
    index_id = await session.scalar(
        text(
            "SELECT id FROM codebase_indexes WHERE project_id = :p "
            "AND (ref_name = :r OR (:rolling AND ref_name LIKE :prefix)) "
            "ORDER BY ref_name = :r DESC, updated_at DESC LIMIT 1"
        ),
        {
            "p": project_id,
            "r": ref,
            "rolling": ref.startswith(RUN_REF_PREFIX),
            "prefix": f"{RUN_REF_PREFIX}%",
        },
    )
    if index_id is not None:
        params = {"i": index_id, "n": MAX_INDEX_ROWS}
        files = [
            CodeFile(path=row[0], language=row[1], is_test=bool(row[2]))
            for row in await session.execute(
                text(
                    "SELECT path, language, is_test FROM code_files WHERE index_id = :i "
                    "AND NOT is_vendored AND NOT is_generated ORDER BY path LIMIT :n"
                ),
                params,
            )
        ]
        symbols = [
            CodeSymbol(path=row[0], kind=row[1], name=row[2])
            for row in await session.execute(
                text(
                    "SELECT f.path, s.kind, s.name FROM code_symbols s "
                    "JOIN code_files f ON f.id = s.file_id WHERE s.index_id = :i "
                    "AND s.parent_symbol_id IS NULL AND NOT f.is_vendored AND NOT f.is_generated "
                    "AND s.kind IN ('class','component','function','hook','route','model') "
                    "ORDER BY f.path, s.name LIMIT :n"
                ),
                params,
            )
        ]
        packages = [
            (package_name(str(row[0])), int(row[1]))
            for row in await session.execute(
                text(
                    "SELECT dst_ref, count(DISTINCT src_file_id) FROM code_edges "
                    "WHERE index_id = :i AND kind = 'imports' AND dst_file_id IS NULL "
                    "AND coalesce((metadata ->> 'external')::boolean, false) "
                    "AND dst_ref IS NOT NULL GROUP BY dst_ref ORDER BY 2 DESC, 1 LIMIT 200"
                ),
                params,
            )
        ]
        imported = [
            (str(row[0]), int(row[1]))
            for row in await session.execute(
                text(
                    "SELECT f.path, count(DISTINCT e.src_file_id) FROM code_edges e "
                    "JOIN code_files f ON f.id = e.dst_file_id WHERE e.index_id = :i "
                    "AND e.kind = 'imports' GROUP BY f.path ORDER BY 2 DESC, 1 LIMIT 200"
                ),
                params,
            )
        ]
    return ProjectFacts(
        name=str(project[0]),
        description=project[1],
        tech_stack=dict(project[2] or {}),
        files=tuple(files),
        symbols=tuple(symbols),
        packages=tuple(packages),
        imported=tuple(imported),
        modules=tuple(modules),
        stacks=tuple(stacks),
    )


def _written_here(entry: Any) -> bool:
    """Whether a memory entry is this writer's own (its source is the code index)."""
    refs = getattr(entry, "source_refs", None) or []
    return any(isinstance(r, dict) and r.get("type") == "code_index" for r in refs)


async def refresh(
    session: AsyncSession,
    *,
    organization_id: UUID,
    project_id: UUID,
    ref: str,
    stacks: Sequence[StackFact] = (),
) -> list[str]:
    """Bring ``project_summary`` and ``convention`` up to date with the index of ``ref``; returns
    the kinds that got a new version (none when nothing changed). An entry this writer did
    not write is left as it is. ``stacks`` is empty when the
    caller has no checked-out tree (after an import): the entries then name no commands until
    the next checkpoint writes them with its worktree's."""
    facts = await gather(session, project_id, ref, stacks)
    if facts is None:
        return []
    written = []
    for kind, content in (
        (MemoryKind.PROJECT_SUMMARY, project_summary(facts)),
        (MemoryKind.CONVENTION, convention(facts)),
    ):
        if not content.strip():
            continue
        before = await memory.current(session, project_id, kind)
        if before is not None and not _written_here(before):
            # A summary or conventions somebody else wrote (a person, an analysis, an import)
            # says more than the index can observe: it is never replaced by this writer.
            continue
        entry = await memory.put(
            session,
            organization_id=organization_id,
            project_id=project_id,
            kind=kind,
            content=content,
            owner_role="orchestrator",
            # No ref here: the same text from another ref's index is no new version.
            source_refs=[{"type": "code_index"}],
        )
        if before is None or entry.id != before.id:
            written.append(kind.value)
    if written:
        log.info("facts.refreshed", project_id=str(project_id), ref=ref, kinds=written)
    return written
