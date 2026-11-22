"""Index updates (14 §7.2, §7.3): the files and symbols of one ref, kept current incrementally.

:func:`update` brings the index of ``ref`` to the ref's head commit:

1. **Base.** The ref's own ``codebase_indexes`` row; for a run branch without one, the project's
   previous run index, which this run takes over (one active run per project, so it is unused).
   When the base commit is gone from the repository (a recreated workspace), it rebuilds fully;
   so does an index built before file contents were indexed (no ``text_chunks`` in its stats),
   once, so every file's text is searchable and not only the files changed since.
2. **Changes.** ``git diff --name-status`` between the base commit and the head, or every file
   for a full build. Secret files (``.env``, keys) are never read or recorded.
3. **Analysis.** Changed blobs are read from git objects (never from a worktree another task may
   be writing) and analysed in a thread (:mod:`aifp.indexing.extract`).
4. **Write.** One transaction under the project's advisory lock: the base row must be unchanged
   (else the update starts over); deleted files go, changed files are updated in place (so edges
   into them stay valid) with new symbols, new full-text chunks (``code_file_chunks``,
   :mod:`aifp.indexing.fulltext`) and ``imports`` edges, and the row moves to the head with
   fresh stats. Readers always see an index that matches its head commit.
5. **Edges** (:mod:`aifp.indexing.graph`). Edges into a deleted file become unresolved and keep
   their target; when files are added, unresolved project imports are resolved again. Naming
   ``tests`` edges are recomputed for the whole index, since they depend only on paths.

If the ref moved meanwhile, it goes round again (at most :data:`MAX_ROUNDS`). Freshness is not
needed for correctness: readers overlay the difference between the index head and their worktree
(:mod:`aifp.indexing.lookup`).
"""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass
from itertools import batched
from typing import Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.core.db import tenant_transaction
from aifp.core.ids import uuid7
from aifp.core.logging import get_logger
from aifp.indexing.extract import MAX_READ_BYTES, FileFacts, analyse
from aifp.indexing.graph import Edge, Resolver, file_edges, import_from_metadata, name_tests
from aifp.workspace.paths import is_secret
from aifp.workspace.service import TreeFile, WorkspaceService

log = get_logger(__name__)

MAX_ROUNDS = 3
BLOB_BATCH = 500
CHUNK_BATCH = 500  # full-text chunks per INSERT
RUN_REF_PREFIX = "aif/run/"
Mode = Literal["full", "incremental", "unchanged", "no_ref"]


@dataclass(frozen=True, slots=True)
class IndexRow:
    id: UUID
    ref_name: str
    head: str
    status: str
    text: bool = True  # its files' contents are in the full-text index (built since G-19)


@dataclass(frozen=True, slots=True)
class UpdateResult:
    mode: Mode
    index_id: UUID | None = None
    head: str | None = None
    files: int = 0  # files analysed
    deleted: int = 0


@dataclass(frozen=True, slots=True)
class _Plan:
    full: bool
    facts: list[FileFacts]
    deleted: list[str]


async def find(session: AsyncSession, project_id: UUID, ref: str) -> IndexRow | None:
    """The index of ``ref``; for a run branch without one, the project's latest run index."""
    row = (
        await session.execute(
            text(
                "SELECT id, ref_name, head_commit_sha, status, "
                "jsonb_exists(stats, 'text_chunks') FROM codebase_indexes "
                "WHERE project_id = :p AND (ref_name = :r OR (:rolling AND ref_name LIKE :prefix)) "
                "ORDER BY ref_name = :r DESC, updated_at DESC LIMIT 1"
            ),
            {
                "p": project_id,
                "r": ref,
                "rolling": ref.startswith(RUN_REF_PREFIX),
                "prefix": f"{RUN_REF_PREFIX}%",
            },
        )
    ).one_or_none()
    return None if row is None else IndexRow(row[0], row[1], row[2], row[3], bool(row[4]))


async def update(
    sessions: async_sessionmaker[AsyncSession],
    workspace: WorkspaceService,
    org_id: UUID,
    project_id: UUID,
    ref: str,
) -> UpdateResult:
    repo = await workspace.ensure_repo(org_id, project_id)
    result = UpdateResult("no_ref")
    for _ in range(MAX_ROUNDS):
        head = await workspace.rev_parse(repo, ref)
        if head is None:
            return result
        async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org_id):
            base = await find(session, project_id, ref)
        if base is not None and base.ref_name == ref and base.head == head and base.text:
            return result if result.mode != "no_ref" else UpdateResult("unchanged", base.id, head)
        old = None
        if (
            base is not None
            and base.text
            and await workspace.rev_parse(repo, base.head) is not None
        ):
            old = base.head
        started = time.monotonic()
        plan = await _plan(workspace, org_id, project_id, old, head)
        index_id = await _apply(sessions, org_id, project_id, ref, base, head, plan, started)
        if index_id is None:
            continue  # another update moved the index first
        result = UpdateResult(
            "full" if plan.full else "incremental",
            index_id,
            head,
            len(plan.facts),
            len(plan.deleted),
        )
        log.info(
            "indexing.updated",
            project_id=str(project_id),
            ref=ref,
            mode=result.mode,
            files=result.files,
            deleted=result.deleted,
            duration_ms=round((time.monotonic() - started) * 1000),
        )
    return result


async def _plan(
    workspace: WorkspaceService, org_id: UUID, project_id: UUID, old: str | None, head: str
) -> _Plan:
    tree = {f.path: f for f in await workspace.tree(org_id, project_id, head)}
    deleted: list[str] = []
    if old is None:
        targets = sorted(tree)
    else:
        changed, deleted = await workspace.changed_paths(org_id, project_id, old, head)
        targets = [p for p in changed if p in tree]
        deleted += [p for p in changed if p not in tree]  # now a symlink or submodule
    targets = [p for p in targets if not is_secret(p)]
    readable = [tree[p] for p in targets if tree[p].size <= MAX_READ_BYTES]
    contents: dict[str, bytes] = {}
    for chunk in batched(readable, BLOB_BATCH):
        contents.update(await workspace.read_blobs(org_id, project_id, [f.blob for f in chunk]))

    def analyse_all() -> list[FileFacts]:
        return [_analyse(tree[p], contents) for p in targets]

    facts = await asyncio.to_thread(analyse_all)
    return _Plan(full=old is None, facts=facts, deleted=sorted(set(deleted)))


def _analyse(entry: TreeFile, contents: dict[str, bytes]) -> FileFacts:
    data = contents.get(entry.blob) if entry.size <= MAX_READ_BYTES else None
    return analyse(entry.path, data, size=entry.size, blob=entry.blob, text_chunks=True)


async def _apply(
    sessions: async_sessionmaker[AsyncSession],
    org_id: UUID,
    project_id: UUID,
    ref: str,
    base: IndexRow | None,
    head: str,
    plan: _Plan,
    started: float,
) -> UUID | None:
    async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org_id):
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
            {"k": f"code_index:{project_id}"},
        )
        current = await find(session, project_id, ref)
        seen = None if base is None else (base.id, base.head)
        if (None if current is None else (current.id, current.head)) != seen:
            return None  # moved since the plan was made
        if current is None:
            index_id = uuid7()
            await session.execute(
                text(
                    "INSERT INTO codebase_indexes (id, organization_id, project_id, ref_name, "
                    "head_commit_sha, status) VALUES (:id, :o, :p, :r, :h, 'indexing')"
                ),
                {"id": index_id, "o": org_id, "p": project_id, "r": ref, "h": head},
            )
        else:
            index_id = current.id
            if current.ref_name != ref:  # the next run takes the previous run's index over
                await session.execute(
                    text("UPDATE codebase_indexes SET ref_name = :r WHERE id = :id"),
                    {"r": ref, "id": index_id},
                )
        existing = await _clear(session, index_id, plan)
        added = any(f.path not in existing for f in plan.facts)
        paths = {
            **existing,
            **await _write_files(session, org_id, project_id, index_id, plan.facts, existing),
        }
        resolver = await asyncio.to_thread(Resolver, paths)
        edges = [
            edge
            for fact in plan.facts
            if fact.language and fact.imports
            for edge in file_edges(resolver, fact.path, fact.language, fact.imports)
        ]
        if added and not plan.full:
            dropped, found = await _reresolve(session, index_id, resolver)
            if dropped:
                await session.execute(
                    text("DELETE FROM code_edges WHERE id = ANY(:ids)"), {"ids": dropped}
                )
            edges += found
        await session.execute(
            text("DELETE FROM code_edges WHERE index_id = :i AND kind = 'tests'"), {"i": index_id}
        )
        edges += name_tests(paths)
        await _write_edges(session, org_id, project_id, index_id, edges, paths)
        last = {
            "mode": "full" if plan.full else "incremental",
            "files": len(plan.facts),
            "deleted": len(plan.deleted),
        }
        await session.execute(
            text(
                """
                UPDATE codebase_indexes SET head_commit_sha = :h, status = 'ready', error = NULL,
                  last_full_build_at = CASE WHEN :full THEN now() ELSE last_full_build_at END,
                  languages = (
                    SELECT coalesce(jsonb_object_agg(language, n), '{}'::jsonb) FROM (
                      SELECT language, count(*) AS n FROM code_files
                      WHERE index_id = :i AND indexed AND language IS NOT NULL GROUP BY language
                    ) counts
                  ),
                  stats = (
                    SELECT jsonb_build_object(
                      'files', count(*),
                      'indexed_files', count(*) FILTER (WHERE indexed),
                      'parse_errors', count(*) FILTER (WHERE parse_status = 'error'),
                      'symbols', (SELECT count(*) FROM code_symbols WHERE index_id = :i),
                      'text_chunks',
                        (SELECT count(*) FROM code_file_chunks WHERE index_id = :i),
                      'edges', (SELECT count(*) FROM code_edges WHERE index_id = :i),
                      'duration_ms', CAST(:ms AS integer),
                      'last_update', CAST(:last AS jsonb)
                    ) FROM code_files WHERE index_id = :i
                  )
                WHERE id = :i
                """
            ),
            {
                "h": head,
                "full": plan.full,
                "i": index_id,
                "ms": round((time.monotonic() - started) * 1000),
                "last": json.dumps(last),
            },
        )
    return index_id


async def _clear(session: AsyncSession, index_id: UUID, plan: _Plan) -> dict[str, UUID]:
    """Remove what the update replaces; returns the remaining files' ids by path."""
    if plan.full:
        await session.execute(text("DELETE FROM code_files WHERE index_id = :i"), {"i": index_id})
        return {}
    rows = await session.execute(
        text("SELECT path, id FROM code_files WHERE index_id = :i"), {"i": index_id}
    )
    existing: dict[str, UUID] = {row[0]: row[1] for row in rows}
    gone = [existing.pop(p) for p in plan.deleted if p in existing]
    if gone:
        await session.execute(
            text(
                "UPDATE code_edges SET dst_file_id = NULL "
                "WHERE index_id = :i AND dst_file_id = ANY(:ids)"
            ),
            {"i": index_id, "ids": gone},
        )
        await session.execute(text("DELETE FROM code_files WHERE id = ANY(:ids)"), {"ids": gone})
    kept = [existing[f.path] for f in plan.facts if f.path in existing]
    if kept:
        await session.execute(
            text("DELETE FROM code_symbols WHERE file_id = ANY(:ids)"), {"ids": kept}
        )
        await session.execute(
            text("DELETE FROM code_edges WHERE src_file_id = ANY(:ids)"), {"ids": kept}
        )
        await session.execute(
            text("DELETE FROM code_file_chunks WHERE file_id = ANY(:ids)"), {"ids": kept}
        )
    return existing


async def _write_files(
    session: AsyncSession,
    org_id: UUID,
    project_id: UUID,
    index_id: UUID,
    facts: list[FileFacts],
    existing: dict[str, UUID],
) -> dict[str, UUID]:
    """Insert new files, update changed ones in place (incoming edges keep pointing at them),
    and insert every analysed file's symbols and full-text chunks. Returns the analysed files'
    ids."""
    ids: dict[str, UUID] = {}
    new: list[dict[str, object]] = []
    changed: list[dict[str, object]] = []
    symbols: list[dict[str, object]] = []
    chunks: list[dict[str, object]] = []
    for fact in facts:
        file_id = existing.get(fact.path) or uuid7()
        ids[fact.path] = file_id
        row: dict[str, object] = {
            "id": file_id,
            "sha": fact.content_sha256,
            "language": fact.language,
            "size": fact.size_bytes,
            "lines": fact.line_count,
            "indexed": fact.indexed,
            "vendored": fact.is_vendored,
            "generated": fact.is_generated,
            "test": fact.is_test,
            "instruction": fact.is_instruction_file,
            "status": fact.parse_status,
            "public": fact.public_signature_hash,
        }
        if fact.path in existing:
            changed.append(row)
        else:
            new.append({**row, "o": org_id, "p": project_id, "i": index_id, "path": fact.path})
        symbol_ids = [uuid7() for _ in fact.symbols]
        symbols.extend(
            {
                "id": symbol_ids[symbol.key],
                "o": org_id,
                "p": project_id,
                "i": index_id,
                "f": file_id,
                "kind": symbol.kind,
                "name": symbol.name[:300],
                "qname": symbol.qualified_name[:1500],
                "signature": symbol.signature,
                "docstring": symbol.docstring,
                "parent": None if symbol.parent is None else symbol_ids[symbol.parent],
                "start": symbol.start_line,
                "end": symbol.end_line,
                "sha": symbol.content_sha256,
                "metadata": json.dumps(symbol.metadata),
            }
            for symbol in fact.symbols
        )
        chunks.extend(chunk_rows(org_id, project_id, index_id, file_id, fact))
    if new:
        await session.execute(
            text(
                "INSERT INTO code_files (id, organization_id, project_id, index_id, path, "
                "content_sha256, language, size_bytes, line_count, indexed, is_vendored, "
                "is_generated, is_test, is_instruction_file, parse_status, public_signature_hash) "
                "VALUES (:id, :o, :p, :i, :path, :sha, :language, :size, :lines, :indexed, "
                ":vendored, :generated, :test, :instruction, :status, :public)"
            ),
            new,
        )
    if changed:
        await session.execute(
            text(
                "UPDATE code_files SET content_sha256 = :sha, language = :language, "
                "size_bytes = :size, line_count = :lines, indexed = :indexed, "
                "is_vendored = :vendored, is_generated = :generated, is_test = :test, "
                "is_instruction_file = :instruction, parse_status = :status, "
                "public_signature_hash = :public, updated_at = now() WHERE id = :id"
            ),
            changed,
        )
    if symbols:  # parents precede their members, so each foreign key resolves in order
        await session.execute(
            text(
                "INSERT INTO code_symbols (id, organization_id, project_id, index_id, file_id, "
                "kind, name, qualified_name, signature, docstring, parent_symbol_id, start_line, "
                "end_line, content_sha256, metadata) VALUES (:id, :o, :p, :i, :f, :kind, :name, "
                ":qname, :signature, :docstring, :parent, :start, :end, :sha, "
                "CAST(:metadata AS jsonb))"
            ),
            symbols,
        )
    for batch in batched(chunks, CHUNK_BATCH):
        # The database makes each chunk's tsvector from its content (a generated column).
        await session.execute(
            text(
                "INSERT INTO code_file_chunks (organization_id, project_id, index_id, file_id, "
                "start_line, end_line, content) VALUES (:o, :p, :i, :f, :start, :end, :content)"
            ),
            list(batch),
        )
    return ids


def chunk_rows(
    org_id: UUID, project_id: UUID, index_id: UUID, file_id: UUID, fact: FileFacts
) -> list[dict[str, object]]:
    """The ``code_file_chunks`` rows of one analysed file: none for a file that is not indexed
    (vendored, generated, binary, oversized), whose chunks the analysis leaves empty."""
    return [
        {
            "o": org_id,
            "p": project_id,
            "i": index_id,
            "f": file_id,
            "start": chunk.start_line,
            "end": chunk.end_line,
            "content": chunk.content,
        }
        for chunk in fact.chunks
    ]


async def _reresolve(
    session: AsyncSession, index_id: UUID, resolver: Resolver
) -> tuple[list[int], list[Edge]]:
    """Unresolved project imports that the files now present satisfy: (rows to drop, edges)."""
    rows = await session.execute(
        text(
            "SELECT e.id, s.path, e.metadata FROM code_edges e "
            "JOIN code_files s ON s.id = e.src_file_id "
            "WHERE e.index_id = :i AND e.kind = 'imports' AND e.dst_file_id IS NULL "
            "AND NOT coalesce((e.metadata ->> 'external')::boolean, false)"
        ),
        {"i": index_id},
    )
    dropped: list[int] = []
    edges: list[Edge] = []
    for edge_id, source, metadata in rows:
        imp, language = import_from_metadata(dict(metadata))
        found = resolver.resolve(source, imp, language)
        if any(e.dst is not None for e in found):
            dropped.append(edge_id)
            edges.extend(found)
    return dropped, edges


async def _write_edges(
    session: AsyncSession,
    org_id: UUID,
    project_id: UUID,
    index_id: UUID,
    edges: list[Edge],
    paths: dict[str, UUID],
) -> None:
    rows = [
        {
            "o": org_id,
            "p": project_id,
            "i": index_id,
            "kind": edge.kind,
            "src": paths[edge.src],
            "dst": paths.get(edge.dst) if edge.dst is not None else None,
            "ref": edge.ref[:1000],
            "metadata": json.dumps(edge.metadata),
        }
        for edge in edges
        if edge.src in paths
    ]
    if rows:
        await session.execute(
            text(
                "INSERT INTO code_edges (organization_id, project_id, index_id, kind, src_file_id, "
                "dst_file_id, dst_ref, metadata) VALUES (:o, :p, :i, :kind, :src, :dst, :ref, "
                "CAST(:metadata AS jsonb))"
            ),
            rows,
        )
