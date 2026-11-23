"""/api/v1/orgs/{org_id}/plugins: custom tools by plugin manifest (FR-PLG-03, P10 slice 4).

- ``GET`` (``org:view``): every installed version, newest first per plugin.
- ``POST`` (``org:manage_settings``) ``{manifest, token?}`` → ``201``: validated, its endpoints
  checked and its texts scanned for prompt injection at once; ``status`` is ``blocked`` or
  ``scanned``. ``token`` (the endpoint's bearer token) is sealed and never returned.
- ``POST /discover`` (``org:manage_settings``) ``{url, token?}``: what a remote MCP server offers,
  each tool checked and scanned, before anything is stored (the connect wizard); nothing is kept.
- ``POST /oauth`` (``org:manage_settings``) ``{url, client_id?, client_secret?, scope?}``: a sign-in
  to a server that asks for one; the answer's ``authorize_url`` is opened for the person.
  ``GET /oauth/{grant_id}`` follows it; ``GET /api/v1/plugins/oauth/callback`` is where the
  service sends the person back. An install then names it (``oauth_grant_id``, P10 slice 27).
- ``POST /{plugin_id}/activate`` ``{acknowledge_warnings}`` and ``POST /{plugin_id}/retire``.

See :mod:`aifp.agents.org_plugins`.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field, SecretStr

from aifp.agents import mcp_oauth, org_plugins, plugin_sign_in
from aifp.api.deps import (
    DbDep,
    MetaDep,
    PolicyDep,
    PrincipalDep,
    SettingsDep,
    current_principal,
)
from aifp.api.v1.schemas import RequestModel
from aifp.core.db import tenant_transaction
from aifp.core.errors import ProblemError
from aifp.iam.service import Principal

router = APIRouter(prefix="/orgs/{org_id}/plugins", tags=["plugins"])
# The sign-in's return address is the same for every organization (its state names one).
callback_router = APIRouter(tags=["plugins"])


class PluginInstallIn(RequestModel):
    manifest: dict[str, Any]
    token: SecretStr | None = None
    # A connected sign-in to the manifest's MCP server, instead of a token (P10 slice 27).
    oauth_grant_id: UUID | None = None


class PluginActivateIn(RequestModel):
    acknowledge_warnings: bool = False


class PluginDiscoverIn(RequestModel):
    """A remote MCP server to look at before installing it (the connect wizard)."""

    url: Annotated[str, Field(min_length=1, max_length=2048)]
    token: SecretStr | None = None
    timeout_s: Annotated[int, Field(ge=1, le=60)] = 15


class McpServerInfo(BaseModel):
    name: str
    title: str
    version: str


class ScanFindingOut(BaseModel):
    severity: str
    description: str
    line: int | None = None
    match: str = ""


class DiscoveredToolOut(BaseModel):
    name: str
    description: str
    input_schema: dict[str, Any]
    verdict: Literal["clean", "warning", "critical"]
    findings: list[ScanFindingOut]
    offerable: bool  # passes the install checks and the scan does not block it
    problem: str | None  # why it cannot be offered, when a check fails


class PluginDiscoverOut(BaseModel):
    host: str
    server: McpServerInfo
    tools: list[DiscoveredToolOut]
    roles: list[str]  # the agent roles its tools may be given to
    max_tools: int  # the most tools one plugin offers


class PluginOut(BaseModel):
    id: UUID
    name: str
    version: int
    manifest: dict[str, Any]
    sha256: str
    hosts: list[str]
    status: Literal["scanned", "blocked", "active", "retired"]
    scan: dict[str, Any]
    has_token: bool
    token_fingerprint: str | None
    oauth: bool  # its MCP server is called with a sign-in (P10 slice 27)
    tools: list[str]  # what agents call them: plugin.<plugin>.<tool>
    created_by: UUID | None
    created_at: datetime
    activated_by: UUID | None
    activated_at: datetime | None
    retired_at: datetime | None


class PluginListOut(BaseModel):
    items: list[PluginOut]


class PluginSignInIn(RequestModel):
    """A sign-in to a remote MCP server that asks for one. ``client_id`` (and ``client_secret``)
    for a service that registers no clients itself: an app the organization registered there,
    with the redirect URL the error names."""

    url: Annotated[str, Field(min_length=1, max_length=2048)]
    client_id: Annotated[str, Field(min_length=1, max_length=400)] | None = None
    client_secret: SecretStr | None = None
    scope: Annotated[str, Field(max_length=1000)] | None = None


class PluginSignInStartOut(BaseModel):
    grant_id: UUID
    authorize_url: str  # opened for the person (a popup); never followed by the api
    redirect_uri: str


class PluginSignInOut(BaseModel):
    id: UUID
    server_url: str
    issuer: str
    status: Literal["started", "exchanging", "connected", "failed"]
    error: str | None
    scope: str | None
    registered: bool  # the platform registered itself as a client (dynamic registration)
    token_expires_at: datetime | None
    created_at: datetime
    # What the server offers, found with the new tokens; set once connected.
    discovery: PluginDiscoverOut | None


def _out(plugin: org_plugins.OrgPlugin) -> PluginOut:
    values = {k: getattr(plugin, k) for k in org_plugins.OrgPlugin.__slots__}
    # The declared tools, then the MCP server's snapshot taken at install (P10 slice 6).
    server = plugin.manifest.get("mcp") or {}
    declared = [t["name"] for t in plugin.manifest.get("tools", [])]
    discovered = [t["name"] for t in server.get("discovered", [])]
    values["tools"] = [org_plugins.tool_name(plugin.name, n) for n in [*declared, *discovered]]
    return PluginOut.model_validate(values)


@router.get("", response_model=PluginListOut)
async def list_plugins(org_id: UUID, db: DbDep, principal: PrincipalDep) -> PluginListOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        found = await org_plugins.list_plugins(db, user_id=principal.user_id, org_id=org_id)
        return PluginListOut(items=[_out(p) for p in found])


@router.post("", response_model=PluginOut, status_code=status.HTTP_201_CREATED)
async def install_plugin(
    org_id: UUID,
    body: PluginInstallIn,
    request: Request,
    db: DbDep,
    principal: PrincipalDep,
    settings: SettingsDep,
    meta: MetaDep,
) -> PluginOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        installed = await org_plugins.install(
            db,
            user_id=principal.user_id,
            org_id=org_id,
            manifest=body.manifest,
            token=body.token.get_secret_value() if body.token is not None else None,
            sealer=request.app.state.sealer,
            meta=meta,
            allow_private=settings.allow_private_plugin_urls,
            oauth_grant_id=body.oauth_grant_id,
        )
        return _out(installed)


@router.post("/discover", response_model=PluginDiscoverOut)
async def discover_server(
    org_id: UUID,
    body: PluginDiscoverIn,
    db: DbDep,
    principal: PrincipalDep,
    settings: SettingsDep,
    meta: MetaDep,
) -> PluginDiscoverOut:
    """What a remote MCP server offers, checked and scanned tool by tool; nothing is stored."""
    async with tenant_transaction(db, user_id=principal.user_id):
        found = await org_plugins.inspect_server(
            db,
            user_id=principal.user_id,
            org_id=org_id,
            url=body.url,
            token=body.token.get_secret_value() if body.token is not None else None,
            meta=meta,
            timeout_s=body.timeout_s,
            allow_private=settings.allow_private_plugin_urls,
        )
        return PluginDiscoverOut.model_validate(found)


@router.post("/oauth", response_model=PluginSignInStartOut, status_code=status.HTTP_201_CREATED)
async def start_sign_in(
    org_id: UUID,
    body: PluginSignInIn,
    request: Request,
    db: DbDep,
    principal: PrincipalDep,
    settings: SettingsDep,
    meta: MetaDep,
) -> PluginSignInStartOut:
    """Start signing in to a server that asked for it (see :mod:`aifp.agents.plugin_sign_in`)."""
    async with tenant_transaction(db, user_id=principal.user_id):
        grant_id, url = await plugin_sign_in.start(
            db,
            user_id=principal.user_id,
            org_id=org_id,
            url=body.url,
            client_id=body.client_id,
            client_secret=(
                body.client_secret.get_secret_value() if body.client_secret is not None else None
            ),
            scope=body.scope,
            settings=settings,
            sealer=request.app.state.sealer,
            meta=meta,
            net=mcp_oauth.Network(allow_private=settings.allow_private_plugin_urls),
        )
    return PluginSignInStartOut(
        grant_id=grant_id, authorize_url=url, redirect_uri=mcp_oauth.redirect_uri(settings)
    )


@router.get("/oauth/{grant_id}", response_model=PluginSignInOut)
async def get_sign_in(
    org_id: UUID, grant_id: UUID, db: DbDep, principal: PrincipalDep
) -> PluginSignInOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        found = await plugin_sign_in.status(
            db, user_id=principal.user_id, org_id=org_id, grant_id=grant_id
        )
    return PluginSignInOut.model_validate(found)


async def _signed_in(
    request: Request, db: DbDep, settings: SettingsDep, policy: PolicyDep
) -> Principal | None:
    try:
        return await current_principal(request, db, settings, policy)
    except ProblemError:
        return None


@callback_router.get("/plugins/oauth/callback", include_in_schema=False)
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
    """Where the service sends the person back: the code is sealed for the worker, and the
    page that opened the sign-in follows it."""
    page = settings.app_base_url.rstrip("/") + mcp_oauth.RETURN_PATH
    if principal is None:
        return RedirectResponse(f"{page}?error=signed_out", status.HTTP_303_SEE_OTHER)
    async with tenant_transaction(db, user_id=principal.user_id):
        found = await plugin_sign_in.finish(
            db,
            user_id=principal.user_id,
            state=state,
            code=code,
            error=error,
            sealer=request.app.state.sealer,
            meta=meta,
        )
    if found is None:
        return RedirectResponse(f"{page}?error=invalid", status.HTTP_303_SEE_OTHER)
    return RedirectResponse(f"{page}?grant={found[1]}", status.HTTP_303_SEE_OTHER)


@router.post("/{plugin_id}/activate", response_model=PluginOut)
async def activate_plugin(
    org_id: UUID,
    plugin_id: UUID,
    db: DbDep,
    principal: PrincipalDep,
    meta: MetaDep,
    body: PluginActivateIn | None = None,
) -> PluginOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        active = await org_plugins.activate(
            db,
            user_id=principal.user_id,
            org_id=org_id,
            plugin_id=plugin_id,
            acknowledge_warnings=bool(body and body.acknowledge_warnings),
            meta=meta,
        )
        return _out(active)


@router.post("/{plugin_id}/retire", response_model=PluginOut)
async def retire_plugin(
    org_id: UUID, plugin_id: UUID, db: DbDep, principal: PrincipalDep, meta: MetaDep
) -> PluginOut:
    async with tenant_transaction(db, user_id=principal.user_id):
        retired = await org_plugins.retire(
            db, user_id=principal.user_id, org_id=org_id, plugin_id=plugin_id, meta=meta
        )
        return _out(retired)
