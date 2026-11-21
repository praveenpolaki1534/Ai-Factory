"""Worker handlers for the LLM domain (05 §4.9 registry).

``credential_test``: the only P1 unseal path (09 SC-14/SC-15). It reads the sealed columns as
``aifp_system`` (``aifp_app`` cannot), always filtered by the job's organization; unseals with the
worker's key ring; re-checks a custom base URL (SC-29/SC-42); makes one probe call; and records the
verdict and an audit row in a tenant transaction. The plaintext key lives only in this function's
scope and is never logged, stored in the job, or put in an exception message.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import Select, select

from aifp.core.db import tenant_transaction
from aifp.core.logging import get_logger
from aifp.core.netguard import UrlRejectedError, check_endpoint
from aifp.core.sealing import KeyRing, UnsealError, aad
from aifp.iam import audit
from aifp.iam.audit import RequestMeta
from aifp.jobs.queue import Job
from aifp.jobs.worker import Handler, JobContext, PermanentJobError
from aifp.llm.models import (
    CREDENTIAL_PURPOSE,
    CREDENTIAL_READABLE,
    CREDENTIAL_SEALED,
    CREDENTIALS_TABLE,
    TESTABLE_KINDS,
    ModelProvider,
    credential_from_row,
    provider_credentials,
)
from aifp.llm.probe import Probe, ProbeOutcome, ProviderProbe
from aifp.llm.service import CREDENTIAL_TEST_JOB, record_test_result

log = get_logger(__name__)


def _load_sealed(credential_id: UUID, org_id: UUID) -> Select[Any]:
    """The only query that selects sealed columns in P1. aifp_system bypasses RLS, so the
    organization filter is explicit and mandatory."""
    creds = provider_credentials.c
    return (
        select(
            *CREDENTIAL_READABLE,
            *CREDENTIAL_SEALED,
            ModelProvider.kind.label("provider_kind"),
            ModelProvider.base_url,
            ModelProvider.is_internal_endpoint,
        )
        .join_from(provider_credentials, ModelProvider, ModelProvider.id == creds.provider_id)
        .where(creds.id == credential_id, creds.organization_id == org_id)
    )


def _payload_uuid(payload: dict[str, Any], key: str) -> UUID:
    try:
        return UUID(str(payload[key]))
    except (KeyError, ValueError) as exc:
        msg = f"payload field {key!r} is missing or not a UUID"
        raise PermanentJobError(msg) from exc


async def credential_test(job: Job, ctx: JobContext) -> None:
    if job.organization_id is None:
        msg = "credential_test jobs are organization-scoped"
        raise PermanentJobError(msg)
    org_id = job.organization_id
    credential_id = _payload_uuid(job.payload, "credential_id")
    requested_by = _payload_uuid(job.payload, "requested_by")
    keyring: KeyRing | None = ctx.services.get("keyring")
    if keyring is None or ctx.system_sessions is None:
        msg = "this worker cannot unseal credentials (AIFP_MASTER_KEY is not configured)"
        raise PermanentJobError(msg)
    probe: Probe = ctx.services.get("provider_probe") or ProviderProbe()
    allow_private_urls = bool(ctx.services.get("allow_private_provider_urls", False))
    bound = log.bind(job_id=job.id, credential_id=str(credential_id), organization_id=str(org_id))

    async with ctx.system_sessions() as session, session.begin():
        row = (await session.execute(_load_sealed(credential_id, org_id))).one_or_none()
    if row is None:
        bound.info("credential_test.credential_gone")  # deleted after the test was queued
        return
    credential = credential_from_row(row)
    if row.provider_kind not in TESTABLE_KINDS:
        msg = f"no connection test for provider kind {row.provider_kind!r}"
        raise PermanentJobError(msg)

    outcome: ProbeOutcome
    try:
        api_key = keyring.unseal(
            ciphertext=row.ciphertext,
            nonce=row.nonce,
            wrapped_dek=row.wrapped_dek,
            kek_id=row.kek_id,
            associated_data=aad(
                organization_id=org_id,
                table=CREDENTIALS_TABLE,
                record_id=credential.id,
                purpose=CREDENTIAL_PURPOSE,
            ),
        )
    except UnsealError as exc:
        bound.error("credential_test.unseal_failed", kek_id=row.kek_id)
        raise PermanentJobError(str(exc)) from exc
    try:
        base_url = row.base_url
        checked = None
        if base_url is not None:
            checked = await check_endpoint(
                base_url, allow_private=row.is_internal_endpoint and allow_private_urls
            )
        outcome = await probe(
            kind=row.provider_kind, api_key=api_key, base_url=base_url, checked=checked
        )
    except UrlRejectedError as exc:
        outcome = ProbeOutcome("unreachable", "endpoint_rejected", exc.message)
    finally:
        del api_key

    async with (
        ctx.app_sessions() as session,
        tenant_transaction(session, user_id=requested_by, org_id=org_id),
    ):
        stored = await record_test_result(
            session,
            org_id=org_id,
            credential=credential,
            result=outcome.result,
            error=outcome.error(),
            latency_ms=outcome.latency_ms,
        )
        await audit.record(
            session,
            action="credential.test",
            meta=RequestMeta(request_id=job.payload.get("request_id")),
            actor_id=requested_by,
            organization_id=org_id,
            target_type="provider_credential",
            target_id=credential.id,
            outcome="success" if outcome.result == "valid" else "failure",
            details={
                "result": outcome.result,
                "code": outcome.code,
                "http_status": outcome.http_status,
                "latency_ms": outcome.latency_ms,
                "fingerprint": credential.fingerprint,
                "stored": stored,
            },
        )
    bound.info(
        "credential_test.finished",
        result=outcome.result,
        code=outcome.code,
        latency_ms=outcome.latency_ms,
        stored=stored,
    )


HANDLERS: dict[str, Handler] = {CREDENTIAL_TEST_JOB: credential_test}
