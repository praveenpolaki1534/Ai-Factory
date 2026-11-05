"""Model providers and write-only provider credentials (13 §2.22; 09 SC-14, SC-15, SC-42).

- Reading providers is ``org:viewer``; everything else is ``org:admin`` (``org:manage_providers``).
- Platform providers (``organization_id IS NULL``) are visible to every organization and editable
  by none of them; an organization may attach its own credential to one.
- The api seals keys with the KEK public key and can never read them back. Connection tests run in
  the worker (``credential_test`` job, :mod:`aifp.llm.tasks`), the only unseal path.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.errors import ProblemCode, conflict, field_error, forbidden, not_found, problem
from aifp.core.ids import uuid7
from aifp.core.netguard import Resolver, UrlRejectedError, check_endpoint, system_resolver
from aifp.core.sealing import Sealer, aad
from aifp.iam import audit
from aifp.iam.audit import RequestMeta
from aifp.iam.policy import OrgPermission
from aifp.iam.service import require_org
from aifp.jobs import queue
from aifp.llm.models import (
    CREDENTIAL_PURPOSE,
    CREDENTIAL_READABLE,
    CREDENTIALS_TABLE,
    TESTABLE_KINDS,
    ConnectionStatus,
    Credential,
    ModelProvider,
    ProviderKind,
    credential_from_row,
    provider_credentials,
)

CREDENTIAL_TEST_JOB = "credential_test"
CREDENTIAL_TEST_MAX_ATTEMPTS = 3

_creds = provider_credentials.c


@dataclass(frozen=True, slots=True)
class ProviderView:
    provider: ModelProvider
    credential: Credential | None

    @property
    def scope(self) -> str:
        return "platform" if self.provider.organization_id is None else "organization"

    @property
    def connection_status(self) -> ConnectionStatus:
        if self.credential is None:
            return ConnectionStatus.NOT_CONFIGURED
        return self.credential.connection_status


@dataclass(frozen=True, slots=True)
class EndpointPolicy:
    """Server-side rules for provider base URLs (SC-42)."""

    allow_private: bool = False
    resolver: Resolver = system_resolver


# --- providers ------------------------------------------------------------------------------


async def _org_credentials(session: AsyncSession, org_id: UUID) -> dict[UUID, Credential]:
    rows = await session.execute(
        select(*CREDENTIAL_READABLE).where(_creds.organization_id == org_id)
    )
    return {row.provider_id: credential_from_row(row) for row in rows}


async def _visible_provider(
    session: AsyncSession, org_id: UUID, provider_id: UUID
) -> ModelProvider:
    provider = await session.scalar(
        select(ModelProvider).where(
            ModelProvider.id == provider_id,
            (ModelProvider.organization_id == org_id) | ModelProvider.organization_id.is_(None),
        )
    )
    if provider is None:
        raise not_found()
    return provider


async def _own_provider(session: AsyncSession, org_id: UUID, provider_id: UUID) -> ModelProvider:
    provider = await _visible_provider(session, org_id, provider_id)
    if provider.organization_id is None:
        raise forbidden("Platform providers are managed by platform administrators")
    return provider


async def list_providers(
    session: AsyncSession, *, user_id: UUID, org_id: UUID
) -> list[ProviderView]:
    await require_org(session, user_id, org_id, OrgPermission.VIEW)
    providers = await session.scalars(
        select(ModelProvider)
        .where((ModelProvider.organization_id == org_id) | ModelProvider.organization_id.is_(None))
        .order_by(ModelProvider.organization_id.is_not(None), ModelProvider.name, ModelProvider.id)
    )
    credentials = await _org_credentials(session, org_id)
    return [ProviderView(p, credentials.get(p.id)) for p in providers]


async def get_provider(
    session: AsyncSession, *, user_id: UUID, org_id: UUID, provider_id: UUID
) -> ProviderView:
    await require_org(session, user_id, org_id, OrgPermission.VIEW)
    provider = await _visible_provider(session, org_id, provider_id)
    return ProviderView(provider, (await _org_credentials(session, org_id)).get(provider.id))


async def _checked_base_url(
    *,
    kind: str,
    base_url: str | None,
    is_internal_endpoint: bool,
    policy: EndpointPolicy,
) -> str | None:
    if is_internal_endpoint and not policy.allow_private:
        raise field_error(
            "is_internal_endpoint",
            "Private model endpoints are disabled on this server "
            "(AIFP_ALLOW_PRIVATE_PROVIDER_URLS)",
        )
    if base_url is None:
        if kind == ProviderKind.OPENAI_COMPATIBLE:
            raise field_error("base_url", "base_url is required for openai_compatible providers")
        return None
    try:
        checked = await check_endpoint(
            base_url, allow_private=is_internal_endpoint, resolver=policy.resolver
        )
    except UrlRejectedError as exc:
        raise field_error("base_url", exc.message, f"url_rejected.{exc.reason}") from exc
    return checked.url


async def create_provider(
    session: AsyncSession,
    *,
    user_id: UUID,
    org_id: UUID,
    kind: ProviderKind,
    name: str,
    base_url: str | None,
    is_internal_endpoint: bool,
    config: dict[str, Any],
    policy: EndpointPolicy,
    meta: RequestMeta,
) -> ProviderView:
    await require_org(session, user_id, org_id, OrgPermission.MANAGE_PROVIDERS)
    url = await _checked_base_url(
        kind=kind, base_url=base_url, is_internal_endpoint=is_internal_endpoint, policy=policy
    )
    provider = ModelProvider(
        id=uuid7(),
        organization_id=org_id,
        kind=kind.value,
        name=name,
        base_url=url,
        is_internal_endpoint=is_internal_endpoint,
        config=config,
    )
    session.add(provider)
    try:
        await session.flush()
    except IntegrityError as exc:
        raise conflict(f"A provider named {name!r} already exists in this organization") from exc
    await session.refresh(provider)
    await audit.record(
        session,
        action="provider.create",
        meta=meta,
        actor_id=user_id,
        organization_id=org_id,
        target_type="model_provider",
        target_id=provider.id,
        details={
            "kind": provider.kind,
            "name": provider.name,
            "base_url": provider.base_url,
            "is_internal_endpoint": provider.is_internal_endpoint,
        },
    )
    return ProviderView(provider, None)


async def update_provider(
    session: AsyncSession,
    *,
    user_id: UUID,
    org_id: UUID,
    provider_id: UUID,
    changes: dict[str, Any],
    policy: EndpointPolicy,
    meta: RequestMeta,
) -> ProviderView:
    """Apply ``changes`` (``name``, ``base_url``, ``status``, ``config``)."""
    await require_org(session, user_id, org_id, OrgPermission.MANAGE_PROVIDERS)
    provider = await _own_provider(session, org_id, provider_id)
    endpoint_changed = False
    if "base_url" in changes:
        url = await _checked_base_url(
            kind=provider.kind,
            base_url=changes["base_url"],
            is_internal_endpoint=provider.is_internal_endpoint,
            policy=policy,
        )
        endpoint_changed = url != provider.base_url
        provider.base_url = url
    for key in ("name", "status", "config"):
        if key in changes:
            setattr(provider, key, changes[key])
    try:
        await session.flush()
    except IntegrityError as exc:
        raise conflict("A provider with this name already exists in this organization") from exc
    if endpoint_changed:
        # A verdict for one endpoint says nothing about another.
        await session.execute(
            update(provider_credentials)
            .where(_creds.provider_id == provider.id, _creds.organization_id == org_id)
            .values(status="untested", last_error=None, last_tested_at=None, last_latency_ms=None)
        )
    await session.refresh(provider)
    await audit.record(
        session,
        action="provider.update",
        meta=meta,
        actor_id=user_id,
        organization_id=org_id,
        target_type="model_provider",
        target_id=provider.id,
        details={"fields": sorted(changes), "base_url": provider.base_url},
    )
    return ProviderView(provider, (await _org_credentials(session, org_id)).get(provider.id))


async def delete_provider(
    session: AsyncSession, *, user_id: UUID, org_id: UUID, provider_id: UUID, meta: RequestMeta
) -> None:
    """Hard delete; its credential goes with it (no soft delete for secret material, SC-17)."""
    await require_org(session, user_id, org_id, OrgPermission.MANAGE_PROVIDERS)
    provider = await _own_provider(session, org_id, provider_id)
    had_credential = provider.id in await _org_credentials(session, org_id)
    await session.delete(provider)
    await session.flush()
    await audit.record(
        session,
        action="provider.delete",
        meta=meta,
        actor_id=user_id,
        organization_id=org_id,
        target_type="model_provider",
        target_id=provider_id,
        details={
            "kind": provider.kind,
            "name": provider.name,
            # Not "credential_*": that key segment is masked by the redaction processor.
            "key_removed": had_credential,
        },
    )


# --- credentials ----------------------------------------------------------------------------


def _require_sealer(sealer: Sealer | None) -> Sealer:
    if sealer is None:
        raise problem(
            ProblemCode.SERVICE_UNAVAILABLE,
            503,
            "Credential storage is not configured on this server (AIFP_MASTER_PUBLIC_KEY)",
        )
    return sealer


async def _credential(session: AsyncSession, org_id: UUID, credential_id: UUID) -> Credential:
    row = (
        await session.execute(
            select(*CREDENTIAL_READABLE).where(
                _creds.id == credential_id, _creds.organization_id == org_id
            )
        )
    ).one_or_none()
    if row is None:
        raise not_found()
    return credential_from_row(row)


async def list_credentials(
    session: AsyncSession, *, user_id: UUID, org_id: UUID, provider_id: UUID
) -> list[Credential]:
    await require_org(session, user_id, org_id, OrgPermission.MANAGE_PROVIDERS)
    await _visible_provider(session, org_id, provider_id)
    credential = (await _org_credentials(session, org_id)).get(provider_id)
    return [credential] if credential is not None else []


async def get_credential(
    session: AsyncSession, *, user_id: UUID, org_id: UUID, credential_id: UUID
) -> Credential:
    await require_org(session, user_id, org_id, OrgPermission.MANAGE_PROVIDERS)
    return await _credential(session, org_id, credential_id)


def _test_dedupe_key(credential: Credential) -> str:
    # One active test per key version: a rotation gets its own test even while an old one runs.
    version = credential.rotated_at or credential.created_at
    return f"{credential.id}:{version.isoformat()}"


async def enqueue_test(
    session: AsyncSession,
    *,
    org_id: UUID,
    credential: Credential,
    provider_kind: str,
    requested_by: UUID,
    request_id: str | None,
) -> int | None:
    """Queue a connection test for testable kinds; returns the job id (None if not testable)."""
    if provider_kind not in TESTABLE_KINDS:
        return None
    return await queue.enqueue_or_active(
        session,
        job_type=CREDENTIAL_TEST_JOB,
        payload={
            "credential_id": str(credential.id),
            "requested_by": str(requested_by),
            "request_id": request_id,
        },
        organization_id=org_id,
        dedupe_key=_test_dedupe_key(credential),
        priority=70,  # a person is waiting for the answer
        max_attempts=CREDENTIAL_TEST_MAX_ATTEMPTS,
    )


def _sealed_values(sealer: Sealer, api_key: str, org_id: UUID, record_id: UUID) -> dict[str, Any]:
    sealed = sealer.seal(
        api_key,
        aad(
            organization_id=org_id,
            table=CREDENTIALS_TABLE,
            record_id=record_id,
            purpose=CREDENTIAL_PURPOSE,
        ),
    )
    return {
        "ciphertext": sealed.ciphertext,
        "nonce": sealed.nonce,
        "wrapped_dek": sealed.wrapped_dek,
        "kek_id": sealed.kek_id,
        "fingerprint": sealed.fingerprint,
    }


async def create_credential(
    session: AsyncSession,
    *,
    user_id: UUID,
    org_id: UUID,
    provider_id: UUID,
    label: str,
    api_key: str,
    sealer: Sealer | None,
    meta: RequestMeta,
) -> tuple[Credential, int | None]:
    """Seal and store a key, then queue its first connection test. Returns (credential, job id)."""
    await require_org(session, user_id, org_id, OrgPermission.MANAGE_PROVIDERS)
    active_sealer = _require_sealer(sealer)
    provider = await _visible_provider(session, org_id, provider_id)
    existing = (await _org_credentials(session, org_id)).get(provider.id)
    if existing is not None:
        raise problem(
            ProblemCode.CONFLICT,
            409,
            "This provider already has a credential; rotate it instead",
            context={"credential_id": str(existing.id)},
        )
    credential_id = uuid7()
    statement = (
        insert(provider_credentials)
        .values(
            id=credential_id,
            organization_id=org_id,
            provider_id=provider.id,
            label=label,
            created_by=user_id,
            **_sealed_values(active_sealer, api_key, org_id, credential_id),
        )
        .returning(*CREDENTIAL_READABLE)
    )
    try:
        row = (await session.execute(statement)).one()
    except IntegrityError as exc:
        raise conflict("This provider already has a credential; rotate it instead") from exc
    credential = credential_from_row(row)
    await audit.record(
        session,
        action="credential.create",
        meta=meta,
        actor_id=user_id,
        organization_id=org_id,
        target_type="provider_credential",
        target_id=credential.id,
        details={
            "provider_id": str(provider.id),
            "provider_kind": provider.kind,
            "label": label,
            "fingerprint": credential.fingerprint,
            "kek_id": credential.kek_id,
        },
    )
    job_id = await enqueue_test(
        session,
        org_id=org_id,
        credential=credential,
        provider_kind=provider.kind,
        requested_by=user_id,
        request_id=meta.request_id,
    )
    return credential, job_id


async def rotate_credential(
    session: AsyncSession,
    *,
    user_id: UUID,
    org_id: UUID,
    credential_id: UUID,
    api_key: str,
    sealer: Sealer | None,
    meta: RequestMeta,
) -> tuple[Credential, int | None]:
    """Replace the key in place (SC-17): new DEK and ciphertext, status back to ``untested``."""
    await require_org(session, user_id, org_id, OrgPermission.MANAGE_PROVIDERS)
    active_sealer = _require_sealer(sealer)
    old = await _credential(session, org_id, credential_id)
    provider = await _visible_provider(session, org_id, old.provider_id)
    statement = (
        update(provider_credentials)
        .where(_creds.id == old.id, _creds.organization_id == org_id)
        .values(
            status="untested",
            last_error=None,
            last_tested_at=None,
            last_latency_ms=None,
            rotated_at=func.clock_timestamp(),
            **_sealed_values(active_sealer, api_key, org_id, old.id),
        )
        .returning(*CREDENTIAL_READABLE)
    )
    credential = credential_from_row((await session.execute(statement)).one())
    await audit.record(
        session,
        action="credential.rotate",
        meta=meta,
        actor_id=user_id,
        organization_id=org_id,
        target_type="provider_credential",
        target_id=credential.id,
        details={
            "provider_id": str(provider.id),
            "old_fingerprint": old.fingerprint,
            "fingerprint": credential.fingerprint,
            "kek_id": credential.kek_id,
        },
    )
    job_id = await enqueue_test(
        session,
        org_id=org_id,
        credential=credential,
        provider_kind=provider.kind,
        requested_by=user_id,
        request_id=meta.request_id,
    )
    return credential, job_id


async def delete_credential(
    session: AsyncSession, *, user_id: UUID, org_id: UUID, credential_id: UUID, meta: RequestMeta
) -> None:
    """Hard delete (SC-17): the sealed value is gone immediately, not soft-deleted."""
    await require_org(session, user_id, org_id, OrgPermission.MANAGE_PROVIDERS)
    credential = await _credential(session, org_id, credential_id)
    await session.execute(
        delete(provider_credentials).where(
            _creds.id == credential.id, _creds.organization_id == org_id
        )
    )
    await audit.record(
        session,
        action="credential.delete",
        meta=meta,
        actor_id=user_id,
        organization_id=org_id,
        target_type="provider_credential",
        target_id=credential.id,
        details={
            "provider_id": str(credential.provider_id),
            "fingerprint": credential.fingerprint,
        },
    )


async def request_test(
    session: AsyncSession,
    *,
    user_id: UUID,
    org_id: UUID,
    credential_id: UUID,
    meta: RequestMeta,
) -> tuple[Credential, int | None]:
    """Queue a connection test; the caller waits for the job. 501 for kinds without a test yet."""
    await require_org(session, user_id, org_id, OrgPermission.MANAGE_PROVIDERS)
    credential = await _credential(session, org_id, credential_id)
    provider = await _visible_provider(session, org_id, credential.provider_id)
    if provider.kind not in TESTABLE_KINDS:
        raise problem(
            ProblemCode.NOT_IMPLEMENTED,
            501,
            f"Connection tests for {provider.kind} providers arrive with their adapter (P2)",
        )
    job_id = await enqueue_test(
        session,
        org_id=org_id,
        credential=credential,
        provider_kind=provider.kind,
        requested_by=user_id,
        request_id=meta.request_id,
    )
    return credential, job_id


# --- worker side ----------------------------------------------------------------------------


async def record_test_result(
    session: AsyncSession,
    *,
    org_id: UUID,
    credential: Credential,
    result: str,
    error: dict[str, Any] | None,
    latency_ms: int | None,
) -> bool:
    """Store a test verdict unless the key was replaced meanwhile. Returns False if discarded.

    ``valid``/``invalid`` set the status; ``unreachable`` keeps it and only records the error.
    """
    values: dict[str, Any] = {
        "last_tested_at": func.now(),
        "last_error": error,
        "last_latency_ms": latency_ms,
    }
    if result in {"valid", "invalid"}:
        values["status"] = result
    outcome = await session.execute(
        update(provider_credentials)
        .where(
            _creds.id == credential.id,
            _creds.organization_id == org_id,
            _creds.fingerprint == credential.fingerprint,
            _creds.rotated_at.is_not_distinct_from(credential.rotated_at),
        )
        .values(**values)
    )
    return bool(outcome.rowcount)  # type: ignore[attr-defined]
