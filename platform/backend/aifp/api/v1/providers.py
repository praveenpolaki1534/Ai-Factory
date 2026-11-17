"""/api/v1/orgs/{org_id}/models: providers and write-only credentials (13 §2.22, 09 SC-15).

The model registry, routing policies and usage (rest of §2.22) arrive in P2.
API keys are accepted, sealed and never returned. ``POST …/test`` waits up to
``app.state.credential_test_wait_s`` for the worker's verdict, then answers ``202`` with
``status: "pending"``; the verdict still lands on the credential when the worker gets to it.
"""

from __future__ import annotations

import asyncio
import time
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Header, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import AfterValidator, Field, SecretStr, field_validator

from aifp.agents.session import ORG_SETTING, SESSION
from aifp.agents.session_status import SessionStatus, StatusCache
from aifp.api.deps import DbDep, MetaDep, PrincipalDep
from aifp.api.etag import etag_for, require_if_match
from aifp.api.v1.schemas import Name, Page, RequestModel, ResponseModel, Timestamp
from aifp.core.db import tenant_transaction
from aifp.core.errors import ProblemCode, conflict, problem
from aifp.core.logging import is_sensitive_key
from aifp.core.ratelimit import TokenBucketLimiter
from aifp.iam import audit
from aifp.iam import service as iam
from aifp.iam.policy import OrgPermission, OrgRole, org_can
from aifp.jobs import queue
from aifp.llm import service
from aifp.llm.models import (
    ConnectionStatus,
    Credential,
    CredentialStatus,
    ProviderKind,
    ProviderStatus,
)
from aifp.llm.service import EndpointPolicy, ProviderView

router = APIRouter(prefix="/orgs/{org_id}/models", tags=["models"])

API_KEY_MIN_LENGTH = 20
API_KEY_MAX_LENGTH = 1024
POLL_INTERVAL_S = 0.25
_FINISHED_JOB_STATES = frozenset({"succeeded", "failed", "dead", "cancelled"})
# Header names that carry credentials belong in a sealed credential, never in plain config.
_CREDENTIAL_HEADERS = frozenset(
    {"authorization", "proxy-authorization", "x-api-key", "api-key", "x-goog-api-key", "cookie"}
)


def _check_api_key(value: SecretStr) -> SecretStr:
    # Messages never include the value; the 422 handler drops `input` as well.
    raw = value.get_secret_value().strip()
    if not API_KEY_MIN_LENGTH <= len(raw) <= API_KEY_MAX_LENGTH:
        msg = f"API key must be {API_KEY_MIN_LENGTH} to {API_KEY_MAX_LENGTH} characters"
        raise ValueError(msg)
    if any(not ("!" <= ch <= "~") for ch in raw):
        msg = "API key must be printable ASCII without spaces"
        raise ValueError(msg)
    return SecretStr(raw)


ApiKey = Annotated[SecretStr, AfterValidator(_check_api_key)]
HeaderName = Annotated[str, Field(pattern=r"^[A-Za-z0-9-]{1,64}$")]
HeaderValue = Annotated[str, Field(max_length=256, pattern=r"^[\x20-\x7e]*$")]


class ProviderConfigIn(RequestModel):
    """ProviderConfig (05 §4.6). Credentials never go here."""

    api_version: Annotated[str, Field(min_length=1, max_length=64)] | None = None
    region: Annotated[str, Field(min_length=1, max_length=64)] | None = None
    timeout_s: Annotated[int, Field(ge=1, le=3600)] | None = None
    default_headers: Annotated[dict[HeaderName, HeaderValue], Field(max_length=20)] | None = None

    @field_validator("default_headers")
    @classmethod
    def _no_credential_headers(cls, value: dict[str, str] | None) -> dict[str, str] | None:
        for name in value or {}:
            if name.lower() in _CREDENTIAL_HEADERS or is_sensitive_key(name):
                msg = f"Header {name} looks like a credential; add the key as a credential instead"
                raise ValueError(msg)
        return value


class ProviderCreate(RequestModel):
    kind: ProviderKind
    name: Name
    base_url: Annotated[str, Field(min_length=1, max_length=2048)] | None = None
    is_internal_endpoint: bool = False
    config: ProviderConfigIn = Field(default_factory=ProviderConfigIn)


class ProviderPatch(RequestModel):
    name: Name | None = None
    base_url: Annotated[str, Field(min_length=1, max_length=2048)] | None = None
    status: Literal["active", "disabled"] | None = None
    config: ProviderConfigIn | None = None


class ProviderOut(ResponseModel):
    id: UUID
    scope: Literal["platform", "organization"]
    kind: ProviderKind
    name: str
    base_url: str | None
    is_internal_endpoint: bool
    status: ProviderStatus
    config: dict[str, Any]
    connection_status: ConnectionStatus
    credential_id: UUID | None
    last_tested_at: Timestamp | None
    created_at: Timestamp
    updated_at: Timestamp


class CredentialError(ResponseModel):
    outcome: Literal["invalid", "unreachable"]
    code: str | None
    message: str | None
    http_status: int | None


class CredentialOut(ResponseModel):
    """Metadata only (09 SC-15). There is no field, endpoint or event that returns the key."""

    id: UUID
    provider_id: UUID
    label: str
    fingerprint: str
    status: CredentialStatus
    connection_status: ConnectionStatus
    last_tested_at: Timestamp | None
    last_error: CredentialError | None
    last_latency_ms: int | None
    created_by: UUID | None
    created_at: Timestamp
    rotated_at: Timestamp | None


class CredentialCreate(RequestModel):
    label: Name
    api_key: ApiKey


class CredentialRotate(RequestModel):
    api_key: ApiKey


class CredentialTestOut(ResponseModel):
    credential_id: UUID
    status: Literal["valid", "invalid", "unreachable", "pending"]
    connection_status: ConnectionStatus
    latency_ms: int | None
    error: CredentialError | None
    tested_at: Timestamp | None


def _provider_out(view: ProviderView) -> ProviderOut:
    p, credential = view.provider, view.credential
    return ProviderOut(
        id=p.id,
        scope="platform" if view.scope == "platform" else "organization",
        kind=ProviderKind(p.kind),
        name=p.name,
        base_url=p.base_url,
        is_internal_endpoint=p.is_internal_endpoint,
        status=ProviderStatus(p.status),
        config=p.config,
        connection_status=view.connection_status,
        credential_id=credential.id if credential else None,
        last_tested_at=credential.last_tested_at if credential else None,
        created_at=p.created_at,
        updated_at=p.updated_at,
    )


def _credential_error(credential: Credential) -> CredentialError | None:
    error = credential.last_error
    return CredentialError.model_validate(error) if error else None


def _credential_out(credential: Credential) -> CredentialOut:
    return CredentialOut(
        id=credential.id,
        provider_id=credential.provider_id,
        label=credential.label,
        fingerprint=credential.fingerprint,
        status=credential.status,
        connection_status=credential.connection_status,
        last_tested_at=credential.last_tested_at,
        last_error=_credential_error(credential),
        last_latency_ms=credential.last_latency_ms,
        created_by=credential.created_by,
        created_at=credential.created_at,
        rotated_at=credential.rotated_at,
    )


def _test_out(credential: Credential, *, finished: bool) -> CredentialTestOut:
    error = _credential_error(credential)
    result: Literal["valid", "invalid", "unreachable", "pending"]
    if not finished or credential.last_tested_at is None:
        result = "pending"
    elif error is not None and error.outcome == "unreachable":
        result = "unreachable"
    elif credential.status is CredentialStatus.VALID:
        result = "valid"
    elif credential.status is CredentialStatus.INVALID:
        result = "invalid"
    else:
        result = "pending"
    return CredentialTestOut(
        credential_id=credential.id,
        status=result,
        connection_status=credential.connection_status,
        latency_ms=credential.last_latency_ms if result != "pending" else None,
        error=error if result in {"invalid", "unreachable"} else None,
        tested_at=credential.last_tested_at if result != "pending" else None,
    )


def _policy(request: Request) -> EndpointPolicy:
    policy: EndpointPolicy = request.app.state.endpoint_policy
    return policy


# --- providers ------------------------------------------------------------------------------


@router.get("/providers", response_model=Page[ProviderOut])
async def list_providers(org_id: UUID, db: DbDep, principal: PrincipalDep) -> Page[ProviderOut]:
    async with tenant_transaction(db, user_id=principal.user_id):
        views = await service.list_providers(db, user_id=principal.user_id, org_id=org_id)
        return Page(items=[_provider_out(v) for v in views])


@router.post("/providers", status_code=status.HTTP_201_CREATED, response_model=ProviderOut)
async def create_provider(
    org_id: UUID,
    body: ProviderCreate,
    request: Request,
    response: Response,
    db: DbDep,
    principal: PrincipalDep,
    meta: MetaDep,
) -> ProviderOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        view = await service.create_provider(
            db,
            user_id=principal.user_id,
            org_id=org_id,
            kind=body.kind,
            name=body.name,
            base_url=body.base_url,
            is_internal_endpoint=body.is_internal_endpoint,
            config=body.config.model_dump(exclude_none=True),
            policy=_policy(request),
            meta=meta,
        )
        response.headers["ETag"] = etag_for(view.provider.id, view.provider.updated_at)
        return _provider_out(view)


@router.get("/providers/{provider_id}", response_model=ProviderOut)
async def get_provider(
    org_id: UUID, provider_id: UUID, response: Response, db: DbDep, principal: PrincipalDep
) -> ProviderOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        view = await service.get_provider(
            db, user_id=principal.user_id, org_id=org_id, provider_id=provider_id
        )
        response.headers["ETag"] = etag_for(view.provider.id, view.provider.updated_at)
        return _provider_out(view)


@router.patch("/providers/{provider_id}", response_model=ProviderOut)
async def update_provider(
    org_id: UUID,
    provider_id: UUID,
    body: ProviderPatch,
    request: Request,
    response: Response,
    db: DbDep,
    principal: PrincipalDep,
    meta: MetaDep,
    if_match: Annotated[str | None, Header()] = None,
) -> ProviderOut:
    changes: dict[str, Any] = {}
    for key in body.model_fields_set:
        value = getattr(body, key)
        if key == "config":
            changes[key] = value.model_dump(exclude_none=True) if value is not None else {}
        elif key in {"name", "status"} and value is None:
            continue  # not nullable
        else:
            changes[key] = value
    async with tenant_transaction(db, user_id=principal.user_id):
        current = await service.get_provider(
            db, user_id=principal.user_id, org_id=org_id, provider_id=provider_id
        )
        require_if_match(if_match, etag_for(current.provider.id, current.provider.updated_at))
        view = await service.update_provider(
            db,
            user_id=principal.user_id,
            org_id=org_id,
            provider_id=provider_id,
            changes=changes,
            policy=_policy(request),
            meta=meta,
        )
        response.headers["ETag"] = etag_for(view.provider.id, view.provider.updated_at)
        return _provider_out(view)


@router.delete("/providers/{provider_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_provider(
    org_id: UUID, provider_id: UUID, db: DbDep, principal: PrincipalDep, meta: MetaDep
) -> Response:
    async with tenant_transaction(db, user_id=principal.user_id):
        await service.delete_provider(
            db, user_id=principal.user_id, org_id=org_id, provider_id=provider_id, meta=meta
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- the Claude session backend -------------------------------------------------------------


class SessionBackendOut(ResponseModel):
    """The ``claude_session`` agent backend for this organization (aifp.agents.session).

    ``offered``: the deployment runs task attempts as Claude Code sessions
    (``AIFP_AGENT_BACKEND=claude_session``). ``enabled``: this organization uses them; otherwise
    its attempts use the provider key. ``state`` is the sign-in of the Claude account on the host:
    ``not_offered`` when the deployment has no sessions. ``account`` and ``organization`` are
    shown to members who may manage providers.
    """

    offered: bool
    enabled: bool
    state: Literal["signed_in", "signed_out", "unavailable", "not_offered"]
    auth: Literal["login", "token"] | None
    account: str | None
    organization: str | None
    subscription: str | None
    login_expires_at: Timestamp | None
    model: str | None
    detail: str | None


class SessionBackendIn(RequestModel):
    enabled: bool


def _session_out(
    request: Request, settings: dict[str, Any], role: OrgRole, found: SessionStatus | None
) -> SessionBackendOut:
    offered = found is not None
    manages = org_can(role, OrgPermission.MANAGE_PROVIDERS)
    return SessionBackendOut(
        offered=offered,
        enabled=offered and settings.get(ORG_SETTING) != "api",
        state=found.state if found is not None else "not_offered",
        auth=found.auth if found else None,
        account=found.account if found and manages else None,
        organization=found.organization if found and manages else None,
        subscription=found.subscription if found else None,
        login_expires_at=found.login_expires_at if found else None,
        model=request.app.state.settings.claude_session_model if offered else None,
        detail=found.detail if found else None,
    )


async def _session_status(request: Request, *, refresh: bool = False) -> SessionStatus | None:
    cache: StatusCache | None = getattr(request.app.state, "session_status", None)
    return await cache.get(refresh=refresh) if cache is not None else None


@router.get("/session", response_model=SessionBackendOut)
async def get_session_backend(
    org_id: UUID, request: Request, db: DbDep, principal: PrincipalDep
) -> SessionBackendOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        org, role = await iam.require_org(db, principal.user_id, org_id, OrgPermission.VIEW)
        settings = dict(org.settings)
    return _session_out(request, settings, role, await _session_status(request))


@router.post("/session/check", response_model=SessionBackendOut)
async def check_session_backend(
    org_id: UUID, request: Request, db: DbDep, principal: PrincipalDep
) -> SessionBackendOut:
    """Ask the CLI again now, instead of the answer of the last minute."""
    async with tenant_transaction(db, user_id=principal.user_id):
        org, role = await iam.require_org(
            db, principal.user_id, org_id, OrgPermission.MANAGE_PROVIDERS
        )
        settings = dict(org.settings)
    _test_rate_limit(request, org_id)
    return _session_out(request, settings, role, await _session_status(request, refresh=True))


@router.put("/session", response_model=SessionBackendOut)
async def set_session_backend(
    org_id: UUID,
    body: SessionBackendIn,
    request: Request,
    db: DbDep,
    principal: PrincipalDep,
    meta: MetaDep,
) -> SessionBackendOut:
    found = await _session_status(request)
    async with tenant_transaction(db, user_id=principal.user_id):
        org, role = await iam.require_org(
            db, principal.user_id, org_id, OrgPermission.MANAGE_PROVIDERS
        )
        if body.enabled and found is None:
            raise conflict(
                "This deployment does not run Claude sessions (AIFP_AGENT_BACKEND is not "
                "claude_session)"
            )
        org.settings = {**org.settings, ORG_SETTING: SESSION if body.enabled else "api"}
        await db.flush()
        await audit.record(
            db,
            action="org.agent_backend",
            meta=meta,
            actor_id=principal.user_id,
            organization_id=org_id,
            target_type="organization",
            target_id=org_id,
            details={"backend": org.settings[ORG_SETTING]},
        )
        settings = dict(org.settings)
    return _session_out(request, settings, role, found)


# --- credentials ----------------------------------------------------------------------------


@router.get("/providers/{provider_id}/credentials", response_model=Page[CredentialOut])
async def list_credentials(
    org_id: UUID, provider_id: UUID, db: DbDep, principal: PrincipalDep
) -> Page[CredentialOut]:
    async with tenant_transaction(db, user_id=principal.user_id):
        credentials = await service.list_credentials(
            db, user_id=principal.user_id, org_id=org_id, provider_id=provider_id
        )
        return Page(items=[_credential_out(c) for c in credentials])


@router.post(
    "/providers/{provider_id}/credentials",
    status_code=status.HTTP_201_CREATED,
    response_model=CredentialOut,
)
async def create_credential(
    org_id: UUID,
    provider_id: UUID,
    body: CredentialCreate,
    request: Request,
    db: DbDep,
    principal: PrincipalDep,
    meta: MetaDep,
) -> CredentialOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        credential, _job = await service.create_credential(
            db,
            user_id=principal.user_id,
            org_id=org_id,
            provider_id=provider_id,
            label=body.label,
            api_key=body.api_key.get_secret_value(),
            sealer=request.app.state.sealer,
            meta=meta,
        )
        return _credential_out(credential)


@router.post("/credentials/{credential_id}/rotate", response_model=CredentialOut)
async def rotate_credential(
    org_id: UUID,
    credential_id: UUID,
    body: CredentialRotate,
    request: Request,
    db: DbDep,
    principal: PrincipalDep,
    meta: MetaDep,
) -> CredentialOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        credential, _job = await service.rotate_credential(
            db,
            user_id=principal.user_id,
            org_id=org_id,
            credential_id=credential_id,
            api_key=body.api_key.get_secret_value(),
            sealer=request.app.state.sealer,
            meta=meta,
        )
        return _credential_out(credential)


@router.delete("/credentials/{credential_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_credential(
    org_id: UUID, credential_id: UUID, db: DbDep, principal: PrincipalDep, meta: MetaDep
) -> Response:
    async with tenant_transaction(db, user_id=principal.user_id):
        await service.delete_credential(
            db, user_id=principal.user_id, org_id=org_id, credential_id=credential_id, meta=meta
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _test_rate_limit(request: Request, org_id: UUID) -> None:
    limiter: TokenBucketLimiter = request.app.state.credential_test_limiter
    decision = limiter.hit(str(org_id))
    if not decision.allowed:
        raise problem(
            ProblemCode.RATE_LIMITED,
            429,
            "Too many connection tests for this organization. Try again later.",
            headers={"Retry-After": str(decision.retry_after_s)},
        )


@router.post(
    "/credentials/{credential_id}/test",
    response_model=CredentialTestOut,
    responses={
        202: {"model": CredentialTestOut, "description": "Queued; no verdict yet"},
        501: {"description": "No connection test for this provider kind yet"},
    },
)
async def test_credential(
    org_id: UUID,
    credential_id: UUID,
    request: Request,
    db: DbDep,
    principal: PrincipalDep,
    meta: MetaDep,
) -> CredentialTestOut | JSONResponse:
    async with tenant_transaction(db, user_id=principal.user_id):
        # Permission and visibility first, so outsiders cannot spend an org's test budget.
        await service.get_credential(
            db, user_id=principal.user_id, org_id=org_id, credential_id=credential_id
        )
        _test_rate_limit(request, org_id)
        credential, job_id = await service.request_test(
            db, user_id=principal.user_id, org_id=org_id, credential_id=credential_id, meta=meta
        )

    wait_s: float = request.app.state.credential_test_wait_s
    deadline = time.monotonic() + wait_s
    state: queue.JobState | None = None
    while job_id is not None and time.monotonic() < deadline:
        await asyncio.sleep(POLL_INTERVAL_S)
        async with tenant_transaction(db, user_id=principal.user_id, org_id=org_id):
            state = await queue.job_state(db, job_id)
        if state is None or state.status in _FINISHED_JOB_STATES:
            break
    if state is not None and state.status in {"failed", "dead"}:
        raise problem(
            ProblemCode.SERVICE_UNAVAILABLE,
            503,
            "The worker could not run the connection test; its logs have the reason",
        )

    async with tenant_transaction(db, user_id=principal.user_id):
        credential = await service.get_credential(
            db, user_id=principal.user_id, org_id=org_id, credential_id=credential_id
        )
    finished = state is not None and state.status == "succeeded"
    result = _test_out(credential, finished=finished)
    if result.status == "pending":
        return JSONResponse(
            status_code=status.HTTP_202_ACCEPTED, content=result.model_dump(mode="json")
        )
    return result
