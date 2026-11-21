"""/api/v1/orgs/{org_id}/plugins: custom tools by plugin manifest (FR-PLG-03, P10 slice 4).

- ``GET`` (``org:view``): every installed version, newest first per plugin.
- ``POST`` (``org:manage_settings``) ``{manifest, token?}`` → ``201``: validated, its endpoints
  checked and its texts scanned for prompt injection at once; ``status`` is ``blocked`` or
  ``scanned``. ``token`` (the endpoint's bearer token) is sealed and never returned.
- ``POST /{plugin_id}/activate`` ``{acknowledge_warnings}`` and ``POST /{plugin_id}/retire``.

See :mod:`aifp.agents.org_plugins`.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Request, status
from pydantic import BaseModel, SecretStr

from aifp.agents import org_plugins
from aifp.api.deps import DbDep, MetaDep, PrincipalDep, SettingsDep
from aifp.api.v1.schemas import RequestModel
from aifp.core.db import tenant_transaction

router = APIRouter(prefix="/orgs/{org_id}/plugins", tags=["plugins"])


class PluginInstallIn(RequestModel):
    manifest: dict[str, Any]
    token: SecretStr | None = None


class PluginActivateIn(RequestModel):
    acknowledge_warnings: bool = False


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
    tools: list[str]  # what agents call them: plugin.<plugin>.<tool>
    created_by: UUID | None
    created_at: datetime
    activated_by: UUID | None
    activated_at: datetime | None
    retired_at: datetime | None


class PluginListOut(BaseModel):
    items: list[PluginOut]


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
        )
        return _out(installed)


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
