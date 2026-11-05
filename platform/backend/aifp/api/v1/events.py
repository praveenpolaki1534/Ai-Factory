"""GET /api/v1/projects/{project_id}/events: Server-Sent Events (13 §3, ADR-011).

Backfill after ``Last-Event-ID`` (or ``?after=``) from ``run_events`` in pages of 1000, then live.
Rows are always read through RLS in a fresh tenant transaction. Keep-alive comment every 15 s;
access is re-checked every 5 minutes and the stream ends with ``event: reset`` when revoked.
The re-check uses the credential the stream was opened with: the session cookie, or the personal
API token (whose org binding and scope cap are applied again).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.api.deps import (
    DbDep,
    PolicyDep,
    PrincipalDep,
    SettingsDep,
    bearer_credential,
    cookie_names,
    request_meta,
)
from aifp.core.db import tenant_transaction
from aifp.core.errors import ProblemCode, ProblemError, problem
from aifp.events.broker import EventBroker
from aifp.iam import api_tokens
from aifp.iam.grants import bind_grant
from aifp.iam.service import Principal, SessionPolicy, resolve_session
from aifp.projects import service as projects

router = APIRouter(tags=["events"])

BACKFILL_PAGE = 1000
KEEPALIVE_S = 15.0
POLL_WITHOUT_LISTENER_S = 2.0
REAUTH_INTERVAL_S = 300.0
MAX_STREAMS_PER_USER = 10  # 13 §1.9

_FETCH = text(
    "SELECT id, type, run_id, task_id, payload, created_at FROM run_events "
    "WHERE project_id = :project AND id > :after "
    "AND (CAST(:prefixes AS text[]) IS NULL OR EXISTS ("
    "  SELECT 1 FROM unnest(CAST(:prefixes AS text[])) AS p WHERE starts_with(type, p))) "
    "AND (CAST(:run AS uuid) IS NULL OR run_id = CAST(:run AS uuid) OR run_id IS NULL) "
    "ORDER BY id LIMIT :limit"
)


@dataclass(frozen=True, slots=True)
class StreamCredential:
    """What the stream was opened with, kept to re-check access while it runs."""

    kind: Literal["session", "token"]
    value: str
    ip: str | None = None


def _rfc3339(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def format_event(row: Any, project_id: UUID) -> str:
    envelope = {
        "type": row.type,
        "ts": _rfc3339(row.created_at),
        "project_id": str(project_id),
        "run_id": str(row.run_id) if row.run_id else None,
        "task_id": str(row.task_id) if row.task_id else None,
        "data": row.payload,
    }
    return (
        f"id: {row.id}\nevent: {row.type}\ndata: {json.dumps(envelope, separators=(',', ':'))}\n\n"
    )


def _reset(reason: str) -> str:
    return f"event: reset\ndata: {json.dumps({'reason': reason})}\n\n"


async def _fetch(
    sessions: async_sessionmaker[AsyncSession],
    *,
    user_id: UUID,
    org_id: UUID,
    project_id: UUID,
    after: int,
    prefixes: list[str] | None,
    run_id: UUID | None,
) -> list[Any]:
    async with sessions() as session, tenant_transaction(session, user_id=user_id, org_id=org_id):
        rows = await session.execute(
            _FETCH,
            {
                "project": project_id,
                "after": after,
                "prefixes": prefixes,
                "run": run_id,
                "limit": BACKFILL_PAGE,
            },
        )
        return list(rows)


async def _still_allowed(
    sessions: async_sessionmaker[AsyncSession],
    credential: StreamCredential,
    policy: SessionPolicy,
    project_id: UUID,
) -> bool:
    async with sessions() as session:
        async with session.begin():
            if credential.kind == "token":
                grant = await api_tokens.authenticate(session, credential.value, ip=credential.ip)
                bind_grant(session, grant)
                user_id = grant.user_id if grant is not None else None
            else:
                found = await resolve_session(session, credential.value, policy)
                user_id = found.user_id if found is not None else None
        if user_id is None:
            return False
        try:
            async with tenant_transaction(session, user_id=user_id):
                await projects.load_access(session, user_id=user_id, project_id=project_id)
        except ProblemError:
            return False
        return True


async def event_stream(
    *,
    request: Request,
    sessions: async_sessionmaker[AsyncSession],
    broker: EventBroker,
    principal: Principal,
    credential: StreamCredential,
    policy: SessionPolicy,
    org_id: UUID,
    project_id: UUID,
    after: int,
    prefixes: list[str] | None,
    run_id: UUID | None,
) -> AsyncIterator[str]:
    yield "retry: 3000\n\n"
    last_id = after
    next_auth_check = time.monotonic() + REAUTH_INTERVAL_S
    with broker.subscribe(str(project_id)) as wake:
        while True:
            wake.clear()  # clear before reading so a notify during the fetch is not lost
            rows = await _fetch(
                sessions,
                user_id=principal.user_id,
                org_id=org_id,
                project_id=project_id,
                after=last_id,
                prefixes=prefixes,
                run_id=run_id,
            )
            for row in rows:
                yield format_event(row, project_id)
                last_id = row.id
            if len(rows) == BACKFILL_PAGE:
                continue  # more backlog; do not wait
            if time.monotonic() >= next_auth_check:
                if not await _still_allowed(sessions, credential, policy, project_id):
                    yield _reset("access_revoked")
                    return
                next_auth_check = time.monotonic() + REAUTH_INTERVAL_S
            timeout = KEEPALIVE_S if broker.connected else POLL_WITHOUT_LISTENER_S
            try:
                await asyncio.wait_for(wake.wait(), timeout=timeout)
            except TimeoutError:
                if await request.is_disconnected():
                    return
                if broker.connected:
                    yield ": keep-alive\n\n"


@router.get(
    "/projects/{project_id}/events",
    response_class=StreamingResponse,
    responses={200: {"content": {"text/event-stream": {}}, "description": "Event stream"}},
)
async def project_events(
    project_id: UUID,
    request: Request,
    db: DbDep,
    settings: SettingsDep,
    policy: PolicyDep,
    principal: PrincipalDep,
    after: Annotated[int | None, Query(ge=0)] = None,
    types: Annotated[str | None, Query(max_length=500)] = None,
    run_id: UUID | None = None,
    last_event_id: Annotated[str | None, Header()] = None,
) -> StreamingResponse:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await projects.load_access(db, user_id=principal.user_id, project_id=project_id)
    start = after if after is not None else 0
    if last_event_id is not None and last_event_id.strip().isdigit():
        start = int(last_event_id.strip())
    prefixes = [p.strip() for p in types.split(",") if p.strip()] if types else None

    streams: dict[UUID, int] = request.app.state.sse_streams
    if streams.get(principal.user_id, 0) >= MAX_STREAMS_PER_USER:
        raise problem(
            ProblemCode.RATE_LIMITED,
            429,
            "Too many open event streams",
            headers={"Retry-After": "5"},
        )

    credential = (
        StreamCredential("token", bearer_credential(request) or "", request_meta(request).ip)
        if principal.grant is not None
        else StreamCredential("session", request.cookies.get(cookie_names(settings)[0], ""))
    )

    async def body() -> AsyncIterator[str]:
        streams[principal.user_id] = streams.get(principal.user_id, 0) + 1
        try:
            async for chunk in event_stream(
                request=request,
                sessions=request.app.state.sessionmaker,
                broker=request.app.state.event_broker,
                principal=principal,
                credential=credential,
                policy=policy,
                org_id=access.project.organization_id,
                project_id=project_id,
                after=start,
                prefixes=prefixes,
                run_id=run_id,
            ):
                yield chunk
        finally:
            with contextlib.suppress(KeyError):
                streams[principal.user_id] -= 1
                if streams[principal.user_id] <= 0:
                    del streams[principal.user_id]

    return StreamingResponse(
        body(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
