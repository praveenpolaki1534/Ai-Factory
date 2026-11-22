"""Symbol lookup for agents (14 §8 step 2): the index at its head commit, overlaid with the
attempt's own view of the code (14 §7.3).

A :class:`View` is built per call. The overlay is every file of the attempt's worktree that
differs from the index head: its own uncommitted edits and new files, plus files merged into the
run branch after the attempt started or still waiting to be indexed. Those paths are hidden in
the index and re-parsed from the worktree, so results always match the files the agent reads.
Without a usable index (none yet, or its commit is gone) the whole worktree is the overlay, and an
update is queued. Parallel tasks never see each other's uncommitted changes.

Ranking (14 §8 ``S_symbol``): 1.0 exact qualified name, 0.85 dotted suffix
(``OrderService.create``), 0.7 exact name, 0.65 the name in another case, 0.4 prefix, 0.3 part
of the name, 0.2 every query word in the name, signature or docstring. Ties prefer non-test
code, shorter qualified names, then path and line.

:func:`search_text` (G-19) finds lines by their words in the full-text index of file contents
(``code_file_chunks``, :mod:`aifp.indexing.fulltext`), with the same overlay: files the worktree
changed are searched in the worktree, the others in the index.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.core.db import tenant_transaction
from aifp.indexing import fulltext, index, jobs
from aifp.indexing.extract import MAX_PARSE_BYTES, FileFacts, analyse, parseable
from aifp.indexing.index import IndexRow
from aifp.indexing.symbols import Symbol
from aifp.workspace.paths import PathPolicyError, is_secret, resolve
from aifp.workspace.service import WorkspaceService, Worktree

MAX_OVERLAY_FILES = 400
CANDIDATES = 200
_WORDS = re.compile(r"[a-z0-9]+")


@dataclass(frozen=True, slots=True)
class Found:
    kind: str
    name: str
    qualified_name: str
    path: str
    start_line: int
    end_line: int
    signature: str | None
    docstring: str | None
    is_test: bool
    source: Literal["index", "worktree"]
    score: float = 0.0
    symbol_id: UUID | None = None  # index rows
    key: int | None = None  # worktree symbols: the position in the file's symbol list
    metadata: dict[str, Any] = field(default_factory=dict)

    def brief(self) -> dict[str, Any]:
        doc = (self.docstring or "").split("\n", 1)[0][:200] or None
        out: dict[str, Any] = {
            "kind": self.kind,
            "name": self.name,
            "qualified_name": self.qualified_name,
            "path": self.path,
            "start_line": self.start_line,
            "end_line": self.end_line,
            "signature": self.signature,
        }
        if doc:
            out["doc"] = doc
        if self.source == "worktree":
            out["changed"] = True  # differs from the indexed run branch
        return out


@dataclass(frozen=True, slots=True)
class View:
    index: IndexRow | None
    overlay: dict[str, FileFacts]
    hidden: tuple[str, ...]  # index paths the worktree supersedes (changed or deleted)
    partial: bool  # more changed files than the overlay reads
    present: tuple[str, ...] = ()  # files the worktree added or changed (every file without index)

    def describe(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "indexed_commit": self.index.head if self.index is not None else None,
            "changed_files": len(self.hidden) if self.index is not None else None,
        }
        if self.partial:
            out["partial"] = f"only the first {MAX_OVERLAY_FILES} changed code files were read"
        return out


async def view(
    sessions: async_sessionmaker[AsyncSession],
    workspace: WorkspaceService,
    worktree: Worktree,
    org_id: UUID,
    project_id: UUID,
    ref: str,
) -> View:
    head = await workspace.rev_parse(workspace.repo_dir(org_id, project_id), ref)
    async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org_id):
        row = await index.find(session, project_id, ref)
        if head is not None and (
            row is None or row.ref_name != ref or row.head != head or not row.text
        ):
            await jobs.request_update(
                session, organization_id=org_id, project_id=project_id, ref=ref
            )
    if row is not None and await workspace.rev_parse(worktree.path, row.head) is None:
        row = None
    changed, deleted = await workspace.worktree_changes(
        worktree.path, row.head if row is not None else None
    )
    candidates = [p for p in changed if parseable(p) and not is_secret(p)]
    overlay = await asyncio.to_thread(_read_overlay, worktree.path, candidates[:MAX_OVERLAY_FILES])
    return View(
        row,
        overlay,
        tuple(sorted({*changed, *deleted})),
        len(candidates) > MAX_OVERLAY_FILES,
        tuple(changed),
    )


def _read_overlay(root: Path, paths: Sequence[str]) -> dict[str, FileFacts]:
    found: dict[str, FileFacts] = {}
    for path in paths:
        try:
            target = resolve(root, path)
            if not target.is_file() or target.stat().st_size > MAX_PARSE_BYTES:
                continue
            data = target.read_bytes()
        except (PathPolicyError, OSError):
            continue
        facts = analyse(path, data)
        if facts.symbols:
            found[path] = facts
    return found


def _words(value: str) -> set[str]:
    return set(_WORDS.findall(value.lower()))


def score(query: str, name: str, qualified: str, extra: Iterable[str | None] = ()) -> float:
    if qualified == query:
        return 1.0
    if "." in query and qualified.endswith("." + query):
        return 0.85
    if name == query:
        return 0.7
    low, wanted = name.lower(), query.lower()
    if low == wanted:
        return 0.65
    if low.startswith(wanted):
        return 0.4
    if wanted in low:
        return 0.3
    words = _words(query)
    text_words = _words(" ".join([name, qualified, *(e or "" for e in extra)]))
    return 0.2 if words and words <= text_words else 0.0


def _order(found: Found) -> tuple[float, bool, int, str, int]:
    return (-found.score, found.is_test, len(found.qualified_name), found.path, found.start_line)


def _in_path(path: str, prefix: str) -> bool:
    return not prefix or path == prefix or path.startswith(prefix.rstrip("/") + "/")


def _from_symbol(facts: FileFacts, symbol: Symbol, value: float = 0.0) -> Found:
    return Found(
        kind=symbol.kind,
        name=symbol.name,
        qualified_name=symbol.qualified_name,
        path=facts.path,
        start_line=symbol.start_line,
        end_line=symbol.end_line,
        signature=symbol.signature,
        docstring=symbol.docstring,
        is_test=facts.is_test,
        source="worktree",
        score=value,
        key=symbol.key,
        metadata=symbol.metadata,
    )


def _like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


_COLUMNS = (
    "s.id, s.kind, s.name, s.qualified_name, s.signature, s.docstring, s.start_line, "
    "s.end_line, s.metadata, f.path, f.is_test"
)
_SCOPE = (
    "s.index_id = :i AND NOT (f.path = ANY(CAST(:hidden AS text[]))) "
    "AND (:path = '' OR f.path = :path OR f.path LIKE :under ESCAPE '\\') "
)


def _row(row: Any, value: float = 0.0) -> Found:
    return Found(
        kind=row.kind,
        name=row.name,
        qualified_name=row.qualified_name,
        path=row.path,
        start_line=row.start_line,
        end_line=row.end_line,
        signature=row.signature,
        docstring=row.docstring,
        is_test=row.is_test,
        source="index",
        score=value,
        symbol_id=row.id,
        metadata=dict(row.metadata or {}),
    )


def _scope(v: View, path: str) -> dict[str, Any]:
    assert v.index is not None
    prefix = path.rstrip("/")
    return {
        "i": v.index.id,
        "hidden": list(v.hidden),
        "path": prefix,
        "under": f"{_like(prefix)}/%",
    }


async def search(
    sessions: async_sessionmaker[AsyncSession],
    org_id: UUID,
    v: View,
    query: str,
    *,
    kinds: Sequence[str] = (),
    path: str = "",
    limit: int = 20,
) -> tuple[list[Found], int]:
    """The best ``limit`` matches and how many matched (index matches counted up to 200)."""
    found = [
        _from_symbol(facts, symbol, value)
        for facts in v.overlay.values()
        if _in_path(facts.path, path)
        for symbol in facts.symbols
        if (not kinds or symbol.kind in kinds)
        and (
            value := score(
                query,
                symbol.name,
                symbol.qualified_name,
                (symbol.signature, symbol.docstring),
            )
        )
        > 0
    ]
    if v.index is not None:
        params = {
            **_scope(v, path),
            "q": query,
            "ql": query.lower(),
            "dotted": "." in query,
            "suffix": f"%.{_like(query)}",
            "prefix": f"{_like(query)}%",
            "contains": f"%{_like(query)}%",
            "kinds": list(kinds),
            "cap": CANDIDATES,
        }
        async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org_id):
            rows = await session.execute(
                text(
                    f"""
                    SELECT {_COLUMNS},
                      CASE WHEN s.qualified_name = :q THEN 1.0
                           WHEN :dotted AND s.qualified_name LIKE :suffix ESCAPE '\\' THEN 0.85
                           WHEN s.name = :q THEN 0.7
                           WHEN lower(s.name) = :ql THEN 0.65
                           WHEN s.name ILIKE :prefix ESCAPE '\\' THEN 0.4
                           WHEN s.name ILIKE :contains ESCAPE '\\' THEN 0.3
                           ELSE 0.2 END AS score
                    FROM code_symbols s JOIN code_files f ON f.id = s.file_id
                    WHERE {_SCOPE}
                      AND (cardinality(CAST(:kinds AS text[])) = 0
                           OR s.kind = ANY(CAST(:kinds AS text[])))
                      AND (s.qualified_name = :q
                           OR (:dotted AND s.qualified_name LIKE :suffix ESCAPE '\\')
                           OR s.name ILIKE :contains ESCAPE '\\'
                           OR s.tsv @@ plainto_tsquery('simple', :q))
                    ORDER BY score DESC, f.is_test, length(s.qualified_name), f.path, s.start_line
                    LIMIT :cap
                    """  # noqa: S608 - fixed fragments; values are bound parameters
                ),
                params,
            )
            found += [_row(row, float(row.score)) for row in rows]
    found.sort(key=_order)
    return found[:limit], len(found)


async def get(
    sessions: async_sessionmaker[AsyncSession],
    org_id: UUID,
    v: View,
    qualified_name: str,
    path: str = "",
) -> tuple[list[Found], list[Found]]:
    """Symbols with exactly this qualified name and, when there is one, its members."""
    matches = [
        _from_symbol(facts, symbol, 1.0)
        for facts in v.overlay.values()
        if _in_path(facts.path, path)
        for symbol in facts.symbols
        if symbol.qualified_name == qualified_name
    ]
    if v.index is not None:
        async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org_id):
            rows = await session.execute(
                text(
                    f"SELECT {_COLUMNS} FROM code_symbols s JOIN code_files f "  # noqa: S608
                    f"ON f.id = s.file_id WHERE {_SCOPE} AND s.qualified_name = :q "
                    "ORDER BY f.path, s.start_line LIMIT 10"
                ),
                {**_scope(v, path), "q": qualified_name},
            )
            matches += [_row(row, 1.0) for row in rows]
    matches.sort(key=_order)
    if len(matches) != 1:
        return matches, []
    match = matches[0]
    if match.source == "worktree":
        facts = v.overlay[match.path]
        return matches, [_from_symbol(facts, s) for s in facts.symbols if s.parent == match.key]
    async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org_id):
        rows = await session.execute(
            text(
                f"SELECT {_COLUMNS} FROM code_symbols s JOIN code_files f "  # noqa: S608
                "ON f.id = s.file_id WHERE s.parent_symbol_id = :id ORDER BY s.start_line LIMIT 200"
            ),
            {"id": match.symbol_id},
        )
        members = [_row(row) for row in rows]
    return matches, members


# --- full-text search over file contents (G-19) -------------------------------------------------

TEXT_CANDIDATES = 120  # matching chunks read from the index per query
TEXT_OVERLAY_FILES = 400  # changed worktree files read per query
TEXT_PER_FILE = 3  # hits shown per file, so one long file does not fill the answer


@dataclass(frozen=True, slots=True)
class TextHit:
    path: str
    line: int
    text: str
    score: float
    is_test: bool
    source: Literal["index", "worktree"]

    def brief(self) -> dict[str, Any]:
        out: dict[str, Any] = {"path": self.path, "line": self.line, "text": self.text}
        if self.source == "worktree":
            out["changed"] = True  # differs from the indexed run branch
        return out


def _text_order(hit: TextHit) -> tuple[float, bool, str, int]:
    return (-hit.score, hit.is_test, hit.path, hit.line)


def rank_text(hits: Iterable[TextHit], limit: int) -> list[TextHit]:
    """The best ``limit`` hits: the query as written first, then the lines with most of its
    words, code before tests, at most :data:`TEXT_PER_FILE` per file."""
    kept: list[TextHit] = []
    per_file: dict[str, int] = {}
    for hit in sorted(hits, key=_text_order):
        if per_file.get(hit.path, 0) >= TEXT_PER_FILE:
            continue
        per_file[hit.path] = per_file.get(hit.path, 0) + 1
        kept.append(hit)
        if len(kept) >= limit:
            break
    return kept


def overlay_text(root: Path, paths: Sequence[str], query: str, wanted: list[str]) -> list[TextHit]:
    """Hits in the worktree's own versions of ``paths`` (changed since the index, or every file
    when there is no index), cut and matched as the index would (:mod:`.fulltext`)."""
    found: list[TextHit] = []
    for path in paths:
        try:
            target = resolve(root, path)
            if not target.is_file() or target.stat().st_size > MAX_PARSE_BYTES:
                continue
            data = target.read_bytes()
        except (PathPolicyError, OSError):
            continue
        facts = analyse(path, data, text_chunks=True)
        for chunk in facts.chunks:
            if not fulltext.matches(chunk.content, wanted):
                continue
            hit = fulltext.best_line(chunk.content, chunk.start_line, query, wanted)
            if hit is not None:
                found.append(
                    TextHit(path, hit.line, hit.text, hit.score, facts.is_test, "worktree")
                )
    return found


async def search_text(
    sessions: async_sessionmaker[AsyncSession],
    org_id: UUID,
    v: View,
    root: Path,
    query: str,
    *,
    path: str = "",
    limit: int = 20,
) -> tuple[list[TextHit], int]:
    """Lines of the project's files that hold the query's words (every word, each as a whole
    word or the start of one), best first, and how many places matched (index matches counted
    up to :data:`TEXT_CANDIDATES`). The index answers for the run branch; files the worktree
    changed are read from the worktree instead, so a hit is always a line the agent can read."""
    wanted = fulltext.terms(query)
    if not wanted:
        return [], 0
    changed = [p for p in v.present if _in_path(p, path) and not is_secret(p)]
    hits = await asyncio.to_thread(overlay_text, root, changed[:TEXT_OVERLAY_FILES], query, wanted)
    if v.index is not None:
        async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org_id):
            rows = await session.execute(
                text(
                    """
                    SELECT c.start_line, c.content, f.path, f.is_test
                    FROM code_file_chunks c JOIN code_files f ON f.id = c.file_id,
                         to_tsquery('simple', :q) AS q
                    WHERE c.index_id = :i AND NOT (f.path = ANY(CAST(:hidden AS text[])))
                      AND (:path = '' OR f.path = :path OR f.path LIKE :under ESCAPE '\\')
                      AND c.tsv @@ q
                    ORDER BY ts_rank(c.tsv, q) DESC, f.is_test, f.path, c.start_line
                    LIMIT :cap
                    """
                ),
                {**_scope(v, path), "q": fulltext.tsquery(wanted), "cap": TEXT_CANDIDATES},
            )
            for row in rows:
                hit = fulltext.best_line(row.content, row.start_line, query, wanted)
                if hit is not None:
                    hits.append(
                        TextHit(row.path, hit.line, hit.text, hit.score, row.is_test, "index")
                    )
    return rank_text(hits, limit), len(hits)
