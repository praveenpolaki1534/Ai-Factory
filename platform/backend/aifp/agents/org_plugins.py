"""Organization plugins: custom tools by manifest (FR-PLG-03, E10.7; P10 slice 4; migration 0037).

A plugin manifest (modelled on the CLI's ``schemas/extension.schema.json``: a name, a version, a
description, and here ``tools``) declares tools an organization's agents may call, each with:

- ``name`` (the agent sees ``plugin.<plugin>.<tool>``), ``description`` and ``input_schema``
  (JSON Schema, an object);
- ``endpoint``: an https URL the tool's input is POSTed to (:mod:`aifp.agents.plugin_calls`);
- ``roles``: the agent roles that get it; ``timeout_s`` and ``max_result_bytes``.

Installing (``org:manage_settings``) validates all of it before anything is stored:

1. the manifest's shape (unknown keys refused), each tool's input schema (a valid JSON Schema of
   type ``object``, at most 8 KiB) and each role (a platform agent role);
2. each endpoint by the platform's outbound rules (:mod:`aifp.core.netguard`: https, a DNS name,
   no credentials, query or fragment, and no private, loopback or reserved address); it is
   checked again before every call;
3. a strict prompt-injection scan of every text a model will read (descriptions and schemas):
   a critical finding stores the version ``blocked``, never to be activated;
4. an optional endpoint token, sealed (05 §1.1); the api cannot read it back.

A plugin may instead (or as well) name a remote MCP server (``mcp``, FR-PLG-04, P10 slice 6):
its tools are discovered when the plugin is installed (:mod:`aifp.agents.mcp_client`), cut to the
manifest's ``tools`` allowlist when it has one, and validated, scanned and stored like declared
tools; agents only ever see that snapshot, and a tool the server added later is never offered.

A person then activates a version (acknowledging any scan warnings), which retires the active
one; versions are never edited. Every step is audited.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.agents import mcp_client
from aifp.core.errors import FieldError, ProblemCode, conflict, field_error, not_found, problem
from aifp.core.ids import uuid7
from aifp.core.netguard import Resolver, UrlRejectedError, check_endpoint, system_resolver
from aifp.core.sealing import Sealer, aad
from aifp.iam import audit
from aifp.iam.audit import RequestMeta
from aifp.iam.policy import OrgPermission
from aifp.iam.service import now_utc, require_org
from aifp.security.injection_scan import scan_text

TABLE = "org_plugins"
TOKEN_PURPOSE = "plugin_endpoint_token"  # noqa: S105 - the sealing purpose label, not a secret
MAX_SCHEMA_BYTES = 8 * 1024
TOOL_PREFIX = "plugin"
MCP_TOOL = r"^[A-Za-z0-9_-]{1,40}$"  # the MCP tool names a plugin can offer
MAX_MCP_TOOLS = 20
# How endpoint hosts are resolved (a module attribute, looked up at each check, so tests can
# give their own).
resolve: Resolver = system_resolver
_COLUMNS = (
    "id, name, version, manifest, encode(manifest_sha256, 'hex') AS sha256, hosts, status, scan, "
    "token_kek_id IS NOT NULL AS has_token, token_fingerprint, "
    "oauth_grant_id IS NOT NULL AS oauth, created_by, created_at, activated_by, activated_at, "
    "retired_at"
)


class PluginTool(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{1,40}$")]
    description: Annotated[str, Field(min_length=1, max_length=1000)]
    input_schema: dict[str, Any]
    endpoint: Annotated[str, Field(min_length=1, max_length=2048)]
    roles: Annotated[list[Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{1,62}$")]],
                     Field(min_length=1, max_length=16)]  # fmt: skip
    timeout_s: Annotated[int, Field(ge=1, le=60)] = 15
    max_result_bytes: Annotated[int, Field(ge=1024, le=65536)] = 16 * 1024


class McpServer(BaseModel):
    """A remote MCP server (streamable HTTP) whose tools the plugin offers."""

    model_config = ConfigDict(extra="forbid")

    url: Annotated[str, Field(min_length=1, max_length=2048)]
    roles: Annotated[list[Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{1,62}$")]],
                     Field(min_length=1, max_length=16)]  # fmt: skip
    # Only these of the server's tools (all of them when absent).
    tools: Annotated[list[Annotated[str, Field(pattern=MCP_TOOL)]], Field(max_length=20)] | None = (
        None
    )
    timeout_s: Annotated[int, Field(ge=1, le=60)] = 15
    max_result_bytes: Annotated[int, Field(ge=1024, le=65536)] = 16 * 1024


class PluginManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{1,30}$")]
    version: Annotated[str, Field(min_length=1, max_length=40)]
    description: Annotated[str, Field(max_length=2000)] = ""
    tools: Annotated[list[PluginTool], Field(max_length=20)] = []
    mcp: McpServer | None = None

    @model_validator(mode="after")
    def _something(self) -> PluginManifest:
        if not self.tools and self.mcp is None:
            msg = "a plugin declares tools, an MCP server, or both"
            raise ValueError(msg)
        return self

    @field_validator("tools")
    @classmethod
    def _unique_tools(cls, tools: list[PluginTool]) -> list[PluginTool]:
        names = [t.name for t in tools]
        if len(set(names)) != len(names):
            msg = "tool names must be unique"
            raise ValueError(msg)
        return tools


@dataclass(frozen=True, slots=True)
class OrgPlugin:
    id: UUID
    name: str
    version: int
    manifest: dict[str, Any]
    sha256: str
    hosts: list[str]
    status: str
    scan: dict[str, Any]
    has_token: bool
    token_fingerprint: str | None
    oauth: bool  # calls its MCP server with a sign-in (plugin_oauth_grants), not a pasted token
    created_by: UUID | None
    created_at: datetime
    activated_by: UUID | None
    activated_at: datetime | None
    retired_at: datetime | None


def tool_name(plugin: str, tool: str) -> str:
    """What an agent calls a plugin tool (``plugin.<plugin>.<tool>``)."""
    return f"{TOOL_PREFIX}.{plugin}.{tool}"


def token_aad(org_id: UUID, plugin_id: UUID) -> bytes:
    return aad(organization_id=org_id, table=TABLE, record_id=plugin_id, purpose=TOKEN_PURPOSE)


def _row(row: Any) -> OrgPlugin:
    values = {k: getattr(row, k) for k in OrgPlugin.__slots__}
    values["hosts"] = list(values["hosts"] or [])
    return OrgPlugin(**values)


async def _get(session: AsyncSession, org_id: UUID, plugin_id: UUID) -> OrgPlugin:
    row = (
        await session.execute(
            text(
                f"SELECT {_COLUMNS} FROM org_plugins "  # noqa: S608 - constants only
                "WHERE organization_id = :o AND id = :id FOR UPDATE"
            ),
            {"o": org_id, "id": plugin_id},
        )
    ).one_or_none()
    if row is None:
        raise not_found()
    return _row(row)


def _manifest(raw: dict[str, Any]) -> PluginManifest:
    try:
        return PluginManifest.model_validate(raw)
    except ValidationError as exc:
        errors = tuple(
            FieldError(
                loc=("body", "manifest", *(str(p) for p in e["loc"])),
                msg=str(e["msg"]),
                type=str(e["type"]),
            )
            for e in exc.errors()[:20]
        )
        raise problem(ProblemCode.VALIDATION_FAILED, 422, errors=errors) from None


def _schema_problem(schema: dict[str, Any]) -> tuple[str, str] | None:
    """Why a tool's input schema cannot be offered (message, reason), or None."""
    if len(json.dumps(schema)) > MAX_SCHEMA_BYTES:
        return f"At most {MAX_SCHEMA_BYTES} bytes", "too_large"
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:
        return f"Not a valid JSON Schema: {exc.message}", "schema"
    if schema.get("type") != "object":
        return 'The input must be a JSON object ("type": "object")', "schema"
    return None


def _check_schema(schema: dict[str, Any], *, where: str) -> None:
    found = _schema_problem(schema)
    if found is not None:
        raise field_error(where, *found)


async def agent_roles(session: AsyncSession) -> set[str]:
    """The platform's agent roles: who a plugin's tools may be offered to."""
    return {
        str(r)
        for (r,) in await session.execute(
            text("SELECT DISTINCT role FROM agent_definitions WHERE organization_id IS NULL")
        )
    }


def _model_text(manifest: PluginManifest, discovered: list[dict[str, Any]]) -> str:
    """Every text of the manifest a model will read, for the scan."""
    parts = [manifest.description]
    for tool in manifest.tools:
        parts += [tool.name, tool.description, json.dumps(tool.input_schema, sort_keys=True)]
    for found in discovered:
        parts += [found["name"], found["description"], json.dumps(found["input_schema"])]
    return "\n".join(parts)


async def _discover(
    server: McpServer,
    token: str | None,
    *,
    allow_private: bool,
    listed: list[dict[str, Any]] | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    """The MCP server's tools, cut to the allowlist and validated like declared tools. With
    ``listed`` (what a sign-in found, P10 slice 27) the server is not asked again: the api
    cannot read a sign-in's token."""
    try:
        checked = await check_endpoint(server.url, allow_private=allow_private, resolver=resolve)
    except UrlRejectedError as exc:
        raise field_error("manifest.mcp.url", exc.message, exc.reason) from None
    if listed is None:
        try:
            listed = await mcp_client.discover(
                checked, token=token, timeout_s=server.timeout_s, allow_private=allow_private
            )
        except mcp_client.McpError as exc:
            raise field_error("manifest.mcp.url", exc.message, exc.code) from None
    listed = [{k: t[k] for k in ("name", "description", "input_schema")} for t in listed]
    if server.tools is not None:
        wanted = set(server.tools)
        missing = sorted(wanted - {t["name"] for t in listed})
        if missing:
            raise field_error(
                "manifest.mcp.tools", f"Not offered by the server: {', '.join(missing)}",
                "unknown_tool",
            )  # fmt: skip
        listed = [t for t in listed if t["name"] in wanted]
    if not listed:
        raise field_error("manifest.mcp", "The MCP server offers no tools", "no_tools")
    if len(listed) > MAX_MCP_TOOLS:
        raise field_error(
            "manifest.mcp.tools", f"The server offers {len(listed)} tools; list at most "
            f"{MAX_MCP_TOOLS} in tools", "too_many",
        )  # fmt: skip
    for found in listed:
        if not re.fullmatch(MCP_TOOL, found["name"]):
            raise field_error(
                "manifest.mcp.tools", f"The tool name {found['name']!r} cannot be offered; "
                "leave it out of tools", "tool_name",
            )  # fmt: skip
        found["description"] = found["description"][:1000]
        _check_schema(found["input_schema"], where=f"manifest.mcp.{found['name']}")
    return checked.host, listed


def evaluate_tools(listed: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each tool a server offers, checked as an install checks it and scanned on its own:
    ``verdict`` and ``findings`` of the scan, ``offerable`` (it passes the checks and the scan
    does not block it) and ``problem`` (why a check failed)."""
    tools: list[dict[str, Any]] = []
    for found in listed:
        name = found["name"]
        schema = found["input_schema"]
        problem_found = (
            (f"The name {name!r} cannot be offered (letters, digits, _ and - only)", "tool_name")
            if not re.fullmatch(MCP_TOOL, name)
            else _schema_problem(schema)
        )
        description = found["description"][:1000]
        scanned = scan_text("\n".join([name, description, json.dumps(schema)]), strict=True)
        tools.append(
            {
                "name": name,
                "description": description,
                "input_schema": schema,
                "verdict": scanned.verdict,
                "findings": [f.as_json() for f in scanned.findings],
                "offerable": problem_found is None and scanned.verdict != "critical",
                "problem": problem_found[0] if problem_found else None,
            }
        )
    return tools


async def inspect_server(
    session: AsyncSession,
    *,
    user_id: UUID,
    org_id: UUID,
    url: str,
    token: str | None,
    meta: RequestMeta,
    timeout_s: int = 15,
    allow_private: bool = False,
) -> dict[str, Any]:
    """What a remote MCP server offers, before anything is stored: the connect wizard's Discover
    step. The URL is checked by the outbound rules, the server's tools are listed with the given
    token, and each tool is checked as an install would check it and scanned on its own, so a
    person picks the tools to offer knowing which can be. Nothing is kept; the call is audited
    (it reaches out with a credential). ``auth_required`` (with the server's challenge) means
    the server asks for sign-in."""
    await require_org(session, user_id, org_id, OrgPermission.MANAGE_SETTINGS)
    try:
        checked = await check_endpoint(url, allow_private=allow_private, resolver=resolve)
    except UrlRejectedError as exc:
        raise field_error("url", exc.message, exc.reason) from None
    try:
        server, listed = await mcp_client.inspect(
            checked, token=token, timeout_s=timeout_s, allow_private=allow_private
        )
    except mcp_client.McpError as exc:
        raise field_error("url", exc.message, exc.code) from None
    tools = evaluate_tools(listed)
    await audit.record(
        session,
        action="org.plugin_discover",
        meta=meta,
        actor_id=user_id,
        organization_id=org_id,
        target_type="organization",
        target_id=org_id,
        details={"host": checked.host, "tools": len(tools), "token": token is not None},
    )
    return {
        "host": checked.host,
        "server": server,
        "tools": tools,
        "roles": sorted(await agent_roles(session)),
        "max_tools": MAX_MCP_TOOLS,
    }


async def list_plugins(session: AsyncSession, *, user_id: UUID, org_id: UUID) -> list[OrgPlugin]:
    await require_org(session, user_id, org_id, OrgPermission.VIEW)
    rows = await session.execute(
        text(
            f"SELECT {_COLUMNS} FROM org_plugins WHERE organization_id = :o "  # noqa: S608
            "ORDER BY name, version DESC"
        ),
        {"o": org_id},
    )
    return [_row(r) for r in rows]


async def install(
    session: AsyncSession,
    *,
    user_id: UUID,
    org_id: UUID,
    manifest: dict[str, Any],
    token: str | None,
    sealer: Sealer | None,
    meta: RequestMeta,
    allow_private: bool = False,
    oauth_grant_id: UUID | None = None,
) -> OrgPlugin:
    """Validate, scan and store a new version of the plugin the manifest names. With
    ``oauth_grant_id`` its MCP server is called with that sign-in (P10 slice 27): the sign-in
    must be connected to the same server, and its discovery is the version's snapshot."""
    await require_org(session, user_id, org_id, OrgPermission.MANAGE_SETTINGS)
    parsed = _manifest(manifest)
    hosts: set[str] = set()
    known = await agent_roles(session)
    for index, tool in enumerate(parsed.tools):
        _check_schema(tool.input_schema, where=f"manifest.tools.{index}.input_schema")
        if len(tool_name(parsed.name, tool.name).replace(".", "__")) > 64:
            raise field_error(f"manifest.tools.{index}.name", "Too long with the plugin name")
        unknown = sorted(set(tool.roles) - known)
        if unknown:
            raise field_error(
                f"manifest.tools.{index}.roles", f"Not agent roles: {', '.join(unknown)}",
                "unknown_role",
            )  # fmt: skip
        try:
            checked = await check_endpoint(
                tool.endpoint, allow_private=allow_private, resolver=resolve
            )
        except UrlRejectedError as exc:
            raise field_error(f"manifest.tools.{index}.endpoint", exc.message, exc.reason) from None
        hosts.add(checked.host)
    if token is not None and sealer is None:
        raise field_error("token", "Credential sealing is not configured on this server")
    discovered: list[dict[str, Any]] = []
    if parsed.mcp is not None:
        unknown = sorted(set(parsed.mcp.roles) - known)
        if unknown:
            raise field_error("manifest.mcp.roles", f"Not agent roles: {', '.join(unknown)}",
                              "unknown_role")  # fmt: skip
        found_by_sign_in = None
        if oauth_grant_id is not None:
            found_by_sign_in = await _sign_in_snapshot(session, org_id, oauth_grant_id, parsed)
        host, discovered = await _discover(
            parsed.mcp, token, allow_private=allow_private, listed=found_by_sign_in
        )
        hosts.add(host)
    elif oauth_grant_id is not None:
        raise field_error("oauth_grant_id", "A sign-in is for a plugin's MCP server", "invalid")
    if oauth_grant_id is not None and token is not None:
        raise field_error("token", "Give a token or a sign-in, not both", "invalid")

    result = scan_text(_model_text(parsed, discovered), strict=True)
    scan = {
        "verdict": result.verdict,
        "findings": [f.as_json() for f in result.findings],
        "scanned_at": now_utc().isoformat(),
    }
    status = "blocked" if result.verdict == "critical" else "scanned"
    version = int(
        await session.scalar(
            text(
                "SELECT COALESCE(max(version), 0) + 1 FROM org_plugins "
                "WHERE organization_id = :o AND name = :n"
            ),
            {"o": org_id, "n": parsed.name},
        )
        or 1
    )
    plugin_id = uuid7()
    stored = parsed.model_dump(mode="json")
    if parsed.mcp is not None:
        stored["mcp"]["discovered"] = discovered  # the snapshot agents are offered
    body = json.dumps(stored, sort_keys=True)
    sealed = (
        sealer.seal(token, token_aad(org_id, plugin_id))
        if token is not None and sealer is not None
        else None
    )
    await session.execute(
        text(
            "INSERT INTO org_plugins (id, organization_id, name, version, manifest, "
            "manifest_sha256, hosts, status, scan, token_ciphertext, token_nonce, "
            "token_wrapped_dek, token_kek_id, token_fingerprint, oauth_grant_id, created_by) "
            "VALUES (:id, :o, :n, :v, CAST(:m AS jsonb), :sha, :hosts, :s, CAST(:scan AS jsonb), "
            ":ct, :nonce, :dek, :kek, :fp, :grant, :u)"
        ),
        {
            "id": plugin_id,
            "o": org_id,
            "n": parsed.name,
            "v": version,
            "m": body,
            "sha": hashlib.sha256(body.encode("utf-8")).digest(),
            "hosts": sorted(hosts),
            "s": status,
            "scan": json.dumps(scan),
            "ct": sealed.ciphertext if sealed else None,
            "nonce": sealed.nonce if sealed else None,
            "dek": sealed.wrapped_dek if sealed else None,
            "kek": sealed.kek_id if sealed else None,
            "fp": sealed.fingerprint if sealed else None,
            "grant": oauth_grant_id,
            "u": user_id,
        },
    )
    await audit.record(
        session,
        action="org.plugin_install",
        meta=meta,
        actor_id=user_id,
        organization_id=org_id,
        target_type="org_plugin",
        target_id=plugin_id,
        details={
            "name": parsed.name,
            "version": version,
            "tools": len(parsed.tools) + len(discovered),
            "mcp_tools": [t["name"] for t in discovered],
            "hosts": sorted(hosts),
            "verdict": result.verdict,
            "findings": len(result.findings),
            "status": status,
            "token": sealed is not None,
            "oauth": oauth_grant_id is not None,
        },
    )
    return await _get(session, org_id, plugin_id)


SIGN_IN_FRESH_S = 3600  # how old a sign-in's discovery may be for an install to use it


async def _sign_in_snapshot(
    session: AsyncSession, org_id: UUID, grant_id: UUID, manifest: PluginManifest
) -> list[dict[str, Any]]:
    """The tools a connected sign-in found on the manifest's server (see :func:`install`)."""
    assert manifest.mcp is not None
    row = (
        await session.execute(
            text(
                "SELECT status, server_url, discovery, discovered_at > now() - "
                "make_interval(secs => :fresh) AS fresh FROM plugin_oauth_grants "
                "WHERE organization_id = :o AND id = :id"
            ),
            {"o": org_id, "id": grant_id, "fresh": SIGN_IN_FRESH_S},
        )
    ).one_or_none()
    if row is None or row.status != "connected":
        raise field_error("oauth_grant_id", "The sign-in is not complete: sign in again", "invalid")
    if row.server_url.rstrip("/") != manifest.mcp.url.rstrip("/"):
        raise field_error("oauth_grant_id", "The sign-in is for another server", "invalid")
    if not row.fresh:
        raise field_error(
            "oauth_grant_id",
            "The sign-in's look at the server is over an hour old: sign in again",
            "stale",
        )
    return list((row.discovery or {}).get("tools") or [])


async def activate(
    session: AsyncSession,
    *,
    user_id: UUID,
    org_id: UUID,
    plugin_id: UUID,
    acknowledge_warnings: bool,
    meta: RequestMeta,
) -> OrgPlugin:
    await require_org(session, user_id, org_id, OrgPermission.MANAGE_SETTINGS)
    plugin = await _get(session, org_id, plugin_id)
    if plugin.status == "blocked":
        raise conflict(
            "The scan found prompt injection in this version; it cannot be activated",
            ProblemCode.INVALID_STATE_TRANSITION,
        )
    if plugin.status == "active":
        return plugin
    if plugin.status == "retired":
        raise conflict("A retired version cannot be activated again; install a new version")
    if plugin.scan.get("verdict") == "warning" and not acknowledge_warnings:
        raise problem(
            ProblemCode.VALIDATION_FAILED,
            422,
            "The scan found warnings: review them and activate with acknowledge_warnings",
        )
    replaced = await session.scalar(
        text(
            "UPDATE org_plugins SET status = 'retired', retired_at = now() "
            "WHERE organization_id = :o AND name = :n AND status = 'active' RETURNING version"
        ),
        {"o": org_id, "n": plugin.name},
    )
    await session.execute(
        text(
            "UPDATE org_plugins SET status = 'active', activated_by = :u, activated_at = now() "
            "WHERE id = :id"
        ),
        {"u": user_id, "id": plugin_id},
    )
    await audit.record(
        session,
        action="org.plugin_activate",
        meta=meta,
        actor_id=user_id,
        organization_id=org_id,
        target_type="org_plugin",
        target_id=plugin_id,
        details={
            "name": plugin.name,
            "version": plugin.version,
            "replaced_version": replaced,
            "warnings_acknowledged": plugin.scan.get("verdict") == "warning",
        },
    )
    return await _get(session, org_id, plugin_id)


async def retire(
    session: AsyncSession, *, user_id: UUID, org_id: UUID, plugin_id: UUID, meta: RequestMeta
) -> OrgPlugin:
    await require_org(session, user_id, org_id, OrgPermission.MANAGE_SETTINGS)
    plugin = await _get(session, org_id, plugin_id)
    if plugin.status != "retired":
        await session.execute(
            text("UPDATE org_plugins SET status = 'retired', retired_at = now() WHERE id = :id"),
            {"id": plugin_id},
        )
        await audit.record(
            session,
            action="org.plugin_retire",
            meta=meta,
            actor_id=user_id,
            organization_id=org_id,
            target_type="org_plugin",
            target_id=plugin_id,
            details={"name": plugin.name, "version": plugin.version},
        )
    return await _get(session, org_id, plugin_id)
