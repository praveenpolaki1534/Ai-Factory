"""Code context for an agent attempt (14 §8 steps 1-7, basic P3; 07 §5.6 representations).

1. **Query** (:func:`plan_query`, deterministic; no query-expansion model call yet): the task's
   owned paths, the names (``OrderService``, ``list_items``, ``OrderService.create``, anything in
   backticks) and file paths in its title and spec, and the paths in the last failure.
2. **Candidates** over the files this attempt can see (:mod:`aifp.indexing.lookup`):

   ============================================  =========================  =====
   Candidate                                     Priority                   Layer
   ============================================  =========================  =====
   owned files named exactly (no glob)           1.0, required              L5
   files the last failure names                  0.9                        L5
   files the task mentions                       0.85                       L5
   files defining a named symbol (score ≥ 0.65)  0.4 + 0.35 * ``S_symbol``  L5
   files under owned globs (at most 10)          0.45                       L5
   files the task's upstream tasks changed       0.6                        L5
   files the targets import (one hop)            0.45                       L4
   files that import the targets (one hop)       0.35                       L4
   tests of the targets (by import or by name)   0.4                        L5
   ============================================  =========================  =====

   The targets are the owned, named, mentioned and failing files; upstream files are the
   contracts the task builds on (14 §4 L5: the API a ``backend_dev`` task wrote for a
   ``frontend_dev`` task) and are not expanded. Files already changed in this run (``main`` to
   the attempt's base commit) get +0.1 (``S_recent``). At most 40 files, by priority.
3. **Representations** (07 §5.6): ``raw`` (the worktree content with its sha256, usable for
   ``fs.apply_patch``), ``excerpt`` (an outline of signatures and docstrings; matched symbols in
   full; the first lines of files without symbols), ``pointer`` (path, size, top symbols). L4
   neighbours start at ``excerpt``. Summaries arrive with file summaries (14 §5). The
   ContextBuilder fits them to the budget and records what it dropped (07 §5.3-5.4).

Secret files are never read. Retrieval is best effort: the runtime logs a failure and runs the
attempt without code context.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.context.builder import ContextItem, Layer
from aifp.core.db import tenant_transaction
from aifp.indexing import lookup, related
from aifp.indexing.extract import MAX_PARSE_BYTES, analyse, is_test_path, parseable
from aifp.indexing.graph import Resolver, name_tests
from aifp.indexing.mentions import EXTENSION, match, paths_in
from aifp.indexing.symbols import Symbol
from aifp.workspace.paths import PathPolicyError, covered, is_secret, resolve
from aifp.workspace.service import WorkspaceService, Worktree, run_branch

MAX_FILES = 40
MAX_UPSTREAM = 20
RECENT_BOOST = 0.1
MAX_GLOB_FILES = 10
MAX_NAMES = 20
MAX_OUTLINE = 120  # symbol lines per outline
HEAD_LINES = 30  # the excerpt of a file without symbols
_GLOB = frozenset("*?[")
_BACKTICK = re.compile(r"`([^`\n]{1,200})`")
_CAMEL = re.compile(r"\b[A-Z][a-z0-9]+(?:[A-Z][A-Za-z0-9]*)+\b")
_SNAKE = re.compile(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b")
_DOTTED = re.compile(r"\b[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+\b")


@dataclass(frozen=True, slots=True)
class Query:
    owned_files: tuple[str, ...]
    owned_globs: tuple[str, ...]
    names: tuple[str, ...]
    paths: tuple[str, ...]
    failure_paths: tuple[str, ...]


def _strings(value: Any) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list | tuple):
        for item in value:
            yield from _strings(item)


def _unique(values: Iterable[str], limit: int) -> tuple[str, ...]:
    return tuple(dict.fromkeys(v for v in values if v))[:limit]


def plan_query(
    title: str,
    spec: dict[str, Any],
    owned_paths: Sequence[str],
    last_error: dict[str, Any] | None,
) -> Query:
    """Step 1 of 14 §8: what to look for, from the task alone."""
    text = "\n".join([title, *_strings(spec)])[:20_000]
    failure = json.dumps(last_error, sort_keys=True, default=str)[:20_000] if last_error else ""
    paths = paths_in(text)
    names: list[str] = []
    for tick in _BACKTICK.finditer(text):
        token = tick.group(1).strip()
        if re.fullmatch(r"[A-Za-z_][\w.]*", token) and not EXTENSION.search(token):
            names.append(token)
    for pattern in (_CAMEL, _SNAKE, _DOTTED):
        names += [
            m.group(0)
            for m in pattern.finditer(text)
            if not EXTENSION.search(m.group(0)) and len(m.group(0)) > 3
        ]
    owned = [p.strip() for p in owned_paths if p.strip()]
    return Query(
        owned_files=_unique((p for p in owned if not _GLOB & set(p) and not p.endswith("/")), 50),
        owned_globs=_unique((p for p in owned if _GLOB & set(p) or p.endswith("/")), 50),
        names=_unique(names, MAX_NAMES),
        paths=paths,
        failure_paths=paths_in(failure),
    )


@dataclass
class _Candidate:
    path: str
    layer: Layer
    priority: float
    required: bool = False
    reasons: set[str] = field(default_factory=set)
    focus: set[str] = field(default_factory=set)


class _Candidates(dict[str, _Candidate]):
    def add(
        self,
        path: str,
        layer: Layer,
        priority: float,
        reason: str,
        *,
        required: bool = False,
        focus: Iterable[str] = (),
    ) -> None:
        if is_secret(path):
            return
        found = self.get(path)
        if found is None:
            self[path] = _Candidate(path, layer, priority, required, {reason}, set(focus))
            return
        found.priority = max(found.priority, priority)
        found.required |= required
        found.reasons.add(reason)
        found.focus.update(focus)
        if layer == "L5":
            found.layer = "L5"


def boost_recent(found: Iterable[_Candidate], recent: set[str]) -> None:
    """``S_recent`` (14 §8): files changed earlier in this run weigh a little more."""
    for candidate in found:
        if candidate.path in recent:
            candidate.priority = min(1.0, candidate.priority + RECENT_BOOST)
            candidate.reasons.add("recent")


async def upstream_files(
    sessions: async_sessionmaker[AsyncSession], org_id: UUID, task_id: UUID
) -> list[str]:
    """The files the task's completed upstream tasks reported changing."""
    async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org_id):
        rows = await session.execute(
            text(
                "SELECT t.result -> 'changed_files' FROM task_dependencies d "
                "JOIN execution_tasks t ON t.id = d.depends_on_task_id "
                "WHERE d.task_id = :t AND t.status = 'completed' ORDER BY t.task_key"
            ),
            {"t": task_id},
        )
        files: list[str] = []
        for (value,) in rows:
            listed = json.loads(value) if isinstance(value, str) else value
            if isinstance(listed, list):
                files += [str(f) for f in listed if isinstance(f, str)]
    return list(dict.fromkeys(files))[:MAX_UPSTREAM]


async def candidates(
    sessions: async_sessionmaker[AsyncSession],
    org_id: UUID,
    v: lookup.View,
    q: Query,
    *,
    upstream: Sequence[str] = (),
    recent: set[str] | None = None,
) -> list[_Candidate]:
    """Steps 2-6 of 14 §8 (no FTS over files or summaries yet)."""
    async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org_id):
        visible = await related.visible_paths(session, v)
    found = _Candidates()
    for path in q.owned_files:
        if path in visible:
            found.add(path, "L5", 1.0, "owned", required=True)
    for path in q.failure_paths:
        if (file := match(path, visible)) is not None:
            found.add(file, "L5", 0.9, "failure")
    for path in q.paths:
        if (file := match(path, visible)) is not None:
            found.add(file, "L5", 0.85, "mentioned")
    for name in q.names:
        hits, _ = await lookup.search(sessions, org_id, v, name, limit=5)
        for hit in hits:
            if hit.score >= 0.65:
                found.add(
                    hit.path,
                    "L5",
                    0.4 + 0.35 * hit.score,
                    "symbol",
                    focus=[hit.qualified_name] if hit.kind != "module" else [],
                )
    targets = set(found)
    if q.owned_globs:
        under = sorted(
            (p for p in visible if p not in found and covered(p, q.owned_globs)),
            key=lambda p: (not parseable(p), is_test_path(p), p),
        )
        for path in under[:MAX_GLOB_FILES]:
            found.add(path, "L5", 0.45, "owned_glob")
    if targets:
        resolver = await asyncio.to_thread(Resolver, visible)
        new = v.index is not None and any(t in v.present for t in targets)
        async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org_id):
            out_edges = await related.outgoing(session, v, resolver, targets)
            in_edges = await related.incoming(session, v, resolver, targets, new)
        for edge in out_edges:
            if edge.dst is not None:
                found.add(edge.dst, "L4", 0.45, "imported")
        for edge in in_edges:
            if is_test_path(edge.src):
                found.add(edge.src, "L5", 0.4, "test")
            else:
                found.add(edge.src, "L4", 0.35, "importer")
        for edge in name_tests(visible):
            if edge.dst in targets:
                found.add(edge.src, "L5", 0.4, "test")
    for path in upstream:
        if path in visible:
            found.add(path, "L5", 0.6, "upstream")
    boost_recent(found.values(), recent or set())
    ranked = sorted(found.values(), key=lambda c: (not c.required, -c.priority, c.path))
    return ranked[:MAX_FILES]


def _depths(symbols: Sequence[Symbol]) -> dict[int, int]:
    depths: dict[int, int] = {}
    for symbol in symbols:
        parent = symbol.parent
        depths[symbol.key] = 0 if parent is None else depths.get(parent, 0) + 1
    return depths


def outline(path: str, text: str, symbols: Sequence[Symbol], focus: set[str]) -> str:
    """The ``excerpt`` of a file: signatures and docstrings, matched symbols in full."""
    lines = text.splitlines()
    head = f"File: {path} ({len(lines)} lines). Outline; read the file with fs.read."
    shown = [s for s in symbols if s.kind != "module"]
    if not shown:
        body = lines[:HEAD_LINES]
        more = [f"[… {len(lines) - HEAD_LINES} more lines]"] if len(lines) > HEAD_LINES else []
        return "\n".join([f"File: {path} ({len(lines)} lines). First lines:", *body, *more])
    depth = _depths(symbols)
    out = [head]
    for symbol in shown[:MAX_OUTLINE]:
        indent = "  " * max(0, depth[symbol.key] - 1)
        label = symbol.signature or f"{symbol.kind} {symbol.name}"
        doc = (symbol.docstring or "").split("\n", 1)[0]
        out.append(
            f"{indent}L{symbol.start_line}-{symbol.end_line} {label}" + (f" — {doc}" if doc else "")
        )
        if symbol.qualified_name in focus:
            out += lines[symbol.start_line - 1 : symbol.end_line]
    if len(shown) > MAX_OUTLINE:
        out.append(f"[… {len(shown) - MAX_OUTLINE} more symbols]")
    return "\n".join(out)


def pointer(path: str, text: str, symbols: Sequence[Symbol]) -> str:
    top = [s.name for s in symbols if s.kind != "module" and s.parent in {None, 0}][:8]
    lines = len(text.splitlines())
    return f"{path}: {lines} lines" + (f"; defines {', '.join(top)}" if top else "")


def _read(root: Path, path: str) -> str | None:
    try:
        target = resolve(root, path)
        if not target.is_file() or target.stat().st_size > MAX_PARSE_BYTES:
            return None
        data = target.read_bytes()
    except (PathPolicyError, OSError):
        return None
    if b"\x00" in data[:8192]:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _items(root: Path, chosen: Sequence[_Candidate], refs: dict[str, str]) -> list[ContextItem]:
    items: list[ContextItem] = []
    for c in chosen:
        text = _read(root, c.path)
        if text is None:
            continue
        symbols = analyse(c.path, text.encode("utf-8")).symbols
        key, ref = f"file:{c.path}", refs[c.path]
        tip = ContextItem.of(
            c.layer,
            key,
            pointer(c.path, text, symbols),
            source_ref=ref,
            representation="pointer",
            priority=c.priority,
        )
        excerpt = ContextItem.of(
            c.layer,
            key,
            outline(c.path, text, symbols, c.focus),
            source_ref=ref,
            representation="excerpt",
            priority=c.priority,
            required=c.required,
            alternatives=(tip,),
        )
        if c.layer == "L4":
            items.append(excerpt)
            continue
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        raw = f"File: {c.path} ({len(text.splitlines())} lines, sha256 {digest})\n{text}"
        items.append(
            ContextItem.of(
                c.layer,
                key,
                raw,
                source_ref=ref,
                priority=c.priority,
                required=c.required,
                alternatives=(excerpt, tip),
            )
        )
    return items


async def code_items(
    sessions: async_sessionmaker[AsyncSession],
    workspace: WorkspaceService,
    *,
    org_id: UUID,
    project_id: UUID,
    run_no: int,
    worktree: Worktree,
    title: str,
    spec: dict[str, Any],
    owned_paths: Sequence[str],
    last_error: dict[str, Any] | None,
    task_id: UUID | None = None,
) -> list[ContextItem]:
    q = plan_query(title, spec, owned_paths, last_error)
    v = await lookup.view(sessions, workspace, worktree, org_id, project_id, run_branch(run_no))
    upstream = await upstream_files(sessions, org_id, task_id) if task_id is not None else []
    recent: set[str] = set()
    main = await workspace.rev_parse(workspace.repo_dir(org_id, project_id), "main")
    if main is not None and main != worktree.base_commit:
        changed_in_run, _ = await workspace.changed_paths(
            org_id, project_id, main, worktree.base_commit
        )
        recent = set(changed_in_run)
    chosen = await candidates(sessions, org_id, v, q, upstream=upstream, recent=recent)
    changed = set(v.present) if v.index is not None else set()
    refs = {
        c.path: f"{c.path}@{'worktree' if c.path in changed else worktree.base_commit}"
        for c in chosen
    }
    return await asyncio.to_thread(_items, worktree.path, chosen, refs)
