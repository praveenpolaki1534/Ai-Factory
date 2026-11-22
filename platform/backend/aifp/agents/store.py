"""Attempt persistence: the transcript (``agent_messages``), tool audit and agent events (04 §8.2
step 8, §9.1; 08 §A17).

Each write is its own short tenant transaction, so a crashed attempt keeps everything up to its
last turn (14 §12.1). Content over 64 KiB is cut with an explicit marker and its sha256 (object
storage offload comes later). The tool audit writes a ``tool_call`` and a ``tool_result`` message
plus an ``agent.tool_call`` event for every call, denials included.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.core.db import tenant_transaction
from aifp.events import service as events
from aifp.tools.gateway import ToolCall, ToolResult

MAX_CONTENT_BYTES = 64 * 1024
_INSERT = text(
    """
    INSERT INTO agent_messages (organization_id, project_id, run_id, agent_execution_id, seq,
      type, tool_name, tool_call_id, content, content_tokens, is_error, duration_ms)
    VALUES (:org, :project, :run, :exec, :seq, :type, :tool, :call, CAST(:content AS jsonb),
      :tokens, :error, :duration)
    """
)


def _bounded(content: Any) -> str:
    raw = json.dumps(content, ensure_ascii=False, default=str, sort_keys=True)
    if len(raw.encode("utf-8")) <= MAX_CONTENT_BYTES:
        return raw
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    head = raw.encode("utf-8")[: MAX_CONTENT_BYTES - 512].decode("utf-8", "ignore")
    return json.dumps({"truncated": True, "sha256": digest, "head": head})


SUMMARY_MAX = 160


def tool_summary(call: ToolCall) -> str:
    """``fs.apply_patch app/cart.py``, ``exec.run npm test``: the tool and what it acts on.

    Only the path, the command line or the search text: never file contents, patches or a
    report's body, which stay in the transcript.
    """
    data = call.input if isinstance(call.input, dict) else {}
    argv = data.get("argv")
    if isinstance(argv, list) and argv:
        target = " ".join(str(a) for a in argv)
    else:
        target = next(
            (str(data[k]) for k in ("path", "command", "query", "url") if data.get(k)), ""
        )
    steps = data.get("steps")  # browser.check: the first path it opens
    if not target and isinstance(steps, list):
        target = next((str(s["path"]) for s in steps if isinstance(s, dict) and s.get("path")), "")
    text = f"{call.name} {' '.join(target.split())}".strip()
    return text if len(text) <= SUMMARY_MAX else text[: SUMMARY_MAX - 1] + "…"


@dataclass
class ExecutionStore:
    sessions: async_sessionmaker[AsyncSession]
    organization_id: UUID
    project_id: UUID
    run_id: UUID
    task_id: UUID
    execution_id: UUID
    seq: int = 0

    async def message(
        self,
        type_: str,
        content: Any,
        *,
        tool_name: str | None = None,
        tool_call_id: str | None = None,
        is_error: bool = False,
        duration_ms: int | None = None,
        tokens: int | None = None,
    ) -> None:
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=self.organization_id),
        ):
            await session.execute(
                _INSERT,
                {
                    "org": self.organization_id,
                    "project": self.project_id,
                    "run": self.run_id,
                    "exec": self.execution_id,
                    "seq": self.seq,
                    "type": type_,
                    "tool": tool_name,
                    "call": tool_call_id,
                    "content": _bounded(content),
                    "tokens": tokens,
                    "error": is_error,
                    "duration": duration_ms,
                },
            )
        self.seq += 1

    async def event(self, type_: str, data: dict[str, Any]) -> None:
        async with (
            self.sessions() as session,
            tenant_transaction(session, user_id=None, org_id=self.organization_id),
        ):
            await events.emit(
                session,
                organization_id=self.organization_id,
                project_id=self.project_id,
                run_id=self.run_id,
                task_id=self.task_id,
                type=type_,
                data={"agent_execution_id": str(self.execution_id), **data},
            )

    async def record(self, call: ToolCall, result: ToolResult) -> None:
        """The ToolGateway's audit sink."""
        await self.message(
            "tool_call", {"input": call.input}, tool_name=call.name, tool_call_id=call.id
        )
        await self.message(
            "tool_result",
            result.content,
            tool_name=call.name,
            tool_call_id=call.id,
            is_error=result.is_error,
            duration_ms=result.duration_ms,
        )
        await self.event(
            "agent.tool_call",
            {
                "tool": call.name,
                # What the clients show as the agent's activity: the tool and its target.
                "summary": tool_summary(call),
                "status": "error" if result.is_error else "ok",
                "outcome": result.error_code or ("control" if result.control else "ok"),
                "duration_ms": result.duration_ms,
            },
        )
