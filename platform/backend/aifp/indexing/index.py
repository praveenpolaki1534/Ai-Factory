"""Index updates (14 §7.2, §7.3): the files and symbols of one ref, kept current incrementally.

:func:`update` brings the index of ``ref`` to the ref's head commit:

1. **Base.** The ref's own ``codebase_indexes`` row; for a run branch without one, the project's
   previous run index, which this run takes over (one active run per project, so it is unused).
   When the base commit is gone from the repository (a recreated workspace), it rebuilds fully.
2. **Changes.** ``git diff --name-status`` between the base commit and the head, or every file
   for a full build. Secret files (``.env``, keys) are never read or recorded.
3. **Analysis.** Changed blobs are read from git objects (never from a worktree another task may
   be writing) and analysed in a thread (:mod:`aifp.indexing.extract`).
4. **Write.** One transaction under the project's advisory lock: the base row must be unchanged
   (else the update starts over), changed and deleted files are replaced, and the row moves to
   the head with fresh stats. Readers always see an index that matches its head commit.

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
from aifp.workspace.paths import is_secret
from aifp.workspace.service import TreeFile, WorkspaceService

log = get_logger(__name__)

MAX_ROUNDS = 3
BLOB_BATCH = 500
RUN_REF_PREFIX = "aif/run/"
Mode = Literal["full", "incremental", "unchanged", "no_ref"]


@dataclass(frozen=True, slots=True)
class IndexRow:
    id: UUID
    ref_name: str
    head: str
    status: str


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
    removed: list[str]  # paths whose rows go (deleted, or replaced by ``facts``)


async def find(session: AsyncSession, project_id: UUID, ref: str) -> IndexRow | None:
    """The index of ``ref``; for a run branch without one, the project's latest run index."""
    row = (
        await session.execute(
            text(
                "SELECT id, ref_name, head_commit_sha, status FROM codebase_indexes "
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
    return None if row is None else IndexRow(row[0], row[1], row[2], row[3])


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
        if base is not None and base.ref_name == ref and base.head == head:
            return result if result.mode != "no_ref" else UpdateResult("unchanged", base.id, head)
        old = None
        if base is not None and await workspace.rev_parse(repo, base.head) is not None:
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
            len(plan.removed) - len(plan.facts),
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
    return _Plan(full=old is None, facts=facts, removed=sorted({*deleted, *targets}))


def _analyse(entry: TreeFile, contents: dict[str, bytes]) -> FileFacts:
    data = contents.get(entry.blob) if entry.size <= MAX_READ_BYTES else None
    return analyse(entry.path, data, size=entry.size, blob=entry.blob)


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
        if plan.full:
            await session.execute(
                text("DELETE FROM code_files WHERE index_id = :i"), {"i": index_id}
            )
        elif plan.removed:
            await session.execute(
                text("DELETE FROM code_files WHERE index_id = :i AND path = ANY(:paths)"),
                {"i": index_id, "paths": plan.removed},
            )
        await _insert(session, org_id, project_id, index_id, plan.facts)
        last = {
            "mode": "full" if plan.full else "incremental",
            "files": len(plan.facts),
            "removed": len(plan.removed),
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
                      'edges', 0,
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


async def _insert(
    session: AsyncSession, org_id: UUID, project_id: UUID, index_id: UUID, facts: list[FileFacts]
) -> None:
    files: list[dict[str, object]] = []
    symbols: list[dict[str, object]] = []
    for fact in facts:
        file_id = uuid7()
        files.append(
            {
                "id": file_id,
                "o": org_id,
                "p": project_id,
                "i": index_id,
                "path": fact.path,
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
        )
        ids = [uuid7() for _ in fact.symbols]
        for symbol in fact.symbols:
            symbols.append(
                {
                    "id": ids[symbol.key],
                    "o": org_id,
                    "p": project_id,
                    "i": index_id,
                    "f": file_id,
                    "kind": symbol.kind,
                    "name": symbol.name[:300],
                    "qname": symbol.qualified_name[:1500],
                    "signature": symbol.signature,
                    "docstring": symbol.docstring,
                    "parent": None if symbol.parent is None else ids[symbol.parent],
                    "start": symbol.start_line,
                    "end": symbol.end_line,
                    "sha": symbol.content_sha256,
                    "metadata": json.dumps(symbol.metadata),
                }
            )
    if files:
        await session.execute(
            text(
                "INSERT INTO code_files (id, organization_id, project_id, index_id, path, "
                "content_sha256, language, size_bytes, line_count, indexed, is_vendored, "
                "is_generated, is_test, is_instruction_file, parse_status, public_signature_hash) "
                "VALUES (:id, :o, :p, :i, :path, :sha, :language, :size, :lines, :indexed, "
                ":vendored, :generated, :test, :instruction, :status, :public)"
            ),
            files,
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
