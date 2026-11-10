"""``code.related`` (14 §8 steps 5-6): a file's or symbol's neighbourhood in the import graph.

For the target file it returns what it imports (project files, unresolved project paths and
external packages), what imports it, and which tests cover it (test files that import it, and
the naming convention). For a test file it also lists what it tests. For a symbol, importers
that name it (``from x import OrderService``, ``import { OrderService } from './x'``) are marked
``uses_symbol`` and listed first. ``depth = 2`` adds the next ring of files, ordered by how many
links lead there.

Edges are resolved over the files this attempt can see: the index minus the paths its worktree
changed or deleted, plus its changed and new files (:class:`~aifp.indexing.lookup.View`).
Indexed files' imports come from their stored edges, changed files' from the worktree, so an
import the agent just wrote counts at once.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.core.db import tenant_transaction
from aifp.indexing import index
from aifp.indexing.extract import is_test_path
from aifp.indexing.graph import Edge, Resolver, file_edges, import_from_metadata, name_tests
from aifp.indexing.lookup import Found, View
from aifp.indexing.symbols import Import, module_name

MAX_UNRESOLVED = 5000


async def visible_paths(session: AsyncSession, v: View) -> set[str]:
    paths = set(v.present)
    if v.index is not None:
        rows = await session.execute(
            text(
                "SELECT path FROM code_files "
                "WHERE index_id = :i AND NOT (path = ANY(CAST(:hidden AS text[])))"
            ),
            {"i": v.index.id, "hidden": list(v.hidden)},
        )
        paths.update(row[0] for row in rows)
    return paths


def _from_worktree(v: View, path: str) -> bool:
    return v.index is None or path in v.hidden


async def outgoing(
    session: AsyncSession, v: View, resolver: Resolver, sources: set[str]
) -> list[Edge]:
    edges: list[Edge] = []
    for source in sorted(sources):
        facts = v.overlay.get(source)
        if _from_worktree(v, source) and facts is not None and facts.language:
            edges += file_edges(resolver, source, facts.language, facts.imports)
    indexed = sorted(s for s in sources if not _from_worktree(v, s))
    if not indexed or v.index is None:
        return edges
    rows = await session.execute(
        text(
            "SELECT s.path, e.metadata FROM code_edges e JOIN code_files s ON s.id = e.src_file_id "
            "WHERE e.index_id = :i AND e.kind = 'imports' AND s.path = ANY(CAST(:paths AS text[]))"
        ),
        {"i": v.index.id, "paths": indexed},
    )
    imports: dict[tuple[str, str], list[Import]] = {}
    for source, metadata in rows:
        imp, language = import_from_metadata(dict(metadata))
        imports.setdefault((source, language), []).append(imp)
    for (source, language), found in sorted(imports.items()):
        edges += file_edges(resolver, source, language, sorted(set(found), key=lambda i: i.line))
    return edges


async def incoming(
    session: AsyncSession, v: View, resolver: Resolver, targets: set[str], new: bool
) -> list[Edge]:
    """Imports into ``targets``: from changed files (resolved now), from indexed files (resolved
    at index time), and, when a target is new in the worktree, unresolved indexed imports."""
    edges = [
        edge
        for path, facts in sorted(v.overlay.items())
        if facts.language and path in v.present
        for edge in file_edges(resolver, path, facts.language, facts.imports)
        if edge.dst in targets
    ]
    if v.index is None:
        return edges
    params = {"i": v.index.id, "hidden": list(v.hidden), "targets": sorted(targets)}
    rows = await session.execute(
        text(
            "SELECT s.path, d.path, e.dst_ref, e.metadata FROM code_edges e "
            "JOIN code_files s ON s.id = e.src_file_id JOIN code_files d ON d.id = e.dst_file_id "
            "WHERE e.index_id = :i AND e.kind = 'imports' "
            "AND d.path = ANY(CAST(:targets AS text[])) "
            "AND NOT (s.path = ANY(CAST(:hidden AS text[])))"
        ),
        params,
    )
    edges += [Edge("imports", src, dst, ref, dict(meta)) for src, dst, ref, meta in rows]
    if new:
        rows = await session.execute(
            text(
                "SELECT s.path, e.metadata FROM code_edges e "
                "JOIN code_files s ON s.id = e.src_file_id "
                "WHERE e.index_id = :i AND e.kind = 'imports' AND e.dst_file_id IS NULL "
                "AND NOT coalesce((e.metadata ->> 'external')::boolean, false) "
                "AND NOT (s.path = ANY(CAST(:hidden AS text[]))) LIMIT :cap"
            ),
            {**params, "cap": MAX_UNRESOLVED},
        )
        for source, metadata in rows:
            imp, language = import_from_metadata(dict(metadata))
            edges += [e for e in resolver.resolve(source, imp, language) if e.dst in targets]
    return edges


async def index_neighbours(
    session: AsyncSession, project_id: UUID, ref: str, paths: Sequence[str]
) -> Counter[str]:
    """Files linked to ``paths`` in the ref's index, both ways (imports and naming tests), with
    the number of links; for a run branch the rolling run index serves (no worktree overlay)."""
    row = await index.find(session, project_id, ref)
    if row is None or not paths:
        return Counter()
    rows = await session.execute(
        text(
            "SELECT s.path, d.path FROM code_edges e "
            "JOIN code_files s ON s.id = e.src_file_id JOIN code_files d ON d.id = e.dst_file_id "
            "WHERE e.index_id = :i AND (s.path = ANY(CAST(:p AS text[])) "
            "OR d.path = ANY(CAST(:p AS text[])))"
        ),
        {"i": row.id, "p": list(paths)},
    )
    wanted = set(paths)
    links: Counter[str] = Counter()
    for src, dst in rows:
        if src in wanted and dst not in wanted:
            links[dst] += 1
        if dst in wanted and src not in wanted:
            links[src] += 1
    return links


def _package(ref: str) -> str:
    kind, _, name = ref.partition(":")
    return name.split(".", 1)[0] if kind == "py" else name


def _symbol_name(found: Found) -> str:
    """The importable name of a symbol: the top-level definition it belongs to."""
    module = module_name(found.path)
    if found.qualified_name.startswith(module + "."):
        return found.qualified_name[len(module) + 1 :].split(".", 1)[0]
    return found.name


def _cut(items: list[dict[str, Any]], limit: int, key: str, cut: list[str]) -> list[dict[str, Any]]:
    if len(items) > limit:
        cut.append(f"{key}: {len(items)}")
    return items[:limit]


async def related(
    sessions: async_sessionmaker[AsyncSession],
    org_id: UUID,
    v: View,
    path: str,
    *,
    symbol: Found | None = None,
    depth: int = 1,
    limit: int = 30,
) -> dict[str, Any]:
    async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org_id):
        visible = await visible_paths(session, v)
        if path not in visible:
            return {"found": False, "path": path, "hint": "no such file in your workspace"}
        resolver = Resolver(visible)
        new = path in v.present and v.index is not None
        out_edges = await outgoing(session, v, resolver, {path})
        in_edges = await incoming(session, v, resolver, {path}, new)
        ring: set[str] = {e.dst for e in out_edges if e.dst is not None} | {e.src for e in in_edges}
        ring.discard(path)
        second: Counter[str] = Counter()
        if depth > 1 and ring:
            for edge in await outgoing(session, v, resolver, ring):
                if edge.dst is not None:
                    second[edge.dst] += 1
            for edge in await incoming(session, v, resolver, ring, False):
                second[edge.src] += 1
    cut: list[str] = []
    target: dict[str, Any] = {"path": path}
    wanted = None
    if symbol is not None:
        target.update(symbol=symbol.qualified_name, kind=symbol.kind)
        wanted = {_symbol_name(symbol), "*"} | (
            {"default"} if symbol.metadata.get("default") else set()
        )
    merged: dict[str, dict[str, Any]] = {}
    for edge in out_edges:
        if edge.dst is not None:
            entry = merged.setdefault(
                edge.dst, {"path": edge.dst, "names": [], "line": edge.metadata.get("line")}
            )
            entry["names"] = sorted({*entry["names"], *(edge.metadata.get("names") or [])})
    imports = sorted(merged.values(), key=lambda i: (i["line"] or 0, i["path"]))
    unresolved = [
        {"target": e.metadata.get("target"), "line": e.metadata.get("line")}
        for e in out_edges
        if e.dst is None and not e.metadata.get("external")
    ]
    importers: dict[str, dict[str, Any]] = {}
    for edge in sorted(in_edges, key=lambda e: (e.src, e.metadata.get("line") or 0)):
        entry = importers.setdefault(
            edge.src, {"path": edge.src, "names": [], "line": edge.metadata.get("line")}
        )
        entry["names"] = sorted({*entry["names"], *(edge.metadata.get("names") or [])})
        if is_test_path(edge.src):
            entry["test"] = True
        if wanted is not None and wanted & set(edge.metadata.get("names") or []):
            entry["uses_symbol"] = True
    imported_by = sorted(
        importers.values(),
        key=lambda i: (not i.get("uses_symbol"), bool(i.get("test")), i["path"]),
    )
    by_name = name_tests(visible)
    tests = {i["path"]: "import" for i in imported_by if i.get("test")}
    for edge in by_name:
        if edge.dst == path:
            tests.setdefault(edge.src, "name")
    result: dict[str, Any] = {
        "found": True,
        "target": target,
        "imports": _cut(imports, limit, "imports", cut),
        "unresolved": _cut(unresolved, limit, "unresolved", cut),
        "external": sorted({_package(e.ref) for e in out_edges if e.metadata.get("external")}),
        "imported_by": _cut(imported_by, limit, "imported_by", cut),
        "tests": _cut(
            [{"path": p, "via": via} for p, via in sorted(tests.items())], limit, "tests", cut
        ),
    }
    if is_test_path(path):
        tested = {i["path"]: "import" for i in imports if not is_test_path(i["path"])}
        for edge in by_name:
            if edge.src == path and edge.dst is not None:
                tested.setdefault(edge.dst, "name")
        result["tests_of"] = [{"path": p, "via": via} for p, via in sorted(tested.items())]
    if depth > 1:
        neighbours = [
            {"path": p, "links": n}
            for p, n in sorted(second.items(), key=lambda item: (-item[1], item[0]))
            if p != path and p not in ring
        ]
        result["neighbours"] = _cut(neighbours, limit, "neighbours", cut)
    if cut:
        result["truncated"] = cut
    return {**result, **v.describe()}
