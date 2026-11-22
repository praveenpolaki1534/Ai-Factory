"""``code.*`` tools (14 §3, §7-§8): symbol lookup over the code index and the attempt's worktree.

- ``code.search_symbols``: where classes, functions, methods, types and constants are defined,
  ranked by :func:`aifp.indexing.lookup.score`, optionally narrowed by kind and path.
- ``code.get_symbol``: one definition by qualified name: its source lines read from the
  worktree (with the file's sha256 for ``fs.apply_patch``), signature, docstring and members.
  Several matches return the candidates; none returns the closest names.
- ``code.related``: a file's or symbol's imports, importers and tests
  (:mod:`aifp.indexing.related`).

- ``code.search_text`` (G-19): lines that hold the query's words, from the full-text index of
  file contents, ranked, with file and line; cheaper than ``fs.search`` on a large repository,
  which reads every file of the worktree.

All see the run branch's index plus the attempt's own changes (:mod:`aifp.indexing.lookup`).
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.indexing import lookup, related
from aifp.workspace import files
from aifp.workspace.service import WorkspaceService, Worktree, run_branch


async def search_symbols(
    sessions: async_sessionmaker[AsyncSession],
    org_id: UUID,
    v: lookup.View,
    data: dict[str, Any],
) -> dict[str, Any]:
    found, total = await lookup.search(
        sessions,
        org_id,
        v,
        data["query"],
        kinds=data.get("kinds") or (),
        path=data.get("path") or "",
        limit=data["limit"],
    )
    out: dict[str, Any] = {
        "query": data["query"],
        "symbols": [f.brief() for f in found],
        "total": total,
        **v.describe(),
    }
    if not found:
        out["hint"] = "no symbol matched; try part of the name, or fs.search for literal text"
    return out


async def search_text(
    sessions: async_sessionmaker[AsyncSession],
    org_id: UUID,
    v: lookup.View,
    root: Path,
    data: dict[str, Any],
) -> dict[str, Any]:
    found, total = await lookup.search_text(
        sessions, org_id, v, root, data["query"], path=data.get("path") or "", limit=data["limit"]
    )
    out: dict[str, Any] = {
        "query": data["query"],
        "matches": [hit.brief() for hit in found],
        "total": total,
        **v.describe(),
    }
    if total > len(found):
        out["truncated"] = f"[{total - len(found)} more matching places; narrow path or query]"
    if not found:
        out["hint"] = (
            "no line holds every word; use fewer words, or fs.search for an exact piece of text"
        )
    return out


async def _one(
    sessions: async_sessionmaker[AsyncSession],
    org_id: UUID,
    v: lookup.View,
    name: str,
    path: str,
) -> lookup.Found | dict[str, Any]:
    """The single symbol with this qualified name, or the answer to give when there is not one."""
    matches, _ = await lookup.get(sessions, org_id, v, name, path)
    if len(matches) == 1:
        return matches[0]
    if not matches:
        tail = name.rsplit(".", 1)[-1]
        similar, _ = await lookup.search(sessions, org_id, v, tail, limit=5)
        return {
            "found": False,
            "qualified_name": name,
            "similar": [f.brief() for f in similar],
            **v.describe(),
        }
    return {
        "found": False,
        "qualified_name": name,
        "ambiguous": [f.brief() for f in matches],
        "hint": "pass the path of the one you mean",
    }


async def related_to(
    sessions: async_sessionmaker[AsyncSession],
    org_id: UUID,
    v: lookup.View,
    data: dict[str, Any],
) -> dict[str, Any]:
    symbol = None
    path = data.get("path") or ""
    if data.get("qualified_name"):
        found = await _one(sessions, org_id, v, data["qualified_name"], "")
        if isinstance(found, dict):
            return found
        symbol, path = found, found.path
    return await related.related(
        sessions, org_id, v, path, symbol=symbol, depth=data["depth"], limit=data["limit"]
    )


async def get_symbol(
    sessions: async_sessionmaker[AsyncSession],
    org_id: UUID,
    v: lookup.View,
    root: Path,
    data: dict[str, Any],
) -> dict[str, Any]:
    name = data["qualified_name"]
    matches, members = await lookup.get(sessions, org_id, v, name, data.get("path") or "")
    if len(matches) != 1:
        answer = await _one(sessions, org_id, v, name, data.get("path") or "")
        assert isinstance(answer, dict)
        return answer
    match = matches[0]
    source = await asyncio.to_thread(files.read, root, match.path, match.start_line, match.end_line)
    symbol = match.brief()
    if match.docstring:
        symbol["docstring"] = match.docstring
    symbol.pop("doc", None)
    if match.metadata:
        symbol["metadata"] = match.metadata
    return {
        "found": True,
        "symbol": symbol,
        "members": [
            {k: m.brief()[k] for k in ("kind", "name", "signature", "start_line", "end_line")}
            for m in members
        ],
        "source": source,
    }


async def call(
    sessions: async_sessionmaker[AsyncSession],
    workspace: WorkspaceService,
    worktree: Worktree,
    org_id: UUID,
    project_id: UUID,
    run_no: int,
    name: str,
    data: dict[str, Any],
) -> dict[str, Any]:
    v = await lookup.view(sessions, workspace, worktree, org_id, project_id, run_branch(run_no))
    if name == "code.search_symbols":
        return await search_symbols(sessions, org_id, v, data)
    if name == "code.search_text":
        return await search_text(sessions, org_id, v, worktree.path, data)
    if name == "code.get_symbol":
        return await get_symbol(sessions, org_id, v, worktree.path, data)
    if name == "code.related":
        return await related_to(sessions, org_id, v, data)
    msg = f"unknown code tool {name}"
    raise ValueError(msg)
