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

from fastapi import APIRouter, Depends, Query, Request, Response, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field, SecretStr

from aifp.api.deps import (
    DbDep,
    MetaDep,
    PolicyDep,
    PrincipalDep,
    SettingsDep,
    current_principal,
)
from aifp.api.v1.schemas import RequestModel
from aifp.core.db import project_org, tenant_transaction
from aifp.core.errors import ProblemCode, ProblemError, problem
from aifp.core.ratelimit import TokenBucketLimiter
from aifp.iam.policy import ProjectPermission
from aifp.iam.service import Principal
from aifp.integrations import service
from aifp.projects.service import load_access, require

router = APIRouter(tags=["integrations"])

Provider = Literal[
    "jira", "jira_dc", "azure_devops", "linear", "trello", "github_projects", "figma"
]
PlatformState = Literal["planned", "in_progress", "in_review", "done"]


class ConnectionIn(RequestModel):
    provider: Provider
    name: str | None = Field(default=None, max_length=100)
    base_url: str | None = Field(
        default=None,
        max_length=300,
        description="Jira: https://<site>.atlassian.net; Jira Data Center: its base URL; "
        "Azure DevOps: https://dev.azure.com/<organization> or a server's collection URL; others "
        "have none",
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
    auth_kind: Literal["token", "oauth", "github_app"] = "token"
    token_expires_at: datetime | None = None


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
    settings: SettingsDep,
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
            allow_private=settings.allow_private_integration_urls,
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
    auto_pull_minutes: int = Field(
        default=0, description="How often the items are pulled without being asked; 0: never"
    )
    webhook_created_at: datetime | None = Field(
        default=None, description="When the webhook URL was made; null without one (E9)"
    )
    last_webhook_at: datetime | None = None
    webhook_calls: int = 0
    webhook_registered: bool = Field(
        default=False, description="The platform registered the webhook in the tool (E12)"
    )
    webhook_registered_at: datetime | None = None
    webhook_error: str | None = Field(
        default=None, description="Why the last registration in the tool failed"
    )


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
    action: Literal["pull", "transition", "comment", "create"]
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
async def get_binding(
    project_id: UUID, db: DbDep, principal: PrincipalDep, settings: SettingsDep
) -> BindingOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW)
        out = _binding(await service.get_binding(db, project_id))
    if out.bound:
        out.auto_pull_minutes = settings.integration_pull_interval_min
    return out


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


# --- signing in with OAuth (E7) -------------------------------------------------------------


class SignInOptionOut(BaseModel):
    provider: Provider
    label: str
    kind: Literal["oauth", "trello", "github_app"]
    base_url: Literal["required", "optional"] | None = Field(
        description="Whether the sign-in takes the site or organization URL"
    )
    authorize_url: str | None = Field(
        description="Trello only: its authorization page, which returns a token to the browser"
    )
    api_key: str | None = Field(description="Trello only: the platform's API key for that token")


class SignInOptionListOut(BaseModel):
    items: list[SignInOptionOut]


class SignInIn(RequestModel):
    provider: Literal["jira", "azure_devops", "linear", "github_projects", "figma"]
    name: str | None = Field(default=None, max_length=100)
    base_url: str | None = Field(default=None, max_length=300)


class SignInStartOut(BaseModel):
    id: UUID
    authorize_url: str


class IntegrationSignInOut(BaseModel):
    id: UUID
    provider: Provider
    status: Literal["started", "exchanging", "connected", "failed"]
    error: str | None
    connection_id: UUID | None
    created_at: datetime


@router.get("/integrations/sign-in", response_model=SignInOptionListOut)
async def sign_in_options(principal: PrincipalDep, settings: SettingsDep) -> SignInOptionListOut:
    """The tools this platform signs in to (E7); the others take a token."""
    del principal  # signed-in users only; nothing here depends on who
    return SignInOptionListOut(
        items=[SignInOptionOut.model_validate(o) for o in service.sign_in_options(settings)]
    )


@router.post(
    "/orgs/{org_id}/integrations/oauth",
    response_model=SignInStartOut,
    status_code=status.HTTP_201_CREATED,
)
async def start_sign_in(
    org_id: UUID,
    body: SignInIn,
    db: DbDep,
    principal: PrincipalDep,
    settings: SettingsDep,
    meta: MetaDep,
) -> SignInStartOut:
    """``org:manage_settings``: a sign-in under way; the browser goes to ``authorize_url``."""
    async with tenant_transaction(db, user_id=principal.user_id):
        state_id, url = await service.start_oauth(
            db,
            user_id=principal.user_id,
            org_id=org_id,
            provider=body.provider,
            name=body.name,
            base_url=body.base_url,
            settings=settings,
            meta=meta,
        )
    return SignInStartOut(id=state_id, authorize_url=url)


@router.get("/orgs/{org_id}/integrations/oauth/{state_id}", response_model=IntegrationSignInOut)
async def get_sign_in(
    org_id: UUID, state_id: UUID, db: DbDep, principal: PrincipalDep
) -> IntegrationSignInOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        found = await service.oauth_status(
            db, user_id=principal.user_id, org_id=org_id, state_id=state_id
        )
    return IntegrationSignInOut.model_validate(found)


async def _signed_in(
    request: Request, db: DbDep, settings: SettingsDep, policy: PolicyDep
) -> Principal | None:
    try:
        return await current_principal(request, db, settings, policy)
    except ProblemError:
        return None


@router.get("/integrations/oauth/callback", include_in_schema=False)
async def sign_in_callback(
    request: Request,
    db: DbDep,
    settings: SettingsDep,
    meta: MetaDep,
    principal: Principal | None = Depends(_signed_in),  # noqa: B008 - FastAPI's way
    state: str = Query(default="", max_length=400),
    code: str | None = Query(default=None, max_length=4000),
    error: str | None = Query(default=None, max_length=200),
) -> RedirectResponse:
    """Where the tool sends the person back: the code is sealed for the worker, and the person
    goes to Settings → Integrations, which follows the sign-in."""
    page = settings.app_base_url.rstrip("/") + "/settings/integrations"
    if principal is None:
        return RedirectResponse(f"{page}?oauth_error=signed_out", status.HTTP_303_SEE_OTHER)
    async with tenant_transaction(db, user_id=principal.user_id):
        state_id = await service.finish_oauth(
            db,
            user_id=principal.user_id,
            state=state,
            code=code,
            error=error,
            sealer=request.app.state.sealer,
            meta=meta,
        )
    if state_id is None:
        return RedirectResponse(f"{page}?oauth_error=invalid", status.HTTP_303_SEE_OTHER)
    return RedirectResponse(f"{page}?oauth={state_id}", status.HTTP_303_SEE_OTHER)


# --- sending the platform's stories to the tool (E8) ----------------------------------------


class ExportableOut(BaseModel):
    id: UUID
    req_key: str
    kind: Literal["user_story", "functional"]
    title: str
    criteria: int


class ExportableListOut(BaseModel):
    items: list[ExportableOut]


class IntegrationExportIn(RequestModel):
    requirement_ids: list[UUID] = Field(min_length=1, max_length=20)


class IntegrationExportOut(BaseModel):
    queued: int


@router.get("/projects/{project_id}/integration/exportable", response_model=ExportableListOut)
async def list_exportable(
    project_id: UUID, db: DbDep, principal: PrincipalDep
) -> ExportableListOut:
    """The stories and functional requirements the bound tool does not have yet."""
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        require(access, ProjectPermission.VIEW)
        rows = await service.exportable(db, project_id)
    return ExportableListOut(items=[ExportableOut.model_validate(r) for r in rows])


@router.post(
    "/projects/{project_id}/integration/export",
    response_model=IntegrationExportOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def export(
    project_id: UUID, body: IntegrationExportIn, db: DbDep, principal: PrincipalDep, meta: MetaDep
) -> IntegrationExportOut:
    """``project:manage_sources``: create these requirements as items in the bound tool."""
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        queued = await service.queue_export(
            db, access, requirement_ids=body.requirement_ids, user_id=principal.user_id, meta=meta
        )
    return IntegrationExportOut(queued=queued)


# --- instant updates through webhooks (E9) --------------------------------------------------


class WebhookOut(BaseModel):
    url: str = Field(description="Shown once: paste it into the tool's webhook settings")
    created_at: datetime


@router.post(
    "/projects/{project_id}/integration/webhook",
    response_model=WebhookOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_webhook(
    project_id: UUID, db: DbDep, principal: PrincipalDep, settings: SettingsDep, meta: MetaDep
) -> WebhookOut:
    """``project:manage_sources``: a new webhook URL, replacing any earlier one."""
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        url, created = await service.create_webhook(
            db, access, settings=settings, user_id=principal.user_id, meta=meta
        )
    return WebhookOut(url=url, created_at=created)


@router.delete("/projects/{project_id}/integration/webhook", status_code=status.HTTP_204_NO_CONTENT)
async def delete_webhook(
    project_id: UUID, db: DbDep, principal: PrincipalDep, meta: MetaDep
) -> Response:
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        await service.delete_webhook(db, access, user_id=principal.user_id, meta=meta)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.api_route(
    "/integrations/webhooks/{project_id}/{secret}",
    methods=["POST", "HEAD"],
    include_in_schema=False,
)
async def receive_webhook(
    project_id: UUID,
    secret: str,
    request: Request,
    db: DbDep,
) -> Response:
    """Called by the tool, without a session: the secret in the URL is the credential. A known
    URL queues a pull (202, or 200 for the ``HEAD`` some tools send first to check it); the
    body is never read. Anything else is 404, whatever was wrong."""
    unknown = Response(status_code=status.HTTP_404_NOT_FOUND)
    if not 20 <= len(secret) <= 100:
        return unknown
    limiter: TokenBucketLimiter = request.app.state.webhook_limiter
    if not limiter.hit(str(project_id)).allowed:
        raise problem(ProblemCode.RATE_LIMITED, 429, "Too many calls; the next pull is queued")
    async with tenant_transaction(db, user_id=None):
        org = await project_org(db, project_id)
    if org is None:
        return unknown
    async with tenant_transaction(db, user_id=None, org_id=org):
        heard = await service.receive_webhook(
            db, project_id, secret, check_only=request.method == "HEAD"
        )
    if not heard:
        return unknown
    if request.method == "HEAD":
        return Response(status_code=status.HTTP_200_OK)
    return Response(status_code=status.HTTP_202_ACCEPTED)


class WebhookRegistrationOut(BaseModel):
    queued: bool


@router.post(
    "/projects/{project_id}/integration/webhook/register",
    response_model=WebhookRegistrationOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def register_webhook(
    project_id: UUID, db: DbDep, principal: PrincipalDep, meta: MetaDep
) -> WebhookRegistrationOut:
    """``project:manage_sources``: register a new webhook in the bound tool (E12)."""
    async with tenant_transaction(db, user_id=principal.user_id):
        access = await load_access(db, user_id=principal.user_id, project_id=project_id)
        await service.queue_webhook_registration(db, access, user_id=principal.user_id, meta=meta)
    return WebhookRegistrationOut(queued=True)


# --- installing the GitHub App (E14) --------------------------------------------------------


class GitHubAppIn(RequestModel):
    name: str | None = Field(default=None, max_length=100)


@router.post(
    "/orgs/{org_id}/integrations/github-app",
    response_model=SignInStartOut,
    status_code=status.HTTP_201_CREATED,
)
async def start_github_app(
    org_id: UUID,
    db: DbDep,
    principal: PrincipalDep,
    settings: SettingsDep,
    meta: MetaDep,
    body: GitHubAppIn | None = None,
) -> SignInStartOut:
    """``org:manage_settings``: an installation under way; the browser goes to the app's
    installation page (``authorize_url``), followed like a sign-in."""
    async with tenant_transaction(db, user_id=principal.user_id):
        state_id, url = await service.start_github_app(
            db,
            user_id=principal.user_id,
            org_id=org_id,
            name=body.name if body else None,
            settings=settings,
            meta=meta,
        )
    return SignInStartOut(id=state_id, authorize_url=url)


@router.get("/integrations/github-app/callback", include_in_schema=False)
async def github_app_callback(
    request: Request,
    db: DbDep,
    settings: SettingsDep,
    meta: MetaDep,
    principal: Principal | None = Depends(_signed_in),  # noqa: B008 - FastAPI's way
    state: str = Query(default="", max_length=400),
    code: str | None = Query(default=None, max_length=4000),
    installation_id: int | None = Query(default=None, ge=1),
    setup_action: str | None = Query(default=None, max_length=40),
) -> RedirectResponse:
    """Where GitHub sends the person after installing the app: its Callback URL, since the app
    requests user authorization during installation (GitHub then disables the Setup URL)."""
    del setup_action  # install or update: the same checks either way
    page = settings.app_base_url.rstrip("/") + "/settings/integrations"
    if principal is None:
        return RedirectResponse(f"{page}?oauth_error=signed_out", status.HTTP_303_SEE_OTHER)
    async with tenant_transaction(db, user_id=principal.user_id):
        state_id = await service.finish_oauth(
            db,
            user_id=principal.user_id,
            state=state,
            code=code,
            error=None if installation_id else "no installation",
            sealer=request.app.state.sealer,
            meta=meta,
            installation_id=installation_id,
        )
    if state_id is None:
        return RedirectResponse(f"{page}?oauth_error=invalid", status.HTTP_303_SEE_OTHER)
    return RedirectResponse(f"{page}?oauth={state_id}", status.HTTP_303_SEE_OTHER)
