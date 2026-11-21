"""Project-management integrations (13 §2.17b, 17 §6; E5).

Organization connections, ``/orgs/{org_id}/integrations``:

- ``GET`` (``org:view``): the connections, without their tokens.
- ``POST`` (``org:manage_settings``) ``{provider, name?, base_url?, username?, token}`` →
  ``201``, ``status: checking``: the token is sealed (the api cannot read it back) and a worker
  job checks it and lists what it can reach.
- ``POST /{connection_id}/check`` and ``DELETE /{connection_id}`` (``org:manage_settings``).

A project's binding, ``/projects/{project_id}/integration``:

- ``GET`` (``project:view``), ``PUT`` ``{connection_id, resource_id, status_map?}`` and
  ``DELETE`` (``project:manage_sources``); ``POST /pull`` queues a pull of the items;
  ``GET /items`` and ``GET /history`` (``project:view``).

See :mod:`aifp.integrations.service`.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Request, Response, status
from pydantic import BaseModel, Field, SecretStr

from aifp.api.deps import DbDep, MetaDep, PrincipalDep
from aifp.api.v1.schemas import RequestModel
from aifp.core.db import tenant_transaction
from aifp.iam.policy import ProjectPermission
from aifp.integrations import service
from aifp.projects.service import load_access, require

router = APIRouter(tags=["integrations"])

Provider = Literal["jira", "azure_devops", "linear", "trello", "github_projects"]
PlatformState = Literal["planned", "in_progress", "in_review", "done"]


class ConnectionIn(RequestModel):
    provider: Provider
    name: str | None = Field(default=None, max_length=100)
    base_url: str | None = Field(
        default=None,
        max_length=300,
        description="Jira: https://<site>.atlassian.net; Azure DevOps: "
        "https://dev.azure.com/<organization>; others have none",
    )
    username: str | None = Field(
        default=None, max_length=200, description="Jira: the account's e-mail; Trello: the API key"
    )
    token: SecretStr = Field(min_length=1, max_length=4096)


class ResourceOut(BaseModel):
    id: str
    name: str
    key: str | None = None
    kind: str = "project"


class ConnectionOut(BaseModel):
    id: UUID
    provider: Provider
    name: str
    base_url: str | None
    username: str | None
    status: Literal["checking", "connected", "failed"]
    error: str | None
    account: dict[str, Any]
    resources: list[ResourceOut]
    token_fingerprint: str
    created_by: UUID | None
    created_at: datetime
    checked_at: datetime | None


class ConnectionListOut(BaseModel):
    items: list[ConnectionOut]


def _connection(c: service.Connection) -> ConnectionOut:
    return ConnectionOut.model_validate({k: getattr(c, k) for k in service.Connection.__slots__})


@router.get("/orgs/{org_id}/integrations", response_model=ConnectionListOut)
async def list_connections(org_id: UUID, db: DbDep, principal: PrincipalDep) -> ConnectionListOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        found = await service.list_connections(db, user_id=principal.user_id, org_id=org_id)
        return ConnectionListOut(items=[_connection(c) for c in found])


@router.post(
    "/orgs/{org_id}/integrations",
    response_model=ConnectionOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_connection(
    org_id: UUID,
    body: ConnectionIn,
    request: Request,
    db: DbDep,
    principal: PrincipalDep,
    meta: MetaDep,
) -> ConnectionOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        created = await service.create_connection(
            db,
            user_id=principal.user_id,
            org_id=org_id,
            provider=body.provider,
            name=body.name,
            base_url=body.base_url,
            username=body.username,
            token=body.token.get_secret_value(),
            sealer=request.app.state.sealer,
            meta=meta,
        )
        return _connection(created)


@router.post("/orgs/{org_id}/integrations/{connection_id}/check", response_model=ConnectionOut)
async def check_connection(
    org_id: UUID, connection_id: UUID, db: DbDep, principal: PrincipalDep, meta: MetaDep
) -> ConnectionOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        checked = await service.recheck(
            db, user_id=principal.user_id, org_id=org_id, connection_id=connection_id, meta=meta
        )
        return _connection(checked)


@router.delete(
    "/orgs/{org_id}/integrations/{connection_id}", status_code=status.HTTP_204_NO_CONTENT
)
async def delete_connection(
    org_id: UUID, connection_id: UUID, db: DbDep, principal: PrincipalDep, meta: MetaDep
) -> Response:
    async with tenant_transaction(db, user_id=principal.user_id):
        await service.delete_connection(
            db, user_id=principal.user_id, org_id=org_id, connection_id=connection_id, meta=meta
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- a project's binding --------------------------------------------------------------------


class StateOut(BaseModel):
    id: str
    name: str
    category: str | None = None


class BindingIn(RequestModel):
    connection_id: UUID
    resource_id: str = Field(min_length=1, max_length=200)
    status_map: dict[PlatformState, str | None] | None = Field(
        default=None,
        description="The provider state (an id from `states`) each platform state moves an "
        "item to; null leaves the item where it is",
    )


class BindingOut(BaseModel):
    bound: bool
    id: UUID | None = None
    connection_id: UUID | None = None
    provider: Provider | None = None
    connection_name: str | None = None
    connection_status: str | None = None
    resource_id: str | None = None
    resource_name: str | None = None
    states: list[StateOut] = []
    status_map: dict[str, str | None] = {}
    last_pulled_at: datetime | None = None
    items: int = 0


def _binding(b: service.Binding | None) -> BindingOut:
    if b is None:
        return BindingOut(bound=False)
    values = {k: getattr(b, k) for k in service.Binding.__slots__ if k != "created_at"}
    return BindingOut.model_validate({**values, "bound": True})


class PullOut(BaseModel):
    queued: bool


class ExternalItemOut(BaseModel):
    id: UUID
    key: str
    url: str | None
    item_type: str
    title: str
    status: str | None
    quarantined: bool
    scan: dict[str, Any]
    requirement_id: UUID | None
    req_key: str | None
    last_run_id: UUID | None
    updated_at: datetime


class ExternalItemListOut(BaseModel):
    items: list[ExternalItemOut]


class SyncEventOut(BaseModel):
    id: UUID
    action: Literal["pull", "transition", "comment"]
    outcome: Literal["ok", "failed", "skipped"]
    external_item_id: UUID | None
    item_key: str | None
    run_id: UUID | None
    state: str | None
    detail: dict[str, Any]
    error: str | None
    created_at: datetime


class SyncEventListOut(BaseModel):
    items: list[SyncEventOut]


@router.get("/projects/{project_id}/integration", response_model=BindingOut)
async def get_binding(project_id: UUID, db: DbDep, principal: PrincipalDep) -> BindingOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW)
        return _binding(await service.get_binding(db, project_id))


@router.put("/projects/{project_id}/integration", response_model=BindingOut)
async def put_binding(
    project_id: UUID, body: BindingIn, db: DbDep, principal: PrincipalDep, meta: MetaDep
) -> BindingOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        bound = await service.bind(
            db,
            access,
            connection_id=body.connection_id,
            resource_id=body.resource_id,
            status_map=(
                {str(k): v for k, v in body.status_map.items()}
                if body.status_map is not None
                else None
            ),
            user_id=principal.user_id,
            meta=meta,
        )
        return _binding(bound)


@router.delete("/projects/{project_id}/integration", status_code=status.HTTP_204_NO_CONTENT)
async def delete_binding(
    project_id: UUID, db: DbDep, principal: PrincipalDep, meta: MetaDep
) -> Response:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        await service.unbind(db, access, user_id=principal.user_id, meta=meta)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/projects/{project_id}/integration/pull",
    response_model=PullOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def pull(project_id: UUID, db: DbDep, principal: PrincipalDep, meta: MetaDep) -> PullOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        queued = await service.queue_pull(db, access, user_id=principal.user_id, meta=meta)
    return PullOut(queued=queued)


@router.get("/projects/{project_id}/integration/items", response_model=ExternalItemListOut)
async def list_items(project_id: UUID, db: DbDep, principal: PrincipalDep) -> ExternalItemListOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW)
        rows = await service.list_items(db, project_id)
    return ExternalItemListOut(items=[ExternalItemOut.model_validate(r) for r in rows])


@router.get("/projects/{project_id}/integration/history", response_model=SyncEventListOut)
async def list_history(project_id: UUID, db: DbDep, principal: PrincipalDep) -> SyncEventListOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW)
        rows = await service.history(db, project_id)
    return SyncEventListOut(items=[SyncEventOut.model_validate(r) for r in rows])
