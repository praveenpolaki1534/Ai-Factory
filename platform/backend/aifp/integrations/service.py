"""Project-management integrations, the api side (17 §6, FR-EXT-12..14; E5).

The api never calls a provider and cannot read a token back once sealed: it validates what a
person gives, seals the token (05 §1.1, 09 SC-14) and queues worker jobs
(:mod:`aifp.integrations.jobs`) that do the provider calls.

- **Connections** (``org:manage_settings`` to add, check or remove; ``org:view`` to list): the
  provider, its URL where it has one (a Jira site, an Azure DevOps organization), the user name
  where it needs one (the Jira account's e-mail, the Trello API key) and the token. A new
  connection is ``checking`` until the worker has read the account and what it can reach.
- **A project's binding** (``project:manage_sources`` to bind, unbind, map states and pull;
  ``project:view`` to read): one resource of a connected connection, the provider's workflow
  states and the mapping of the platform's four states onto them.
- **Items** pulled into the project, each one a requirement, and the **history** of every pull
  and every status update or comment sent back.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.errors import ProblemCode, conflict, field_error, not_found, problem
from aifp.core.ids import uuid7
from aifp.core.sealing import Sealer, aad
from aifp.iam import audit
from aifp.iam.audit import RequestMeta
from aifp.iam.policy import OrgPermission, ProjectPermission
from aifp.iam.service import require_org
from aifp.integrations import providers
from aifp.jobs.queue import enqueue
from aifp.projects.service import ProjectAccess, require

CHECK_JOB = "integration_check"
PULL_JOB = "integration_pull"
STATUS_JOB = "integration_status"
QUEUE = "ingestion"
TOKEN_PURPOSE = "integration_token"  # noqa: S105 - the sealing purpose label, not a secret
MAX_FEATURE_ITEMS = 20


def token_aad(org_id: UUID, connection_id: UUID) -> bytes:
    return aad(
        organization_id=org_id,
        table="integration_connections",
        record_id=connection_id,
        purpose=TOKEN_PURPOSE,
    )


@dataclass(frozen=True, slots=True)
class Connection:
    id: UUID
    provider: str
    name: str
    base_url: str | None
    username: str | None
    status: str
    error: str | None
    account: dict[str, Any]
    resources: list[dict[str, Any]]
    token_fingerprint: str
    created_by: UUID | None
    created_at: datetime
    checked_at: datetime | None


_CONNECTION = (
    "id, provider, name, base_url, username, status, error, account, resources, "
    "token_fingerprint, created_by, created_at, checked_at"
)


def _connection(row: Any) -> Connection:
    return Connection(*row)


async def list_connections(
    session: AsyncSession, *, user_id: UUID, org_id: UUID
) -> list[Connection]:
    await require_org(session, user_id, org_id, OrgPermission.VIEW)
    rows = await session.execute(
        text(
            f"SELECT {_CONNECTION} FROM integration_connections "  # noqa: S608 - fixed columns
            "WHERE organization_id = :o ORDER BY created_at"
        ),
        {"o": org_id},
    )
    return [_connection(r) for r in rows]


async def get_connection(session: AsyncSession, connection_id: UUID) -> Connection:
    row = (
        await session.execute(
            text(
                f"SELECT {_CONNECTION} FROM integration_connections "  # noqa: S608
                "WHERE id = :id"
            ),
            {"id": connection_id},
        )
    ).one_or_none()
    if row is None:
        raise not_found()
    return _connection(row)


async def create_connection(
    session: AsyncSession,
    *,
    user_id: UUID,
    org_id: UUID,
    provider: str,
    name: str | None,
    base_url: str | None,
    username: str | None,
    token: str,
    sealer: Sealer | None,
    meta: RequestMeta,
) -> Connection:
    """Store a sealed connection and queue its check."""
    await require_org(session, user_id, org_id, OrgPermission.MANAGE_SETTINGS)
    if provider not in providers.PROVIDERS:
        raise field_error("provider", "Unknown provider", "invalid_value")
    try:
        url = providers.normalize_base_url(provider, base_url)
    except ValueError as exc:
        raise field_error("base_url", str(exc), "invalid_value") from exc
    user = (username or "").strip() or None
    if provider in providers.NEEDS_USERNAME and not user:
        raise field_error("username", f"Give {providers.NEEDS_USERNAME[provider]}", "missing")
    if not token.strip():
        raise field_error("token", "A token is needed", "missing")
    if sealer is None:
        raise problem(
            ProblemCode.VALIDATION_FAILED,
            422,
            "Integrations need credential sealing, which this platform has not configured "
            "(AIFP_MASTER_PUBLIC_KEY)",
        )
    connection_id = uuid7()
    sealed = sealer.seal(token.strip(), token_aad(org_id, connection_id))
    label = (name or "").strip() or providers.LABELS[provider]
    await session.execute(
        text(
            "INSERT INTO integration_connections (id, organization_id, provider, name, base_url, "
            "username, status, token_ciphertext, token_nonce, token_wrapped_dek, token_kek_id, "
            "token_fingerprint, created_by) VALUES (:id, :o, :provider, :name, :url, :user, "
            "'checking', :ct, :nonce, :dek, :kek, :fp, :by)"
        ),
        {
            "id": connection_id,
            "o": org_id,
            "provider": provider,
            "name": label[:100],
            "url": url if provider not in providers.FIXED_URLS else None,
            "user": user,
            "ct": sealed.ciphertext,
            "nonce": sealed.nonce,
            "dek": sealed.wrapped_dek,
            "kek": sealed.kek_id,
            "fp": sealed.fingerprint,
            "by": user_id,
        },
    )
    await _queue_check(session, org_id, connection_id)
    await audit.record(
        session,
        action="integration.connected",
        meta=meta,
        actor_id=user_id,
        organization_id=org_id,
        target_type="integration_connection",
        target_id=connection_id,
        # The provider and where, never the token.
        details={"provider": provider, "base_url": url, "name": label},
    )
    return await get_connection(session, connection_id)


async def _queue_check(session: AsyncSession, org_id: UUID, connection_id: UUID) -> None:
    await enqueue(
        session,
        job_type=CHECK_JOB,
        payload={"connection_id": str(connection_id)},
        organization_id=org_id,
        queue=QUEUE,
        dedupe_key=f"integration-check:{connection_id}",
        max_attempts=3,
    )


async def recheck(
    session: AsyncSession, *, user_id: UUID, org_id: UUID, connection_id: UUID, meta: RequestMeta
) -> Connection:
    """Check the token again and refresh what it can reach."""
    await require_org(session, user_id, org_id, OrgPermission.MANAGE_SETTINGS)
    await get_connection(session, connection_id)
    await session.execute(
        text("UPDATE integration_connections SET status = 'checking', error = NULL WHERE id = :id"),
        {"id": connection_id},
    )
    await _queue_check(session, org_id, connection_id)
    await audit.record(
        session,
        action="integration.checked",
        meta=meta,
        actor_id=user_id,
        organization_id=org_id,
        target_type="integration_connection",
        target_id=connection_id,
    )
    return await get_connection(session, connection_id)


async def delete_connection(
    session: AsyncSession, *, user_id: UUID, org_id: UUID, connection_id: UUID, meta: RequestMeta
) -> None:
    """Remove a connection with its sealed token; projects bound to it are unbound, and their
    pulled requirements stay."""
    await require_org(session, user_id, org_id, OrgPermission.MANAGE_SETTINGS)
    connection = await get_connection(session, connection_id)
    await session.execute(
        text("DELETE FROM integration_connections WHERE id = :id"), {"id": connection_id}
    )
    await audit.record(
        session,
        action="integration.removed",
        meta=meta,
        actor_id=user_id,
        organization_id=org_id,
        target_type="integration_connection",
        target_id=connection_id,
        details={"provider": connection.provider, "name": connection.name},
    )


# --- a project's binding --------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Binding:
    id: UUID
    connection_id: UUID
    provider: str
    connection_name: str
    connection_status: str
    resource_id: str
    resource_name: str
    states: list[dict[str, Any]]
    status_map: dict[str, str | None]
    last_pulled_at: datetime | None
    items: int
    created_at: datetime


async def get_binding(session: AsyncSession, project_id: UUID) -> Binding | None:
    row = (
        await session.execute(
            text(
                "SELECT b.id, b.connection_id, c.provider, c.name, c.status, b.resource_id, "
                "b.resource_name, b.states, b.status_map, b.last_pulled_at, "
                "(SELECT count(*) FROM external_items e WHERE e.project_id = b.project_id "
                "AND e.connection_id = b.connection_id), b.created_at "
                "FROM integration_bindings b JOIN integration_connections c "
                "ON c.id = b.connection_id WHERE b.project_id = :p"
            ),
            {"p": project_id},
        )
    ).one_or_none()
    return Binding(*row) if row else None


def _valid_map(status_map: dict[str, str | None], states: list[dict[str, Any]]) -> dict[str, Any]:
    known = {str(s.get("id")) for s in states}
    clean: dict[str, str | None] = {}
    for key, value in status_map.items():
        if key not in providers.PLATFORM_STATES:
            raise field_error("status_map", f"Unknown platform state {key!r}", "invalid_value")
        if value is not None and str(value) not in known:
            raise field_error(
                "status_map", f"{value!r} is not one of the provider's states", "invalid_value"
            )
        clean[key] = None if value is None else str(value)
    return clean


async def bind(
    session: AsyncSession,
    access: ProjectAccess,
    *,
    connection_id: UUID,
    resource_id: str,
    status_map: dict[str, str | None] | None,
    user_id: UUID,
    meta: RequestMeta,
) -> Binding:
    """Bind the project to a resource (or change its state mapping); a new resource is pulled."""
    require(access, ProjectPermission.MANAGE_SOURCES)
    project = access.project
    connection = await get_connection(session, connection_id)
    if connection.status != "connected":
        raise conflict(
            "The connection is not connected yet (still being checked, or its check failed)",
            ProblemCode.INVALID_STATE_TRANSITION,
        )
    resource = next((r for r in connection.resources if str(r.get("id")) == resource_id), None)
    if resource is None:
        raise field_error(
            "resource_id", "Not a project or board this connection can reach", "invalid_value"
        )
    current = await get_binding(session, project.id)
    same = (
        current is not None
        and current.connection_id == connection_id
        and current.resource_id == resource_id
    )
    if same and current is not None:
        if status_map is not None:
            await session.execute(
                text(
                    "UPDATE integration_bindings SET status_map = CAST(:m AS jsonb) WHERE id = :id"
                ),
                {"m": json.dumps(_valid_map(status_map, current.states)), "id": current.id},
            )
    else:
        await session.execute(
            text("DELETE FROM integration_bindings WHERE project_id = :p"), {"p": project.id}
        )
        await session.execute(
            text(
                "INSERT INTO integration_bindings (id, organization_id, project_id, connection_id, "
                "resource_id, resource_name, created_by) VALUES (:id, :o, :p, :c, :r, :n, :by)"
            ),
            {
                "id": uuid7(),
                "o": project.organization_id,
                "p": project.id,
                "c": connection_id,
                "r": resource_id,
                "n": str(resource.get("name") or resource_id)[:300],
                "by": user_id,
            },
        )
        await queue_pull(session, access, user_id=user_id, meta=None)
    await audit.record(
        session,
        action="integration.bound",
        meta=meta,
        actor_id=user_id,
        organization_id=project.organization_id,
        project_id=project.id,
        target_type="integration_connection",
        target_id=connection_id,
        details={"resource_id": resource_id, "status_map": status_map},
    )
    bound = await get_binding(session, project.id)
    assert bound is not None
    return bound


async def unbind(
    session: AsyncSession, access: ProjectAccess, *, user_id: UUID, meta: RequestMeta
) -> None:
    require(access, ProjectPermission.MANAGE_SOURCES)
    deleted = await session.execute(
        text("DELETE FROM integration_bindings WHERE project_id = :p RETURNING connection_id"),
        {"p": access.project.id},
    )
    if deleted.one_or_none() is None:
        raise not_found()
    await audit.record(
        session,
        action="integration.unbound",
        meta=meta,
        actor_id=user_id,
        organization_id=access.project.organization_id,
        project_id=access.project.id,
        target_type="project",
        target_id=access.project.id,
    )


async def queue_pull(
    session: AsyncSession, access: ProjectAccess, *, user_id: UUID, meta: RequestMeta | None
) -> bool:
    """Queue a pull of the bound resource's items; False when one is already queued."""
    require(access, ProjectPermission.MANAGE_SOURCES)
    project = access.project
    binding = await get_binding(session, project.id)
    if binding is None:
        raise conflict(
            "Bind the project to a project or board first", ProblemCode.INVALID_STATE_TRANSITION
        )
    queued = await enqueue(
        session,
        job_type=PULL_JOB,
        payload={"project_id": str(project.id), "binding_id": str(binding.id),
                 "requested_by": str(user_id)},
        organization_id=project.organization_id,
        queue=QUEUE,
        dedupe_key=f"integration-pull:{project.id}",
        max_attempts=3,
    )  # fmt: skip
    if meta is not None:
        await audit.record(
            session,
            action="integration.pull_requested",
            meta=meta,
            actor_id=user_id,
            organization_id=project.organization_id,
            project_id=project.id,
            target_type="integration_connection",
            target_id=binding.connection_id,
        )
    return queued


# --- items and history ----------------------------------------------------------------------


_ITEM = (
    "e.id, e.item_key, e.url, e.item_type, e.title, e.status, e.quarantined, e.scan, "
    "e.requirement_id, r.req_key, e.last_run_id, e.updated_at"
)


async def list_items(session: AsyncSession, project_id: UUID) -> list[dict[str, Any]]:
    rows = await session.execute(
        text(
            f"SELECT {_ITEM} FROM external_items e JOIN integration_bindings b "  # noqa: S608
            "ON b.project_id = e.project_id AND b.connection_id = e.connection_id "
            "LEFT JOIN project_requirements r ON r.id = e.requirement_id "
            "WHERE e.project_id = :p ORDER BY e.updated_at DESC, e.item_key LIMIT 1000"
        ),
        {"p": project_id},
    )
    keys = ("id", "key", "url", "item_type", "title", "status", "quarantined", "scan",
            "requirement_id", "req_key", "last_run_id", "updated_at")  # fmt: skip
    return [dict(zip(keys, row, strict=True)) for row in rows]


async def history(
    session: AsyncSession, project_id: UUID, limit: int = 100
) -> list[dict[str, Any]]:
    rows = await session.execute(
        text(
            "SELECT s.id, s.action, s.outcome, s.external_item_id, e.item_key, s.run_id, s.state, "
            "s.detail, s.error, s.created_at FROM integration_sync_events s "
            "LEFT JOIN external_items e ON e.id = s.external_item_id "
            "WHERE s.project_id = :p ORDER BY s.created_at DESC, s.id DESC LIMIT :n"
        ),
        {"p": project_id, "n": limit},
    )
    keys = ("id", "action", "outcome", "external_item_id", "item_key", "run_id", "state",
            "detail", "error", "created_at")  # fmt: skip
    return [dict(zip(keys, row, strict=True)) for row in rows]


async def items_for_feature(
    session: AsyncSession, project_id: UUID, item_ids: list[UUID]
) -> list[dict[str, Any]]:
    """The pulled items a feature run builds, as stored in its params; each must be pulled
    into this project's binding, held by no scan, and have its requirement."""
    if len(item_ids) > MAX_FEATURE_ITEMS:
        raise field_error(
            "external_item_ids", f"At most {MAX_FEATURE_ITEMS} items per feature", "too_long"
        )
    rows = (
        await session.execute(
            text(
                "SELECT e.id, e.item_key, e.title, e.url, e.item_type, e.requirement_id, "
                "e.quarantined FROM external_items e JOIN integration_bindings b "
                "ON b.project_id = e.project_id AND b.connection_id = e.connection_id "
                "WHERE e.project_id = :p AND e.id = ANY(CAST(:ids AS uuid[]))"
            ),
            {"p": project_id, "ids": [str(i) for i in item_ids]},
        )
    ).all()
    found = {r.id: r for r in rows}
    out: list[dict[str, Any]] = []
    for item_id in dict.fromkeys(item_ids):
        row = found.get(item_id)
        if row is None:
            raise field_error(
                "external_item_ids", f"{item_id} is not an item of this project", "invalid_value"
            )
        if row.quarantined or row.requirement_id is None:
            raise field_error(
                "external_item_ids",
                f"{row.item_key} is held for review (possible prompt injection) "
                "and cannot be built",
                "invalid_value",
            )
        out.append(
            {"id": str(row.id), "key": row.item_key, "title": row.title, "url": row.url,
             "item_type": row.item_type, "requirement_id": str(row.requirement_id)}
        )  # fmt: skip
    return out


async def queue_status(
    session: AsyncSession,
    *,
    organization_id: UUID,
    run_id: UUID,
    event: str,
) -> None:
    """Queue the status update and comment for a run's pulled items (``started``,
    ``completed`` or ``failed``); one job per run and event."""
    await enqueue(
        session,
        job_type=STATUS_JOB,
        payload={"run_id": str(run_id), "event": event},
        organization_id=organization_id,
        queue=QUEUE,
        dedupe_key=f"integration-status:{run_id}:{event}",
        max_attempts=5,
    )
