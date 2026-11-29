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

from aifp.core.errors import (
    ProblemCode,
    ProblemError,
    conflict,
    field_error,
    not_found,
    problem,
)
from aifp.core.ids import uuid7
from aifp.core.sealing import Sealer, aad
from aifp.core.settings import Settings
from aifp.iam import audit
from aifp.iam.audit import RequestMeta
from aifp.iam.policy import OrgPermission, ProjectPermission
from aifp.iam.service import require_org
from aifp.integrations import github_app, oauth, providers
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
    auth_kind: str
    token_expires_at: datetime | None


_CONNECTION = (
    "id, provider, name, base_url, username, status, error, account, resources, "
    "token_fingerprint, created_by, created_at, checked_at, auth_kind, token_expires_at"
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
    allow_private: bool = False,
) -> Connection:
    """Store a sealed connection and queue its check. ``allow_private``: the operator allows
    tools on private addresses (``AIFP_ALLOW_PRIVATE_INTEGRATION_URLS``, E11), and so plain
    http on them; the audit entry says so."""
    await require_org(session, user_id, org_id, OrgPermission.MANAGE_SETTINGS)
    if provider not in providers.PROVIDERS:
        raise field_error("provider", "Unknown provider", "invalid_value")
    if provider in providers.NOT_BINDABLE:
        raise field_error(
            "provider", f"Sign in with {providers.LABELS[provider]} instead", "invalid_value"
        )
    try:
        url = providers.normalize_base_url(provider, base_url, allow_http=allow_private)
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
        details={
            "provider": provider,
            "base_url": url,
            "name": label,
            "private_addresses_allowed": allow_private,
        },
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
    webhook_created_at: datetime | None
    last_webhook_at: datetime | None
    webhook_calls: int
    webhook_registered: bool
    webhook_registered_at: datetime | None
    webhook_error: str | None


async def get_binding(session: AsyncSession, project_id: UUID) -> Binding | None:
    row = (
        await session.execute(
            text(
                "SELECT b.id, b.connection_id, c.provider, c.name, c.status, b.resource_id, "
                "b.resource_name, b.states, b.status_map, b.last_pulled_at, "
                "(SELECT count(*) FROM external_items e WHERE e.project_id = b.project_id "
                "AND e.connection_id = b.connection_id), b.created_at, "
                "b.webhook_created_at, b.last_webhook_at, b.webhook_calls, "
                "b.webhook_remote_id IS NOT NULL, b.webhook_registered_at, b.webhook_error "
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
    if connection.provider in providers.NOT_BINDABLE:
        raise field_error(
            "connection_id",
            f"{providers.LABELS[connection.provider]} is connected for design references, "
            "not work items",
            "invalid_value",
        )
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


# --- signing in with OAuth (E7) -------------------------------------------------------------

OAUTH_JOB = "integration_oauth"
CODE_PURPOSE = "integration_oauth_code"
REFRESH_PURPOSE = "integration_refresh_token"


def code_aad(org_id: UUID, state_id: UUID) -> bytes:
    return aad(
        organization_id=org_id,
        table="integration_oauth_states",
        record_id=state_id,
        purpose=CODE_PURPOSE,
    )


def refresh_aad(org_id: UUID, connection_id: UUID) -> bytes:
    return aad(
        organization_id=org_id,
        table="integration_connections",
        record_id=connection_id,
        purpose=REFRESH_PURPOSE,
    )


def sign_in_options(settings: Settings) -> list[dict[str, Any]]:
    """The tools this platform signs in to, and how: OAuth for the apps it has, Trello's
    authorization page when it has a Trello API key."""
    out: list[dict[str, Any]] = [
        {
            "provider": p,
            "label": providers.LABELS[p],
            "kind": "oauth",
            "base_url": "required" if p == "azure_devops" else "optional" if p == "jira" else None,
            "authorize_url": None,
            "api_key": None,
        }
        for p in oauth.configured(settings)
    ]
    if github_app.configured(settings):
        out.append(
            {
                "provider": "github_projects",
                "label": "GitHub (the AI Factory app)",
                "kind": "github_app",
                "base_url": None,
                "authorize_url": None,
                "api_key": None,
            }
        )
    trello = oauth.trello_authorize_url(settings)
    if trello:
        out.append(
            {
                "provider": "trello",
                "label": providers.LABELS["trello"],
                "kind": "trello",
                "base_url": None,
                "authorize_url": trello,
                "api_key": (settings.trello_api_key or "").strip(),
            }
        )
    return out


async def start_oauth(
    session: AsyncSession,
    *,
    user_id: UUID,
    org_id: UUID,
    provider: str,
    name: str | None,
    base_url: str | None,
    settings: Settings,
    meta: RequestMeta,
) -> tuple[UUID, str]:
    """A sign-in under way: its id and the tool's consent URL to send the person to."""
    await require_org(session, user_id, org_id, OrgPermission.MANAGE_SETTINGS)
    client = oauth.client_id(settings, provider) if provider in oauth.APPS else None
    if client is None:
        raise field_error(
            "provider",
            "This platform has no sign-in app for that tool: use a token",
            "invalid_value",
        )
    url: str | None = None
    if provider == "azure_devops" or (provider == "jira" and (base_url or "").strip()):
        try:
            url = providers.normalize_base_url(provider, base_url)
        except ValueError as exc:
            raise field_error("base_url", str(exc), "invalid_value") from exc
    state_id = uuid7()
    secret, hashed = oauth.new_state()
    verifier = oauth.new_verifier()
    await session.execute(
        text(
            "INSERT INTO integration_oauth_states (id, organization_id, user_id, provider, name, "
            "base_url, state_hash, code_verifier, status, expires_at) VALUES (:id, :o, :u, :p, "
            ":name, :url, :hash, :verifier, 'started', now() + make_interval(secs => :ttl))"
        ),
        {"id": state_id, "o": org_id, "u": user_id, "p": provider,
         "name": (name or "").strip()[:100] or None, "url": url, "hash": hashed,
         "verifier": verifier, "ttl": oauth.STATE_TTL.total_seconds()},
    )  # fmt: skip
    await audit.record(
        session,
        action="integration.sign_in_started",
        meta=meta,
        actor_id=user_id,
        organization_id=org_id,
        target_type="integration_oauth_state",
        target_id=state_id,
        details={"provider": provider, "base_url": url},
    )
    authorize = oauth.authorize_url(
        provider,
        client=client,
        redirect=oauth.redirect_uri(settings),
        state=f"{org_id}.{state_id}.{secret}",
        verifier=verifier,
    )
    return state_id, authorize


async def finish_oauth(
    session: AsyncSession,
    *,
    user_id: UUID,
    state: str,
    code: str | None,
    error: str | None,
    sealer: Sealer | None,
    meta: RequestMeta,
    installation_id: int | None = None,
) -> UUID | None:
    """The tool sent the person back: check the state (theirs, unused, not expired), seal the
    code and queue its exchange. Returns the sign-in's id, or None for a state that is not one."""
    parts = state.split(".")
    if len(parts) != 3:
        return None
    try:
        org_id, state_id = UUID(parts[0]), UUID(parts[1])
        await require_org(session, user_id, org_id, OrgPermission.MANAGE_SETTINGS)
    except (ValueError, ProblemError):
        return None
    row = (
        await session.execute(
            text(
                "SELECT id, kind FROM integration_oauth_states WHERE id = :id AND user_id = :u "
                "AND state_hash = :hash AND status = 'started' AND expires_at > now() FOR UPDATE"
            ),
            {"id": state_id, "u": user_id, "hash": oauth.state_hash(parts[2])},
        )
    ).one_or_none()
    if row is None:
        return None
    if row.kind == "github_app" and not installation_id:
        error = error or "no installation"
    if error or not code:
        await session.execute(
            text(
                "UPDATE integration_oauth_states SET status = 'failed', error = :e WHERE id = :id"
            ),
            {"id": state_id, "e": "The sign-in was cancelled or refused at the tool"},
        )
        return state_id
    if sealer is None:
        await session.execute(
            text(
                "UPDATE integration_oauth_states SET status = 'failed', error = :e WHERE id = :id"
            ),
            {"id": state_id, "e": "This platform has not configured credential sealing"},
        )
        return state_id
    sealed = sealer.seal(code, code_aad(org_id, state_id))
    await session.execute(
        text(
            "UPDATE integration_oauth_states SET status = 'exchanging', code_ciphertext = :ct, "
            "code_nonce = :nonce, code_wrapped_dek = :dek, code_kek_id = :kek, "
            "installation_id = :inst WHERE id = :id"
        ),
        {"id": state_id, "ct": sealed.ciphertext, "nonce": sealed.nonce,
         "dek": sealed.wrapped_dek, "kek": sealed.kek_id, "inst": installation_id},
    )  # fmt: skip
    await enqueue(
        session,
        job_type=OAUTH_JOB,
        payload={"state_id": str(state_id)},
        organization_id=org_id,
        queue=QUEUE,
        dedupe_key=f"integration-oauth:{state_id}",
        max_attempts=3,
    )
    await audit.record(
        session,
        action="integration.sign_in_returned",
        meta=meta,
        actor_id=user_id,
        organization_id=org_id,
        target_type="integration_oauth_state",
        target_id=state_id,
    )
    return state_id


async def oauth_status(
    session: AsyncSession, *, user_id: UUID, org_id: UUID, state_id: UUID
) -> dict[str, Any]:
    await require_org(session, user_id, org_id, OrgPermission.MANAGE_SETTINGS)
    row = (
        await session.execute(
            text(
                "SELECT id, provider, status, error, connection_id, created_at FROM "
                "integration_oauth_states WHERE id = :id"
            ),
            {"id": state_id},
        )
    ).one_or_none()
    if row is None:
        raise not_found()
    return dict(row._mapping)


# --- keeping in sync both ways (E8) ---------------------------------------------------------

EXPORT_JOB = "integration_export"
EXPORTED_KINDS = ("user_story", "functional")
MAX_EXPORT = 20
DUE_PULLS_PER_RUN = 50


async def exportable(session: AsyncSession, project_id: UUID) -> list[dict[str, Any]]:
    """The project's stories and functional requirements the bound tool does not have yet:
    top-level, not rejected or superseded, and not one of its items."""
    rows = await session.execute(
        text(
            "SELECT r.id, r.req_key, r.kind, r.title, (SELECT count(*) FROM project_requirements "
            "c WHERE c.parent_id = r.id) AS criteria FROM project_requirements r "
            "JOIN integration_bindings b ON b.project_id = r.project_id "
            "WHERE r.project_id = :p AND r.parent_id IS NULL AND r.kind = ANY(:kinds) "
            "AND r.req_status NOT IN ('rejected', 'superseded', 'duplicate') "
            "AND NOT EXISTS (SELECT 1 FROM external_items e WHERE e.requirement_id = r.id "
            "AND e.connection_id = b.connection_id) ORDER BY r.req_key LIMIT 200"
        ),
        {"p": project_id, "kinds": list(EXPORTED_KINDS)},
    )
    return [dict(r._mapping) for r in rows]


async def queue_export(
    session: AsyncSession,
    access: ProjectAccess,
    *,
    requirement_ids: list[UUID],
    user_id: UUID,
    meta: RequestMeta,
) -> int:
    """Queue the creation of items in the bound tool for these requirements; returns how many."""
    require(access, ProjectPermission.MANAGE_SOURCES)
    project = access.project
    binding = await get_binding(session, project.id)
    if binding is None:
        raise conflict(
            "Bind the project to a project or board first", ProblemCode.INVALID_STATE_TRANSITION
        )
    if binding.connection_status != "connected":
        raise conflict(
            "The project's connection is not connected", ProblemCode.INVALID_STATE_TRANSITION
        )
    wanted = list(dict.fromkeys(requirement_ids))
    if not wanted or len(wanted) > MAX_EXPORT:
        raise field_error(
            "requirement_ids", f"Send between 1 and {MAX_EXPORT} requirements", "invalid_value"
        )
    allowed = {r["id"] for r in await exportable(session, project.id)}
    refused = [str(i) for i in wanted if i not in allowed]
    if refused:
        raise field_error(
            "requirement_ids",
            "Only this project's stories and functional requirements that the tool does not "
            f"have yet can be sent ({', '.join(refused[:3])})",
            "invalid_value",
        )
    await enqueue(
        session,
        job_type=EXPORT_JOB,
        payload={"project_id": str(project.id), "binding_id": str(binding.id),
                 "requirement_ids": [str(i) for i in wanted], "requested_by": str(user_id)},
        organization_id=project.organization_id,
        queue=QUEUE,
        max_attempts=3,
    )  # fmt: skip
    await audit.record(
        session,
        action="integration.export_requested",
        meta=meta,
        actor_id=user_id,
        organization_id=project.organization_id,
        project_id=project.id,
        target_type="integration_connection",
        target_id=binding.connection_id,
        details={"requirements": len(wanted)},
    )
    return len(wanted)


async def queue_due_pulls(session: AsyncSession, interval_minutes: int) -> int:
    """Pull every bound project whose last pull, successful or not, is older than the interval
    (``aifp_system``; a maintenance task of the worker). A pull already queued is not queued
    again."""
    if interval_minutes <= 0:
        return 0
    rows = await session.execute(
        text(
            "SELECT b.organization_id, b.project_id, b.id FROM integration_bindings b "
            "JOIN integration_connections c ON c.id = b.connection_id "
            "JOIN projects p ON p.id = b.project_id "
            "WHERE c.status = 'connected' AND p.deleted_at IS NULL AND NOT EXISTS ("
            "SELECT 1 FROM integration_sync_events e WHERE e.project_id = b.project_id "
            "AND e.action = 'pull' AND e.created_at > now() - make_interval(mins => :m)) "
            "ORDER BY b.last_pulled_at NULLS FIRST LIMIT :n"
        ),
        {"m": interval_minutes, "n": DUE_PULLS_PER_RUN},
    )
    queued = 0
    for org, project_id, binding_id in rows:
        if await enqueue(
            session,
            job_type=PULL_JOB,
            payload={"project_id": str(project_id), "binding_id": str(binding_id),
                     "requested_by": None},
            organization_id=org,
            queue=QUEUE,
            dedupe_key=f"integration-pull:{project_id}",
            max_attempts=3,
        ):  # fmt: skip
            queued += 1
    return queued


# --- instant updates through webhooks (E9) --------------------------------------------------

WEBHOOK_PATH = "/api/v1/integrations/webhooks"
# A burst of calls (a tool sends one per field changed) is one pull: none is queued within this
# many seconds of the last one.
WEBHOOK_QUIET_S = 30


def webhook_url(settings: Settings, project_id: UUID, secret: str) -> str:
    return f"{settings.app_base_url.rstrip('/')}{WEBHOOK_PATH}/{project_id}/{secret}"


async def create_webhook(
    session: AsyncSession,
    access: ProjectAccess,
    *,
    settings: Settings,
    user_id: UUID,
    meta: RequestMeta,
) -> tuple[str, datetime]:
    """A new webhook URL for the project's binding (replacing any earlier one); the URL is
    returned once, only its secret's hash is kept."""
    require(access, ProjectPermission.MANAGE_SOURCES)
    project = access.project
    binding = await get_binding(session, project.id)
    if binding is None:
        raise conflict(
            "Bind the project to a project or board first", ProblemCode.INVALID_STATE_TRANSITION
        )
    secret, hashed = oauth.new_state()
    created = await session.scalar(
        text(
            "UPDATE integration_bindings SET webhook_token_hash = :h, webhook_created_at = now(), "
            "last_webhook_at = NULL, webhook_calls = 0 WHERE id = :id RETURNING webhook_created_at"
        ),
        {"h": hashed, "id": binding.id},
    )
    await audit.record(
        session,
        action="integration.webhook_created",
        meta=meta,
        actor_id=user_id,
        organization_id=project.organization_id,
        project_id=project.id,
        target_type="integration_connection",
        target_id=binding.connection_id,
    )
    return webhook_url(settings, project.id, secret), created


async def delete_webhook(
    session: AsyncSession, access: ProjectAccess, *, user_id: UUID, meta: RequestMeta
) -> None:
    require(access, ProjectPermission.MANAGE_SOURCES)
    project = access.project
    before = (
        await session.execute(
            text(
                "SELECT id, resource_id, resource_name, webhook_remote_id FROM "
                "integration_bindings WHERE project_id = :p"
            ),
            {"p": project.id},
        )
    ).one_or_none()
    done = await session.execute(
        text(
            "UPDATE integration_bindings SET webhook_token_hash = NULL, webhook_created_at = NULL, "
            "last_webhook_at = NULL, webhook_calls = 0, webhook_remote_id = NULL, "
            "webhook_registered_at = NULL, webhook_error = NULL WHERE project_id = :p "
            "AND (webhook_token_hash IS NOT NULL OR webhook_remote_id IS NOT NULL) "
            "RETURNING connection_id"
        ),
        {"p": project.id},
    )
    row = done.one_or_none()
    if row is None:
        raise not_found()
    if before is not None and before.webhook_remote_id:
        # E12: the webhook the platform registered is removed from the tool too.
        await enqueue(
            session,
            job_type=WEBHOOK_JOB,
            payload={"project_id": str(project.id), "binding_id": str(before.id),
                     "action": "unregister", "remote_id": before.webhook_remote_id,
                     "resource": {"id": before.resource_id, "name": before.resource_name}},
            organization_id=project.organization_id,
            queue=QUEUE,
            max_attempts=3,
        )  # fmt: skip
    await audit.record(
        session,
        action="integration.webhook_removed",
        meta=meta,
        actor_id=user_id,
        organization_id=project.organization_id,
        project_id=project.id,
        target_type="integration_connection",
        target_id=row.connection_id,
    )


async def receive_webhook(
    session: AsyncSession, project_id: UUID, secret: str, *, check_only: bool = False
) -> bool:
    """A tool called the project's webhook URL: queue a pull (none within
    :data:`WEBHOOK_QUIET_S` of the last one). False for a URL that is not the project's.
    ``check_only`` (a tool's ``HEAD`` before it saves the URL): whether it is, nothing more."""
    if check_only:
        known = await session.scalar(
            text(
                "SELECT 1 FROM integration_bindings WHERE project_id = :p "
                "AND webhook_token_hash = :h"
            ),
            {"p": project_id, "h": oauth.state_hash(secret)},
        )
        return known is not None
    row = (
        await session.execute(
            text(
                "UPDATE integration_bindings b SET last_webhook_at = now(), "
                "webhook_calls = b.webhook_calls + 1 FROM integration_connections c "
                "WHERE c.id = b.connection_id AND b.project_id = :p "
                "AND b.webhook_token_hash = :h RETURNING b.id, b.organization_id, c.status"
            ),
            {"p": project_id, "h": oauth.state_hash(secret)},
        )
    ).one_or_none()
    if row is None:
        return False
    if row.status != "connected":
        return True  # heard; the connection must be fixed before anything can be pulled
    recent = await session.scalar(
        text(
            "SELECT 1 FROM integration_sync_events WHERE project_id = :p AND action = 'pull' "
            "AND created_at > now() - make_interval(secs => :quiet) LIMIT 1"
        ),
        {"p": project_id, "quiet": WEBHOOK_QUIET_S},
    )
    if not recent:
        await enqueue(
            session,
            job_type=PULL_JOB,
            payload={"project_id": str(project_id), "binding_id": str(row.id),
                     "requested_by": None},
            organization_id=row.organization_id,
            queue=QUEUE,
            dedupe_key=f"integration-pull:{project_id}",
            max_attempts=3,
        )  # fmt: skip
    return True


# --- webhooks registered in the tool (E12) --------------------------------------------------

WEBHOOK_JOB = "integration_webhook"


async def queue_webhook_registration(
    session: AsyncSession, access: ProjectAccess, *, user_id: UUID, meta: RequestMeta
) -> None:
    """Queue the registration of a new webhook in the bound tool: the worker makes the secret,
    so nobody sees it, and replaces the earlier webhook."""
    require(access, ProjectPermission.MANAGE_SOURCES)
    project = access.project
    binding = await get_binding(session, project.id)
    if binding is None:
        raise conflict(
            "Bind the project to a project or board first", ProblemCode.INVALID_STATE_TRANSITION
        )
    if binding.connection_status != "connected":
        raise conflict(
            "The project's connection is not connected", ProblemCode.INVALID_STATE_TRANSITION
        )
    await session.execute(
        text("UPDATE integration_bindings SET webhook_error = NULL WHERE id = :id"),
        {"id": binding.id},
    )
    await enqueue(
        session,
        job_type=WEBHOOK_JOB,
        payload={"project_id": str(project.id), "binding_id": str(binding.id),
                 "action": "register"},
        organization_id=project.organization_id,
        queue=QUEUE,
        dedupe_key=f"integration-webhook:{project.id}",
        max_attempts=3,
    )  # fmt: skip
    await audit.record(
        session,
        action="integration.webhook_registration_requested",
        meta=meta,
        actor_id=user_id,
        organization_id=project.organization_id,
        project_id=project.id,
        target_type="integration_connection",
        target_id=binding.connection_id,
    )


# --- a rejected requirement, told to the tool (E13) -----------------------------------------

NOTES_JOB = "integration_notes"
REJECTED_STATUSES = ("rejected", "superseded", "duplicate")


async def queue_rejection_notes(
    session: AsyncSession, *, organization_id: UUID, project_id: UUID
) -> None:
    """Queue a comment on each item of the project's tool whose requirement was rejected here
    and that has not been told yet (one job per project at a time)."""
    if await get_binding(session, project_id) is None:
        return
    await enqueue(
        session,
        job_type=NOTES_JOB,
        payload={"project_id": str(project_id)},
        organization_id=organization_id,
        queue=QUEUE,
        dedupe_key=f"integration-notes:{project_id}",
        max_attempts=5,
    )


# --- installing the GitHub App (E14) --------------------------------------------------------


async def start_github_app(
    session: AsyncSession,
    *,
    user_id: UUID,
    org_id: UUID,
    name: str | None,
    settings: Settings,
    meta: RequestMeta,
) -> tuple[UUID, str]:
    """An installation under way: its id and the app's installation page."""
    await require_org(session, user_id, org_id, OrgPermission.MANAGE_SETTINGS)
    if not github_app.configured(settings):
        raise field_error("provider", "This platform has no GitHub App", "invalid_value")
    state_id = uuid7()
    secret, hashed = oauth.new_state()
    await session.execute(
        text(
            "INSERT INTO integration_oauth_states (id, organization_id, user_id, provider, name, "
            "state_hash, code_verifier, status, kind, expires_at) VALUES (:id, :o, :u, "
            "'github_projects', :name, :hash, '-', 'started', 'github_app', "
            "now() + make_interval(secs => :ttl))"
        ),
        {"id": state_id, "o": org_id, "u": user_id, "name": (name or "").strip()[:100] or None,
         "hash": hashed, "ttl": oauth.STATE_TTL.total_seconds()},
    )  # fmt: skip
    await audit.record(
        session,
        action="integration.github_app_install_started",
        meta=meta,
        actor_id=user_id,
        organization_id=org_id,
        target_type="integration_oauth_state",
        target_id=state_id,
    )
    return state_id, github_app.install_url(settings, f"{org_id}.{state_id}.{secret}")
