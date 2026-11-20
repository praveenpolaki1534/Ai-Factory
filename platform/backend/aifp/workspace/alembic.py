"""An Alembic project's revision graph, read statically from its migration files.

Two tasks that each add a migration on the same parent merge without a textual conflict, but the
run branch then has two heads and ``alembic upgrade head`` fails ("Multiple head revisions are
present"); two that pick the same revision id clash the same way. Neither task sees it alone:
only the merge does (:meth:`aifp.workspace.service.WorkspaceService.merge_attempt`).

A project uses Alembic when an ``alembic.ini`` is at its root or in a directory just below it;
its ``script_location`` (default ``migrations``) holds ``versions/*.py``. Each file's top-level
``revision`` and ``down_revision`` (a string, None, or a tuple or list of strings for a merge
revision) are read with :mod:`ast`; nothing is imported or run. A file that does not parse, or
has no literal ``revision``, is left out.
"""

from __future__ import annotations

import ast
import configparser
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

INI = "alembic.ini"
DEFAULT_SCRIPTS = "migrations"


@dataclass(frozen=True, slots=True)
class Graph:
    """One Alembic environment: its heads and the revision ids defined in more than one file."""

    versions: str  # the versions directory, relative to the worktree
    heads: tuple[str, ...]
    duplicates: tuple[str, ...]
    files: dict[str, tuple[str, ...]]  # revision id -> its files, relative to the worktree

    @property
    def broken(self) -> bool:
        return len(self.heads) > 1 or bool(self.duplicates)


def _literal(node: ast.expr | None) -> object:
    if node is None:
        return None
    try:
        return ast.literal_eval(node)
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
        return None


def read_revision(source: str) -> tuple[str, tuple[str, ...]] | None:
    """A migration file's ``revision`` and the revisions it revises; None when it has none."""
    try:
        module = ast.parse(source)
    except (SyntaxError, ValueError):
        return None
    values: dict[str, object] = {}
    for statement in module.body:
        value: ast.expr | None
        if isinstance(statement, ast.Assign):
            targets = [t.id for t in statement.targets if isinstance(t, ast.Name)]
            value = statement.value
        elif isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name):
            targets, value = [statement.target.id], statement.value
        else:
            continue
        for name in targets:
            if name in {"revision", "down_revision"}:
                values[name] = _literal(value)
    revision = values.get("revision")
    if not isinstance(revision, str) or not revision:
        return None
    down = values.get("down_revision")
    if isinstance(down, str):
        parents: tuple[str, ...] = (down,)
    elif isinstance(down, (tuple, list)):
        parents = tuple(d for d in down if isinstance(d, str))
    else:
        parents = ()
    return revision, parents


def graph(versions: str, sources: Iterable[tuple[str, str]]) -> Graph:
    """The graph of the migration files ``(path, source)`` of one versions directory."""
    files: dict[str, tuple[str, ...]] = {}
    revised: set[str] = set()
    for path, source in sources:
        read = read_revision(source)
        if read is None:
            continue
        revision, parents = read
        files[revision] = (*files.get(revision, ()), path)
        revised.update(parents)
    return Graph(
        versions=versions,
        heads=tuple(sorted(r for r in files if r not in revised)),
        duplicates=tuple(sorted(r for r, found in files.items() if len(found) > 1)),
        files=files,
    )


def _scripts(ini: Path) -> str:
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read(ini, encoding="utf-8")
    except (configparser.Error, UnicodeDecodeError, OSError):
        return DEFAULT_SCRIPTS
    location = parser.get("alembic", "script_location", fallback=DEFAULT_SCRIPTS).strip()
    location = location.replace("%(here)s", ".").replace("\\", "/")
    # A package location (``myapp:migrations``) is not a directory of this tree: left out.
    return "" if ":" in location else location


def environments(root: Path) -> list[Graph]:
    """The Alembic environments of the worktree at ``root``; empty when it does not use Alembic."""
    below = sorted(d / INI for d in root.iterdir() if d.is_dir() and not d.name.startswith("."))
    inis = [root / INI, *below]
    found: list[Graph] = []
    for ini in inis:
        if not ini.is_file():
            continue
        scripts = _scripts(ini)
        if not scripts:
            continue
        versions = (ini.parent / scripts / "versions").resolve()
        try:
            relative = versions.relative_to(root.resolve()).as_posix()
        except ValueError:
            continue  # outside the worktree
        if not versions.is_dir():
            continue
        sources = []
        for path in sorted(versions.glob("*.py")):
            try:
                sources.append((f"{relative}/{path.name}", path.read_text(encoding="utf-8")))
            except (OSError, UnicodeDecodeError):
                continue
        found.append(graph(relative, sources))
    return found


def problems(before: list[Graph], after: list[Graph]) -> list[str]:
    """What a merge broke: environments with more heads, or more duplicate ids, than before."""
    earlier = {g.versions: g for g in before}
    found: list[str] = []
    for now in after:
        was = earlier.get(now.versions)
        heads_before = len(was.heads) if was is not None else 1
        duplicates_before = set(was.duplicates) if was is not None else set()
        if len(now.heads) > max(1, heads_before):
            found.append(
                f"{now.versions} has {len(now.heads)} Alembic heads ({', '.join(now.heads)}); "
                "each new migration must revise the latest one"
            )
        new_duplicates = sorted(set(now.duplicates) - duplicates_before)
        if new_duplicates:
            found.append(
                f"{now.versions} defines the revision id(s) {', '.join(new_duplicates)} in more "
                "than one file"
            )
    return found


def paths(after: list[Graph]) -> list[str]:
    """The migration files of the broken environments' heads and duplicate revisions."""
    return sorted(
        {
            path
            for g in after
            if g.broken
            for revision in (*g.heads, *g.duplicates)
            for path in g.files.get(revision, ())
        }
    )
