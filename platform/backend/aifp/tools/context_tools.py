"""``context.*`` tools (14 §3): read-only views of the project's current memory.

- ``context.get_spec``: the ``unified_spec`` memory; with requirement keys, only the sections that
  mention them (and the keys that were not found). A project without one gets what the platform
  knows instead (``available`` stays False): the project summary and the observed conventions
  (:mod:`aifp.context.facts`), so the call is not a dead end.
- ``context.get_architecture``: the ``architecture_summary``, and the modules with summaries; with
  a module path, that module's ``module_summary`` (the closest summarised parent module counts).
- ``context.get_decisions``: ``decision`` entries, optionally filtered by text.

The structured requirement and architecture tables arrive in P4; until then these read memory,
which is what the context builder preloads as L2/L3. Nothing here writes.
"""

from __future__ import annotations

import re
from itertools import pairwise
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.context import memory
from aifp.context.memory import MemoryKind
from aifp.core.db import tenant_transaction

NO_SPEC = "No unified specification has been published for this project yet; use the task spec."
NO_SPEC_BUT = (
    "No unified specification has been published for this project yet. What follows is the "
    "project summary and the conventions observed in its code; the task spec says what to build."
)
_HEADING = re.compile(r"^#{1,6} ", re.MULTILINE)


def sections(content: str) -> list[str]:
    """Markdown sections (split at headings), or paragraphs when there are no headings."""
    text = content.replace("\r\n", "\n")
    starts = [m.start() for m in _HEADING.finditer(text)]
    if not starts:
        return [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    bounds = [*starts, len(text)]
    head = text[: starts[0]].strip()
    parts = [text[a:b].strip() for a, b in pairwise(bounds)]
    return [p for p in ([head] if head else []) + parts if p]


async def get_spec(session: AsyncSession, project_id: UUID, keys: list[str]) -> dict[str, Any]:
    entries = await memory.current_of_kinds(session, project_id, (MemoryKind.UNIFIED_SPEC,))
    if not entries:
        known = await memory.current_of_kinds(
            session, project_id, (MemoryKind.PROJECT_SUMMARY, MemoryKind.CONVENTION)
        )
        by_kind = {e.kind: e.content for e in known if not e.scope_key}
        if not by_kind:
            return {"available": False, "message": NO_SPEC}
        return {
            "available": False,
            "message": NO_SPEC_BUT,
            "project_summary": by_kind.get(MemoryKind.PROJECT_SUMMARY.value),
            "conventions": by_kind.get(MemoryKind.CONVENTION.value),
        }
    content = "\n\n".join(e.content for e in entries)
    versions = {e.scope_key or "project": e.version for e in entries}
    if not keys:
        return {"available": True, "versions": versions, "spec": content}
    matched = [s for s in sections(content) if any(k in s for k in keys)]
    missing = [k for k in keys if not any(k in s for s in matched)]
    return {"available": True, "versions": versions, "parts": matched, "missing": missing}


def _module(path: str) -> str:
    return path.strip().strip("/")


async def get_architecture(
    session: AsyncSession, project_id: UUID, module: str | None
) -> dict[str, Any]:
    summary = await memory.current(session, project_id, MemoryKind.ARCHITECTURE_SUMMARY)
    modules = await memory.current_of_kinds(session, project_id, (MemoryKind.MODULE_SUMMARY,))
    names = [m.scope_key for m in modules]
    if module is None:
        return {
            "architecture": summary.content if summary is not None else None,
            "modules": names,
        }
    wanted = _module(module)
    candidates = [
        m
        for m in modules
        if wanted == _module(m.scope_key) or wanted.startswith(_module(m.scope_key) + "/")
    ]
    if not candidates:
        return {"module": wanted, "found": False, "modules": names}
    best = max(candidates, key=lambda m: len(_module(m.scope_key)))
    return {"module": best.scope_key, "found": True, "summary": best.content}


async def get_decisions(
    session: AsyncSession, project_id: UUID, query: str | None, limit: int
) -> dict[str, Any]:
    entries = await memory.current_of_kinds(session, project_id, (MemoryKind.DECISION,))
    needle = (query or "").casefold()
    found = [e for e in entries if not needle or needle in e.content.casefold()]
    shown = found[-limit:]
    return {
        "total": len(found),
        "decisions": [{"id": e.scope_key, "content": e.content} for e in shown],
    }


async def call(
    sessions: async_sessionmaker[AsyncSession],
    org_id: UUID,
    project_id: UUID,
    name: str,
    data: dict[str, Any],
) -> dict[str, Any]:
    async with sessions() as session, tenant_transaction(session, user_id=None, org_id=org_id):
        if name == "context.get_spec":
            return await get_spec(session, project_id, list(data.get("requirement_keys") or []))
        if name == "context.get_architecture":
            return await get_architecture(session, project_id, data.get("module"))
        if name == "context.get_decisions":
            return await get_decisions(session, project_id, data.get("query"), data["limit"])
    msg = f"unknown context tool {name}"
    raise ValueError(msg)
