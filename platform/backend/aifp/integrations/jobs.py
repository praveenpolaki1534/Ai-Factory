"""Project-management integrations, the worker side (17 §6, FR-EXT-12..14; E5).

Only the worker unseals a connection's token (05 §2: through ``aifp_system``, filtered by the
job's organization) and calls the provider (:mod:`aifp.integrations.providers`).

- ``integration_check``: who the token belongs to and what it can reach; the connection becomes
  ``connected`` or ``failed`` with the reason.
- ``integration_pull``: the bound resource's workflow states (and, the first time, a guessed
  state mapping) and its items. Each item is scanned for prompt injection (pulled text is
  untrusted, 09): a critical finding holds it, with no requirement. Every other item is one
  requirement (a user story for a story, else a functional requirement) with its acceptance
  criteria, found again by ``(project, connection, external id)`` so pulling again never
  duplicates; a changed item updates its requirement. One history row per pull.
- ``integration_status``: when a feature run built from pulled items starts, completes or
  fails, each item moves to the mapped state (in progress, in review) and gets a comment linking
  the run. Each update is one provider call and one history row; a retry skips what succeeded.
"""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.db import tenant_transaction
from aifp.core.ids import uuid7
from aifp.core.netguard import system_resolver
from aifp.core.provider_http import ProviderError
from aifp.core.sealing import KeyRing, UnsealError
from aifp.events.service import emit
from aifp.integrations import providers
from aifp.integrations.providers import Credential, Item, ItemRef, State
from aifp.integrations.service import CHECK_JOB, PULL_JOB, STATUS_JOB, token_aad
from aifp.jobs.queue import Job
from aifp.jobs.worker import Handler, JobContext, PermanentJobError
from aifp.requirements import service as requirements
from aifp.security.injection_scan import scan_text

log = structlog.get_logger(__name__)

EVENT_STATES = {"started": "in_progress", "completed": "in_review"}
COMMENTS = {
    "started": "AI Factory started building {key} in run #{run}:",
    "completed": "AI Factory finished run #{run} for {key}. The change report and the result are "
    "on the run's page, where the change can be pushed to a branch:",
    "failed": "AI Factory's run #{run} stopped before finishing {key}. Details:",
}


def _org(job: Job) -> UUID:
    if job.organization_id is None:
        msg = f"{job.job_type} jobs are organization-scoped"
        raise PermanentJobError(msg)
    return job.organization_id


def _last(job: Job) -> bool:
    return job.attempts + 1 >= job.max_attempts


async def _credential(ctx: JobContext, org: UUID, connection_id: UUID) -> Credential | str:
    """The connection's credential, or why it cannot be read."""
    keyring: KeyRing | None = ctx.services.get("keyring")
    if keyring is None or ctx.system_sessions is None:
        return "this worker cannot read sealed tokens (no key ring)"
    async with ctx.system_sessions() as session:
        row = (
            await session.execute(
                text(
                    "SELECT provider, base_url, username, token_ciphertext, token_nonce, "
                    "token_wrapped_dek, token_kek_id FROM integration_connections "
                    "WHERE id = :id AND organization_id = :o"
                ),
                {"id": connection_id, "o": org},
            )
        ).one_or_none()
    if row is None:
        return "the connection is gone"
    try:
        token = keyring.unseal(
            ciphertext=bytes(row.token_ciphertext),
            nonce=bytes(row.token_nonce),
            wrapped_dek=bytes(row.token_wrapped_dek),
            kek_id=int(row.token_kek_id),
            associated_data=token_aad(org, connection_id),
        )
    except (UnsealError, ValueError):
        return "the token could not be read; connect again"
    return Credential(row.provider, row.base_url, row.username, token)


def _client(ctx: JobContext, credential: Credential) -> providers.Client:
    return providers.client_for(
        credential,
        transport=ctx.services.get("integration_transport"),
        resolver=ctx.services.get("integration_resolver") or system_resolver,
    )


# --- check ----------------------------------------------------------------------------------


async def integration_check(job: Job, ctx: JobContext) -> None:
    org = _org(job)
    connection_id = UUID(str(job.payload["connection_id"]))

    async def finish(changes: dict[str, Any]) -> None:
        async with ctx.app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
            await s.execute(
                text(
                    "UPDATE integration_connections SET status = :status, error = :error, "
                    "account = COALESCE(CAST(:account AS jsonb), account), "
                    "resources = COALESCE(CAST(:resources AS jsonb), resources), "
                    "checked_at = now() WHERE id = :id"
                ),
                {"id": connection_id, "status": changes["status"],
                 "error": changes.get("error"), "account": changes.get("account"),
                 "resources": changes.get("resources")},
            )  # fmt: skip
        log.info("integration.checked", connection_id=str(connection_id), **{
            "status": changes["status"]})  # fmt: skip

    credential = await _credential(ctx, org, connection_id)
    if isinstance(credential, str):
        await finish({"status": "failed", "error": credential})
        return
    client = _client(ctx, credential)
    try:
        account = await client.account()
        resources = await client.resources()
    except ProviderError as exc:
        if exc.retryable and not _last(job):
            raise
        await finish({"status": "failed", "error": exc.message[:500]})
        return
    await finish(
        {
            "status": "connected",
            "account": json.dumps({"id": account.id, "name": account.name}),
            "resources": json.dumps([r.as_json() for r in resources]),
        }
    )


# --- pull -----------------------------------------------------------------------------------


async def _event(
    session: AsyncSession,
    *,
    org: UUID,
    project_id: UUID,
    connection_id: UUID | None,
    action: str,
    outcome: str,
    item_id: UUID | None = None,
    run_id: UUID | None = None,
    state: str | None = None,
    detail: dict[str, Any] | None = None,
    error: str | None = None,
    user_id: UUID | None = None,
) -> None:
    await session.execute(
        text(
            "INSERT INTO integration_sync_events (id, organization_id, project_id, connection_id, "
            "action, outcome, external_item_id, run_id, state, detail, error, created_by) VALUES "
            "(:id, :o, :p, :c, :action, :outcome, :item, :run, :state, CAST(:detail AS jsonb), "
            ":error, :by)"
        ),
        {"id": uuid7(), "o": org, "p": project_id, "c": connection_id, "action": action,
         "outcome": outcome, "item": item_id, "run": run_id, "state": state,
         "detail": json.dumps(detail or {}), "error": (error or None) and error[:500],
         "by": user_id},
    )  # fmt: skip


def _requirement_text(provider: str, item: Item) -> str:
    origin = f"From {providers.LABELS[provider]} {item.key}" + (f": {item.url}" if item.url else "")
    body = item.description.strip()
    return (f"{body}\n\n{origin}" if body else origin)[:20_000]


async def _criteria(
    session: AsyncSession, org: UUID, project_id: UUID, requirement_id: UUID, items: list[str]
) -> int:
    rows = await session.execute(
        text("SELECT lower(title) FROM project_requirements WHERE parent_id = :r"),
        {"r": requirement_id},
    )
    have = {r[0] for r in rows}
    added = 0
    for criterion in items:
        if criterion.lower() in have:
            continue
        await requirements.create(
            session,
            organization_id=org,
            project_id=project_id,
            kind="acceptance_criterion",
            title=criterion[:300],
            description=criterion,
            parent_id=requirement_id,
            created_by="system",
        )
        have.add(criterion.lower())
        added += 1
    return added


async def _store(
    session: AsyncSession,
    *,
    org: UUID,
    project_id: UUID,
    connection_id: UUID,
    provider: str,
    item: Item,
) -> str:
    """Upsert one pulled item and its requirement; returns created, updated, unchanged or held."""
    scanned = scan_text("\n".join([item.title, item.description, *item.criteria]))
    held = scanned.verdict == "critical"
    scan = {"verdict": scanned.verdict, "findings": [f.as_json() for f in scanned.findings][:10]}
    previous = (
        await session.execute(
            text(
                "SELECT id, revision, requirement_id FROM external_items WHERE project_id = :p "
                "AND connection_id = :c AND external_id = :x"
            ),
            {"p": project_id, "c": connection_id, "x": item.external_id},
        )
    ).one_or_none()
    row = (
        await session.execute(
            text(
                "INSERT INTO external_items (id, organization_id, project_id, connection_id, "
                "external_id, item_key, url, item_type, title, status, parent_external_id, "
                "revision, extra, quarantined, scan) VALUES (:id, :o, :p, :c, :x, :key, :url, "
                ":type, :title, :status, :parent, :rev, CAST(:extra AS jsonb), :held, "
                "CAST(:scan AS jsonb)) ON CONFLICT (project_id, connection_id, external_id) DO "
                "UPDATE SET item_key = EXCLUDED.item_key, url = EXCLUDED.url, "
                "item_type = EXCLUDED.item_type, title = EXCLUDED.title, "
                "status = EXCLUDED.status, parent_external_id = EXCLUDED.parent_external_id, "
                "revision = EXCLUDED.revision, extra = EXCLUDED.extra, "
                "quarantined = EXCLUDED.quarantined, scan = EXCLUDED.scan "
                "RETURNING id, requirement_id"
            ),
            {
                "id": uuid7(),
                "o": org,
                "p": project_id,
                "c": connection_id,
                "x": item.external_id,
                "key": item.key[:200],
                "url": item.url,
                "type": item.item_type,
                "title": item.title,
                "status": item.status,
                "parent": item.parent_external_id,
                "rev": item.revision,
                "extra": json.dumps(item.extra),
                "held": held,
                "scan": json.dumps(scan),
            },
        )
    ).one()
    if held:
        return "held"
    description = _requirement_text(provider, item)
    if row.requirement_id is None:
        created = await requirements.create(
            session,
            organization_id=org,
            project_id=project_id,
            kind="user_story" if item.item_type == "story" else "functional",
            title=item.title,
            description=description,
            created_by="system",
            source_refs=[
                {"type": "external_item", "provider": provider, "key": item.key, "url": item.url}
            ],
        )
        await session.execute(
            text("UPDATE external_items SET requirement_id = :r WHERE id = :id"),
            {"r": created.id, "id": row.id},
        )
        await _criteria(session, org, project_id, created.id, item.criteria)
        return "created"
    if previous is not None and previous.revision == item.revision:
        return "unchanged"
    changed = await session.execute(
        text(
            "UPDATE project_requirements SET title = :t, description = :d, version = version + 1 "
            "WHERE id = :r AND (title <> :t OR description <> :d) RETURNING id"
        ),
        {"t": item.title, "d": description, "r": row.requirement_id},
    )
    added = await _criteria(session, org, project_id, row.requirement_id, item.criteria)
    return "updated" if changed.one_or_none() is not None or added else "unchanged"


async def integration_pull(job: Job, ctx: JobContext) -> None:
    org = _org(job)
    project_id = UUID(str(job.payload["project_id"]))
    binding_id = UUID(str(job.payload["binding_id"]))
    requested_by = job.payload.get("requested_by")
    user_id = UUID(str(requested_by)) if requested_by else None
    async with ctx.app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
        binding = (
            await s.execute(
                text(
                    "SELECT b.connection_id, b.resource_id, b.status_map, c.provider "
                    "FROM integration_bindings b JOIN integration_connections c "
                    "ON c.id = b.connection_id WHERE b.id = :b AND b.project_id = :p"
                ),
                {"b": binding_id, "p": project_id},
            )
        ).one_or_none()
    if binding is None:
        return  # unbound since it was queued

    async def failed(reason: str) -> None:
        async with ctx.app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
            await _event(
                s,
                org=org,
                project_id=project_id,
                connection_id=binding.connection_id,
                action="pull",
                outcome="failed",
                error=reason,
                user_id=user_id,
            )
            await emit(s, organization_id=org, project_id=project_id,
                       type="project.integration_pulled", data={"outcome": "failed"})  # fmt: skip

    credential = await _credential(ctx, org, binding.connection_id)
    if isinstance(credential, str):
        await failed(credential)
        return
    client = _client(ctx, credential)
    try:
        states = await client.states(binding.resource_id)
        items = await client.items(binding.resource_id)
    except ProviderError as exc:
        if exc.retryable and not _last(job):
            raise
        await failed(exc.message)
        return
    counts = {"created": 0, "updated": 0, "unchanged": 0, "held": 0}
    async with ctx.app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
        mapping = dict(binding.status_map or {})
        known = {st.id for st in states}
        if not mapping or any(v and v not in known for v in mapping.values()):
            mapping = providers.default_status_map(states)
        await s.execute(
            text(
                "UPDATE integration_bindings SET states = CAST(:states AS jsonb), "
                "status_map = CAST(:map AS jsonb), last_pulled_at = now() WHERE id = :b"
            ),
            {"states": json.dumps([st.as_json() for st in states]), "map": json.dumps(mapping),
             "b": binding_id},
        )  # fmt: skip
        for item in items:
            outcome = await _store(
                s, org=org, project_id=project_id, connection_id=binding.connection_id,
                provider=binding.provider, item=item,
            )  # fmt: skip
            counts[outcome] += 1
        await _event(s, org=org, project_id=project_id, connection_id=binding.connection_id,
                     action="pull", outcome="ok", detail={**counts, "items": len(items),
                                                           "states": len(states)},
                     user_id=user_id)  # fmt: skip
        await emit(s, organization_id=org, project_id=project_id,
                   type="project.integration_pulled", data={"outcome": "ok", **counts})  # fmt: skip
    log.info("integration.pulled", project_id=str(project_id), **counts)


# --- status ---------------------------------------------------------------------------------


async def _done(
    session: AsyncSession, run_id: UUID, item_id: UUID, action: str, state: str
) -> bool:
    found = await session.scalar(
        text(
            "SELECT 1 FROM integration_sync_events WHERE run_id = :r AND external_item_id = :i "
            "AND action = :a AND state = :s AND outcome = 'ok' LIMIT 1"
        ),
        {"r": run_id, "i": item_id, "a": action, "s": state},
    )
    return found is not None


async def integration_status(job: Job, ctx: JobContext) -> None:
    org = _org(job)
    run_id = UUID(str(job.payload["run_id"]))
    event = str(job.payload["event"])
    settings = ctx.services.get("settings")
    base_url = str(getattr(settings, "app_base_url", "") or "http://localhost:5173").rstrip("/")
    async with ctx.app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
        run = (
            await s.execute(
                text("SELECT project_id, run_no, params FROM execution_runs WHERE id = :r"),
                {"r": run_id},
            )
        ).one_or_none()
        if run is None:
            return
        wanted = [str(i.get("id")) for i in (run.params or {}).get("external_items") or []]
        binding = (
            await s.execute(
                text(
                    "SELECT connection_id, resource_id, states, status_map FROM "
                    "integration_bindings WHERE project_id = :p"
                ),
                {"p": run.project_id},
            )
        ).one_or_none()
        if not wanted or binding is None:
            return
        rows = (
            await s.execute(
                text(
                    "SELECT id, external_id, item_key, extra FROM external_items WHERE "
                    "project_id = :p AND connection_id = :c AND id = ANY(CAST(:ids AS uuid[]))"
                ),
                {"p": run.project_id, "c": binding.connection_id, "ids": wanted},
            )
        ).all()
    if not rows:
        return
    platform_state = EVENT_STATES.get(event)
    target_id = (binding.status_map or {}).get(platform_state) if platform_state else None
    target = next(
        (State.of(st) for st in binding.states or [] if str(st.get("id")) == str(target_id)), None
    )
    link = f"{base_url}/projects/{run.project_id}/office"
    credential = await _credential(ctx, org, binding.connection_id)
    client = None if isinstance(credential, str) else _client(ctx, credential)

    async def record(row: Any, action: str, state: str, error: str | None) -> None:
        async with ctx.app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
            await _event(s, org=org, project_id=run.project_id,
                         connection_id=binding.connection_id, action=action,
                         outcome="failed" if error else "ok", item_id=row.id, run_id=run_id,
                         state=state, error=error,
                         detail={"event": event, "run_no": run.run_no})  # fmt: skip
            if not error:
                await s.execute(
                    text(
                        "UPDATE external_items SET last_run_id = :r, "
                        "status = COALESCE(:status, status) WHERE id = :id"
                    ),
                    {"r": run_id, "status": target.name if action == "transition" and target
                     else None, "id": row.id},
                )  # fmt: skip

    for row in rows:
        ref = ItemRef(row.external_id, row.item_key, dict(row.extra or {}))
        steps: list[tuple[str, str]] = []
        if target is not None:
            steps.append(("transition", target.id))
        steps.append(("comment", event))
        for action, state in steps:
            async with ctx.app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
                if await _done(s, run_id, row.id, action, state):
                    continue
            if client is None:
                await record(row, action, state, str(credential))
                continue
            try:
                if action == "transition" and target is not None:
                    await client.transition(binding.resource_id, ref, target)
                else:
                    text_ = COMMENTS.get(event, COMMENTS["failed"]).format(
                        key=row.item_key, run=run.run_no
                    )
                    await client.comment(binding.resource_id, ref, text_, link)
            except ProviderError as exc:
                if exc.retryable and not _last(job):
                    raise  # what succeeded is recorded and skipped on the retry
                await record(row, action, state, exc.message)
                continue
            await record(row, action, state, None)
    log.info("integration.status_sent", run_id=str(run_id), run_event=event, items=len(rows))


HANDLERS: dict[str, Handler] = {
    CHECK_JOB: integration_check,
    PULL_JOB: integration_pull,
    STATUS_JOB: integration_status,
}
