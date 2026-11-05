"""Run-event writer (03 §10, 05 §5.3, 13 §3).

Every state change writes its event in the **same transaction** (tenant context required). The
``notify_run_event`` trigger then sends ``NOTIFY project_events '<project_id>:<event_id>'`` on
commit, so subscribers never see events of rolled-back changes.
"""

from __future__ import annotations

import json
import re
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

_TYPE = re.compile(r"^[a-z_]+\.[a-z_.]+$")

_INSERT = text(
    "INSERT INTO run_events (organization_id, project_id, run_id, task_id, type, payload) "
    "VALUES (:org, :project, :run, :task, :type, CAST(:payload AS jsonb))"
)


async def emit(
    session: AsyncSession,
    *,
    organization_id: UUID,
    project_id: UUID,
    type: str,
    data: dict[str, Any],
    run_id: UUID | None = None,
    task_id: UUID | None = None,
) -> None:
    if not _TYPE.fullmatch(type):
        msg = f"invalid event type {type!r}"
        raise ValueError(msg)
    await session.execute(
        _INSERT,
        {
            "org": organization_id,
            "project": project_id,
            "run": run_id,
            "task": task_id,
            "type": type,
            "payload": json.dumps(data, default=str),
        },
    )
