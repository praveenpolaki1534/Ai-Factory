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
from datetime import UTC, datetime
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
from aifp.integrations import github_app, oauth, providers
from aifp.integrations.providers import Credential, Item, ItemRef, State, Story
from aifp.integrations.service import (
    CHECK_JOB,
    EXPORT_JOB,
    NOTES_JOB,
    OAUTH_JOB,
    PULL_JOB,
    QUEUE,
    REJECTED_STATUSES,
    STATUS_JOB,
    WEBHOOK_JOB,
    code_aad,
    refresh_aad,
    token_aad,
    webhook_url,
)
from aifp.jobs.queue import Job, enqueue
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
    "pushed": "AI Factory pushed run #{run} for {key} to the branch {branch}. The pull request:",
}


def _org(job: Job) -> UUID:
    if job.organization_id is None:
        msg = f"{job.job_type} jobs are organization-scoped"
        raise PermanentJobError(msg)
    return job.organization_id


def _last(job: Job) -> bool:
    return job.attempts + 1 >= job.max_attempts


_CONNECTION_SECRETS = (
    "SELECT provider, base_url, username, auth_kind, api_base_url, token_expires_at, "
    "installation_id, installation_owner, installation_owner_kind, "
    "token_ciphertext, token_nonce, token_wrapped_dek, token_kek_id, refresh_ciphertext, "
    "refresh_nonce, refresh_wrapped_dek, refresh_kek_id FROM integration_connections "
    "WHERE id = :id AND organization_id = :o"
)


def _unseal(keyring: KeyRing, row: Any, prefix: str, associated: bytes) -> str:
    return keyring.unseal(
        ciphertext=bytes(getattr(row, f"{prefix}_ciphertext")),
        nonce=bytes(getattr(row, f"{prefix}_nonce")),
        wrapped_dek=bytes(getattr(row, f"{prefix}_wrapped_dek")),
        kek_id=int(getattr(row, f"{prefix}_kek_id")),
        associated_data=associated,
    )


def _expiring(row: Any) -> bool:
    expires = row.token_expires_at
    soon = expires is not None and expires - datetime.now(UTC) < oauth.REFRESH_MARGIN
    if row.auth_kind == "github_app":
        return soon  # minted again with the app's key (E14)
    return row.auth_kind == "oauth" and soon and row.refresh_kek_id is not None


async def _credential(ctx: JobContext, org: UUID, connection_id: UUID) -> Credential | str:
    """The connection's credential, or why it cannot be read. A signed-in connection whose
    token is about to expire is refreshed first (E7), once even when jobs race: the row is
    locked while its tokens are replaced."""
    keyring: KeyRing | None = ctx.services.get("keyring")
    if keyring is None or ctx.system_sessions is None:
        return "this worker cannot read sealed tokens (no key ring)"
    async with ctx.system_sessions() as session:
        row = (
            await session.execute(text(_CONNECTION_SECRETS), {"id": connection_id, "o": org})
        ).one_or_none()
    if row is None:
        return "the connection is gone"
    if _expiring(row):
        refreshed = await _refresh(ctx, keyring, org, connection_id)
        if isinstance(refreshed, str):
            return refreshed
        row = refreshed
    try:
        token = _unseal(keyring, row, "token", token_aad(org, connection_id))
    except (UnsealError, ValueError):
        return "the token could not be read; connect again"
    return Credential(
        row.provider,
        row.base_url,
        row.username,
        token,
        oauth=row.auth_kind in {"oauth", "github_app"},
        api_base=row.api_base_url,
        app_owner=row.installation_owner,
        app_owner_kind=row.installation_owner_kind,
    )


async def figma_token(ctx: JobContext, org: UUID) -> str | None:
    """The access token of the organization's Figma sign-in (refreshed when about to expire),
    or None when it has none that works. The agents that build screens open a project's Figma
    design references with it (design.view)."""
    if ctx.system_sessions is None:
        return None
    async with ctx.system_sessions() as session:
        connection_id = await session.scalar(
            text(
                "SELECT id FROM integration_connections WHERE organization_id = :o "
                "AND provider = 'figma' AND status = 'connected' "
                "ORDER BY updated_at DESC LIMIT 1"
            ),
            {"o": org},
        )
    if connection_id is None:
        return None
    credential = await _credential(ctx, org, connection_id)
    if isinstance(credential, str):
        log.warning("figma.token_unavailable", organization_id=str(org), reason=credential)
        return None
    return credential.token


async def _refresh(ctx: JobContext, keyring: KeyRing, org: UUID, connection_id: UUID) -> Any:
    """Replace a signed-in connection's tokens with fresh ones; the row as it now is, or why
    not (a revoked sign-in fails the connection: the person signs in again)."""
    assert ctx.system_sessions is not None
    settings = ctx.services.get("settings")
    async with ctx.system_sessions() as session, session.begin():
        row = (
            await session.execute(
                text(_CONNECTION_SECRETS + " FOR UPDATE"), {"id": connection_id, "o": org}
            )
        ).one_or_none()
        if row is None:
            return "the connection is gone"
        if not _expiring(row):
            return row  # another job refreshed it while this one waited
        if row.auth_kind == "github_app":
            return await _remint(ctx, keyring, session, org, connection_id, row)
        client = oauth.client_id(settings, row.provider) if settings else None
        secret = oauth.client_secret(settings, row.provider) if settings else None
        if not client or not secret:
            return f"this worker has no sign-in app for {providers.LABELS[row.provider]}"
        try:
            current = _unseal(keyring, row, "refresh", refresh_aad(org, connection_id))
            tokens = await oauth.refresh(
                row.provider,
                client=client,
                secret=secret,
                refresh_token=current,
                transport=ctx.services.get("integration_transport"),
                resolver=ctx.services.get("integration_resolver") or system_resolver,
            )
        except (UnsealError, ValueError):
            return "the sign-in could not be read; sign in again"
        except oauth.OAuthError as exc:
            if exc.revoked:
                await session.execute(
                    text(
                        "UPDATE integration_connections SET status = 'failed', error = :e "
                        "WHERE id = :id"
                    ),
                    {"id": connection_id, "e": "The sign-in expired or was revoked: sign in again"},
                )
            return exc.message
        sealer = keyring.sealer()
        access = sealer.seal(tokens.access, token_aad(org, connection_id))
        renewed = sealer.seal(tokens.refresh or current, refresh_aad(org, connection_id))
        await session.execute(
            text(
                "UPDATE integration_connections SET token_ciphertext = :ct, token_nonce = :nonce, "
                "token_wrapped_dek = :dek, token_kek_id = :kek, token_fingerprint = :fp, "
                "refresh_ciphertext = :rct, refresh_nonce = :rnonce, refresh_wrapped_dek = :rdek, "
                "refresh_kek_id = :rkek, token_expires_at = :expires WHERE id = :id"
            ),
            {"id": connection_id, "ct": access.ciphertext, "nonce": access.nonce,
             "dek": access.wrapped_dek, "kek": access.kek_id, "fp": access.fingerprint,
             "rct": renewed.ciphertext, "rnonce": renewed.nonce, "rdek": renewed.wrapped_dek,
             "rkek": renewed.kek_id, "expires": tokens.expires_at},
        )  # fmt: skip
        fresh = (
            await session.execute(text(_CONNECTION_SECRETS), {"id": connection_id, "o": org})
        ).one()
    log.info("integration.token_refreshed", connection_id=str(connection_id))
    return fresh


async def _remint(
    ctx: JobContext,
    keyring: KeyRing,
    session: AsyncSession,
    org: UUID,
    connection_id: UUID,
    row: Any,
) -> Any:
    """A GitHub App installation's token, minted again (E14); inside :func:`_refresh`'s lock."""
    settings = ctx.services.get("settings")
    if settings is None:
        return "this worker has no settings"
    try:
        minted = await github_app.mint(
            settings, int(row.installation_id),
            transport=ctx.services.get("integration_transport"),
            resolver=ctx.services.get("integration_resolver") or system_resolver,
        )  # fmt: skip
    except oauth.OAuthError as exc:
        if exc.revoked:
            await session.execute(
                text(
                    "UPDATE integration_connections SET status = 'failed', error = :e "
                    "WHERE id = :id"
                ),
                {"id": connection_id, "e": exc.message[:500]},
            )
        return exc.message
    sealed = keyring.sealer().seal(minted.token, token_aad(org, connection_id))
    await session.execute(
        text(
            "UPDATE integration_connections SET token_ciphertext = :ct, token_nonce = :nonce, "
            "token_wrapped_dek = :dek, token_kek_id = :kek, token_fingerprint = :fp, "
            "token_expires_at = :expires WHERE id = :id"
        ),
        {"id": connection_id, "ct": sealed.ciphertext, "nonce": sealed.nonce,
         "dek": sealed.wrapped_dek, "kek": sealed.kek_id, "fp": sealed.fingerprint,
         "expires": minted.expires_at},
    )  # fmt: skip
    return (await session.execute(text(_CONNECTION_SECRETS), {"id": connection_id, "o": org})).one()


def _client(ctx: JobContext, credential: Credential) -> providers.Client:
    settings = ctx.services.get("settings")
    return providers.client_for(
        credential,
        transport=ctx.services.get("integration_transport"),
        resolver=ctx.services.get("integration_resolver") or system_resolver,
        # A self-hosted tool on the platform's own network: the operator's opt-in (E11).
        allow_private=bool(getattr(settings, "allow_private_integration_urls", False)),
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
    await _renew_webhook(ctx, org, binding_id, client)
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
    branch = str(job.payload.get("branch") or "")
    if event == "pushed":
        # E10: the pull request's link (else the run's page); one comment per pushed branch.
        link = str(job.payload.get("link") or link)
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
        steps.append(("comment", f"pushed:{branch}" if event == "pushed" else event))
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
                        key=row.item_key, run=run.run_no, branch=branch
                    )
                    await client.comment(binding.resource_id, ref, text_, link)
            except ProviderError as exc:
                if exc.retryable and not _last(job):
                    raise  # what succeeded is recorded and skipped on the retry
                await record(row, action, state, exc.message)
                continue
            await record(row, action, state, None)
    log.info("integration.status_sent", run_id=str(run_id), run_event=event, items=len(rows))


# --- signing in (E7) ------------------------------------------------------------------------


async def integration_oauth(job: Job, ctx: JobContext) -> None:
    """Exchange a sign-in's code for tokens, keep them sealed as a new connection, and check it
    like any connection."""
    org = _org(job)
    state_id = UUID(str(job.payload["state_id"]))
    keyring: KeyRing | None = ctx.services.get("keyring")
    settings = ctx.services.get("settings")

    async def finish(status: str, error: str | None, connection_id: UUID | None = None) -> None:
        async with ctx.app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
            await s.execute(
                text(
                    "UPDATE integration_oauth_states SET status = :status, error = :error, "
                    "connection_id = :c, code_ciphertext = NULL, code_nonce = NULL, "
                    "code_wrapped_dek = NULL, code_kek_id = NULL WHERE id = :id"
                ),
                {"id": state_id, "status": status, "error": error, "c": connection_id},
            )

    if keyring is None or ctx.system_sessions is None or settings is None:
        await finish("failed", "This worker cannot read sealed values (no key ring)")
        return
    async with ctx.system_sessions() as session:
        state = (
            await session.execute(
                text(
                    "SELECT provider, name, base_url, user_id, code_verifier, status, kind, "
                    "installation_id, code_ciphertext, code_nonce, code_wrapped_dek, code_kek_id "
                    "FROM integration_oauth_states WHERE id = :id AND organization_id = :o"
                ),
                {"id": state_id, "o": org},
            )
        ).one_or_none()
    if state is None or state.status != "exchanging" or state.code_kek_id is None:
        return  # gone, or done by an earlier delivery
    if state.kind == "github_app":
        await _install_github_app(job, ctx, org, state_id, state, keyring, settings, finish)
        return
    provider = state.provider
    client = oauth.client_id(settings, provider)
    secret = oauth.client_secret(settings, provider)
    if not client or not secret:
        await finish("failed", f"This platform's worker has no sign-in app for "
                               f"{providers.LABELS[provider]}")  # fmt: skip
        return
    transport = ctx.services.get("integration_transport")
    resolver = ctx.services.get("integration_resolver") or system_resolver
    try:
        code = _unseal(keyring, state, "code", code_aad(org, state_id))
        tokens = await oauth.exchange(
            provider, client=client, secret=secret, code=code, verifier=state.code_verifier,
            redirect=oauth.redirect_uri(settings), transport=transport, resolver=resolver,
        )  # fmt: skip
        site, api_base = state.base_url, None
        if provider == "jira":
            site, api_base = await oauth.jira_site(
                tokens.access, state.base_url, transport=transport, resolver=resolver
            )
    except (UnsealError, ValueError):
        await finish("failed", "The sign-in could not be read; sign in again")
        return
    except oauth.OAuthError as exc:
        if exc.retryable and not _last(job):
            raise
        await finish("failed", exc.message[:500])
        return
    connection_id = uuid7()
    sealer = keyring.sealer()
    access = sealer.seal(tokens.access, token_aad(org, connection_id))
    renewal = (
        sealer.seal(tokens.refresh, refresh_aad(org, connection_id)) if tokens.refresh else None
    )
    async with ctx.app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
        await s.execute(
            text(
                "INSERT INTO integration_connections (id, organization_id, provider, name, "
                "base_url, status, auth_kind, api_base_url, token_expires_at, token_ciphertext, "
                "token_nonce, token_wrapped_dek, token_kek_id, token_fingerprint, "
                "refresh_ciphertext, refresh_nonce, refresh_wrapped_dek, refresh_kek_id, "
                "created_by) VALUES (:id, :o, :provider, :name, :url, 'checking', 'oauth', :api, "
                ":expires, :ct, :nonce, :dek, :kek, :fp, :rct, :rnonce, :rdek, :rkek, :by)"
            ),
            {"id": connection_id, "o": org, "provider": provider,
             "name": state.name or providers.LABELS[provider], "url": site, "api": api_base,
             "expires": tokens.expires_at, "ct": access.ciphertext, "nonce": access.nonce,
             "dek": access.wrapped_dek, "kek": access.kek_id, "fp": access.fingerprint,
             "rct": renewal.ciphertext if renewal else None,
             "rnonce": renewal.nonce if renewal else None,
             "rdek": renewal.wrapped_dek if renewal else None,
             "rkek": renewal.kek_id if renewal else None, "by": state.user_id},
        )  # fmt: skip
        await enqueue(
            s,
            job_type=CHECK_JOB,
            payload={"connection_id": str(connection_id)},
            organization_id=org,
            queue=QUEUE,
            dedupe_key=f"integration-check:{connection_id}",
            max_attempts=3,
        )
    await finish("connected", None, connection_id)
    log.info("integration.signed_in", provider=provider, connection_id=str(connection_id))


async def _install_github_app(
    job: Job,
    ctx: JobContext,
    org: UUID,
    state_id: UUID,
    state: Any,
    keyring: KeyRing,
    settings: Any,
    finish: Any,
) -> None:
    """The GitHub App installed (E14): the installation is checked to be the person's, then its
    first token minted and kept sealed as a connection."""
    transport = ctx.services.get("integration_transport")
    resolver = ctx.services.get("integration_resolver") or system_resolver
    try:
        code = _unseal(keyring, state, "code", code_aad(org, state_id))
        await github_app.user_owns(
            settings, code, int(state.installation_id), transport=transport, resolver=resolver
        )
        minted = await github_app.mint(
            settings, int(state.installation_id), transport=transport, resolver=resolver
        )
    except (UnsealError, ValueError):
        await finish("failed", "The installation could not be read; install again")
        return
    except oauth.OAuthError as exc:
        if exc.retryable and not _last(job):
            raise
        await finish("failed", exc.message[:500])
        return
    connection_id = uuid7()
    sealed = keyring.sealer().seal(minted.token, token_aad(org, connection_id))
    async with ctx.app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
        await s.execute(
            text(
                "INSERT INTO integration_connections (id, organization_id, provider, name, "
                "username, status, auth_kind, token_expires_at, token_ciphertext, token_nonce, "
                "token_wrapped_dek, token_kek_id, token_fingerprint, installation_id, "
                "installation_owner, installation_owner_kind, created_by) VALUES (:id, :o, "
                "'github_projects', :name, :owner, 'checking', 'github_app', :expires, :ct, "
                ":nonce, :dek, :kek, :fp, :inst, :owner, :kind, :by)"
            ),
            {"id": connection_id, "o": org,
             "name": state.name or f"GitHub: {minted.owner}", "owner": minted.owner,
             "expires": minted.expires_at, "ct": sealed.ciphertext, "nonce": sealed.nonce,
             "dek": sealed.wrapped_dek, "kek": sealed.kek_id, "fp": sealed.fingerprint,
             "inst": minted.id, "kind": minted.owner_kind, "by": state.user_id},
        )  # fmt: skip
        await enqueue(
            s,
            job_type=CHECK_JOB,
            payload={"connection_id": str(connection_id)},
            organization_id=org,
            queue=QUEUE,
            dedupe_key=f"integration-check:{connection_id}",
            max_attempts=3,
        )
    await finish("connected", None, connection_id)
    log.info("integration.github_app_installed", owner=minted.owner)


# --- items created in the tool (E8) ---------------------------------------------------------


async def integration_export(job: Job, ctx: JobContext) -> None:
    """Create an item in the bound project or board for each requirement, with its acceptance
    criteria, and link it like a pulled item: its status then follows the runs that build it.
    One history row per item; a retry skips the requirements that already have one."""
    org = _org(job)
    project_id = UUID(str(job.payload["project_id"]))
    binding_id = UUID(str(job.payload["binding_id"]))
    wanted = [str(i) for i in job.payload.get("requirement_ids") or []]
    requested_by = job.payload.get("requested_by")
    user_id = UUID(str(requested_by)) if requested_by else None
    async with ctx.app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
        binding = (
            await s.execute(
                text(
                    "SELECT b.connection_id, b.resource_id, b.states, b.status_map, c.provider "
                    "FROM integration_bindings b JOIN integration_connections c "
                    "ON c.id = b.connection_id WHERE b.id = :b AND b.project_id = :p"
                ),
                {"b": binding_id, "p": project_id},
            )
        ).one_or_none()
        if binding is None:
            return  # unbound since it was queued
        rows = (
            await s.execute(
                text(
                    "SELECT id, req_key, title, description FROM project_requirements "
                    "WHERE project_id = :p AND id = ANY(CAST(:ids AS uuid[])) ORDER BY req_key"
                ),
                {"p": project_id, "ids": wanted},
            )
        ).all()
        criteria: dict[Any, list[str]] = {}
        for c in await s.execute(
            text(
                "SELECT parent_id, title FROM project_requirements "
                "WHERE parent_id = ANY(CAST(:ids AS uuid[])) ORDER BY req_key"
            ),
            {"ids": wanted},
        ):
            criteria.setdefault(c.parent_id, []).append(c.title)
    planned_id = (binding.status_map or {}).get("planned")
    planned = next(
        (State.of(st) for st in binding.states or [] if str(st.get("id")) == str(planned_id)), None
    )

    async def record(requirement: Any, outcome: str, error: str | None, item_id: UUID | None,
                     key: str | None) -> None:  # fmt: skip
        async with ctx.app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
            await _event(s, org=org, project_id=project_id, connection_id=binding.connection_id,
                         action="create", outcome=outcome, item_id=item_id, error=error,
                         detail={"requirement": requirement.req_key, "key": key},
                         user_id=user_id)  # fmt: skip

    credential = await _credential(ctx, org, binding.connection_id)
    if isinstance(credential, str):
        for requirement in rows:
            await record(requirement, "failed", credential, None, None)
        return
    client = _client(ctx, credential)
    for requirement in rows:
        async with ctx.app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
            done = await s.scalar(
                text(
                    "SELECT 1 FROM external_items WHERE requirement_id = :r "
                    "AND connection_id = :c LIMIT 1"
                ),
                {"r": requirement.id, "c": binding.connection_id},
            )
        if done:
            continue
        story = Story(
            requirement.req_key,
            requirement.title,
            requirement.description or "",
            criteria.get(requirement.id, []),
        )
        try:
            item = await client.create(binding.resource_id, story, planned)
        except ProviderError as exc:
            if exc.retryable and not _last(job):
                raise  # what was created is linked, and skipped on the retry
            await record(requirement, "failed", exc.message, None, None)
            continue
        async with ctx.app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
            item_id = await s.scalar(
                text(
                    "INSERT INTO external_items (id, organization_id, project_id, connection_id, "
                    "external_id, item_key, url, item_type, title, status, revision, extra, "
                    "scan, requirement_id) VALUES (:id, :o, :p, :c, :x, :key, :url, :type, "
                    ":title, :status, :rev, CAST(:extra AS jsonb), CAST(:scan AS jsonb), :r) "
                    "ON CONFLICT (project_id, connection_id, external_id) DO NOTHING RETURNING id"
                ),
                {"id": uuid7(), "o": org, "p": project_id, "c": binding.connection_id,
                 "x": item.external_id, "key": item.key[:200], "url": item.url,
                 "type": item.item_type, "title": item.title, "status": item.status,
                 "rev": item.revision, "extra": json.dumps(item.extra),
                 "scan": json.dumps({"verdict": "clean", "source": "platform"}),
                 "r": requirement.id},
            )  # fmt: skip
        await record(requirement, "ok", None, item_id, item.key)
    log.info("integration.exported", project_id=str(project_id), requirements=len(rows))


# --- webhooks registered in the tool (E12) --------------------------------------------------

# Jira Cloud's dynamic webhooks lapse after 30 days; they are renewed after this many.
RENEW_AFTER_DAYS = 20


async def integration_webhook(job: Job, ctx: JobContext) -> None:
    """Register the binding's webhook in the tool (a secret the worker makes, its hash kept
    first: Trello calls the URL before it accepts it), or remove one the platform registered."""
    org = _org(job)
    project_id = UUID(str(job.payload["project_id"]))
    binding_id = UUID(str(job.payload["binding_id"]))
    action = str(job.payload.get("action") or "register")
    settings = ctx.services.get("settings")
    async with ctx.app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
        binding = (
            await s.execute(
                text(
                    "SELECT b.connection_id, b.resource_id, b.resource_name, b.webhook_remote_id "
                    "FROM integration_bindings b WHERE b.id = :b AND b.project_id = :p"
                ),
                {"b": binding_id, "p": project_id},
            )
        ).one_or_none()
    if binding is None:
        return

    async def save(changes: str, values: dict[str, Any]) -> None:
        async with ctx.app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
            await s.execute(
                text(f"UPDATE integration_bindings SET {changes} WHERE id = :b"),  # noqa: S608
                {"b": binding_id, **values},
            )

    credential = await _credential(ctx, org, binding.connection_id)
    if isinstance(credential, str):
        if action == "register":
            await save("webhook_error = :e", {"e": credential[:500]})
        return
    client = _client(ctx, credential)
    if action == "unregister":
        resource = job.payload.get("resource") or {}
        try:
            await client.unregister_webhook(
                providers.Resource(str(resource.get("id")), str(resource.get("name") or "")),
                str(job.payload.get("remote_id") or ""),
            )
        except ProviderError as exc:
            if exc.retryable and not _last(job):
                raise
            log.info("integration.webhook_not_removed", error=exc.message)
        return
    resource = providers.Resource(binding.resource_id, binding.resource_name)
    if binding.webhook_remote_id:
        try:
            await client.unregister_webhook(resource, binding.webhook_remote_id)
        except ProviderError as exc:
            log.info("integration.old_webhook_not_removed", error=exc.message)
    secret, hashed = oauth.new_state()
    await save(
        "webhook_token_hash = :h, webhook_created_at = now(), last_webhook_at = NULL, "
        "webhook_calls = 0, webhook_remote_id = NULL, webhook_registered_at = NULL, "
        "webhook_error = NULL",
        {"h": hashed},
    )
    if settings is None:
        await save("webhook_error = :e", {"e": "this worker has no settings"})
        return
    url = webhook_url(settings, project_id, secret)
    try:
        remote = await client.register_webhook(resource, url)
    except ProviderError as exc:
        if exc.retryable and not _last(job):
            raise
        await save(
            "webhook_token_hash = NULL, webhook_created_at = NULL, webhook_error = :e",
            {"e": exc.message[:500]},
        )
        return
    await save(
        "webhook_remote_id = :r, webhook_registered_at = now(), webhook_error = NULL",
        {"r": remote[:500]},
    )
    log.info("integration.webhook_registered", project_id=str(project_id))


async def _renew_webhook(ctx: JobContext, org: UUID, binding_id: UUID, client: Any) -> None:
    """Renew a Jira Cloud dynamic webhook before it lapses (from the pull, E12)."""
    async with ctx.app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
        row = (
            await s.execute(
                text(
                    "SELECT webhook_remote_id FROM integration_bindings WHERE id = :b "
                    "AND webhook_remote_id LIKE 'dynamic:%' AND webhook_registered_at < "
                    "now() - make_interval(days => :d)"
                ),
                {"b": binding_id, "d": RENEW_AFTER_DAYS},
            )
        ).one_or_none()
    renew = getattr(client, "renew_webhook", None)
    if row is None or renew is None:
        return
    try:
        await renew(row.webhook_remote_id)
    except ProviderError as exc:
        log.info("integration.webhook_not_renewed", error=exc.message)
        return
    async with ctx.app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
        await s.execute(
            text("UPDATE integration_bindings SET webhook_registered_at = now() WHERE id = :b"),
            {"b": binding_id},
        )


# --- a rejected requirement, told to the tool (E13) -----------------------------------------


async def integration_notes(job: Job, ctx: JobContext) -> None:
    """Comment on each item whose requirement was rejected, superseded or found a duplicate
    here: it will not be built from this project. Once per item (the history says so); nothing is
    moved, so the tool's own workflow decides what happens to it."""
    org = _org(job)
    project_id = UUID(str(job.payload["project_id"]))
    settings = ctx.services.get("settings")
    base_url = str(getattr(settings, "app_base_url", "") or "http://localhost:5173").rstrip("/")
    async with ctx.app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
        binding = (
            await s.execute(
                text(
                    "SELECT connection_id, resource_id FROM integration_bindings "
                    "WHERE project_id = :p"
                ),
                {"p": project_id},
            )
        ).one_or_none()
        if binding is None:
            return
        rows = (
            await s.execute(
                text(
                    "SELECT e.id, e.external_id, e.item_key, e.extra, r.req_key, r.req_status "
                    "FROM external_items e JOIN project_requirements r ON r.id = e.requirement_id "
                    "WHERE e.project_id = :p AND e.connection_id = :c "
                    "AND r.req_status = ANY(:statuses) AND NOT EXISTS (SELECT 1 FROM "
                    "integration_sync_events v WHERE v.external_item_id = e.id "
                    "AND v.action = 'comment' AND v.state = 'rejected' AND v.outcome = 'ok')"
                ),
                {"p": project_id, "c": binding.connection_id,
                 "statuses": list(REJECTED_STATUSES)},
            )
        ).all()  # fmt: skip
    if not rows:
        return
    credential = await _credential(ctx, org, binding.connection_id)
    if isinstance(credential, str):
        return
    client = _client(ctx, credential)
    link = f"{base_url}/projects/{project_id}/requirements"
    for row in rows:
        reason = {"superseded": "superseded by another requirement",
                  "duplicate": "a duplicate of another requirement"}.get(row.req_status,
                                                                          "rejected")  # fmt: skip
        error: str | None = None
        try:
            await client.comment(
                binding.resource_id,
                ItemRef(row.external_id, row.item_key, dict(row.extra or {})),
                f"{row.item_key} ({row.req_key}) was {reason} in AI Factory, so it will not be "
                "built from there. The requirements:",
                link,
            )
        except ProviderError as exc:
            if exc.retryable and not _last(job):
                raise  # the comments sent are recorded, and skipped on the retry
            error = exc.message
        async with ctx.app_sessions() as s, tenant_transaction(s, user_id=None, org_id=org):
            await _event(
                s,
                org=org,
                project_id=project_id,
                connection_id=binding.connection_id,
                action="comment",
                outcome="failed" if error else "ok",
                item_id=row.id,
                state="rejected",
                detail={"requirement": row.req_key, "req_status": row.req_status},
                error=error,
            )


HANDLERS: dict[str, Handler] = {
    CHECK_JOB: integration_check,
    PULL_JOB: integration_pull,
    STATUS_JOB: integration_status,
    OAUTH_JOB: integration_oauth,
    EXPORT_JOB: integration_export,
    WEBHOOK_JOB: integration_webhook,
    NOTES_JOB: integration_notes,
}
