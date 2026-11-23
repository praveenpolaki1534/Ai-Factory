"""Calling an organization's plugin tools (FR-PLG-03, E10.7; P10 slice 5).

:func:`tools_for` reads the plugin tools a role has in an organization (its active plugins'
manifests). :class:`HttpPluginCaller` (the worker's, ``services["plugins"]``) makes a call:

1. the endpoint is checked again by the outbound rules (:mod:`aifp.core.netguard`), so a host
   that now resolves to a private address is refused (``plugin_endpoint_rejected``), and the
   connection goes only to the addresses that check returned (:mod:`aifp.core.pinned_http`), so
   a second, different DNS answer is never used;
2. the endpoint token, when the plugin has one, is unsealed with the system role and the worker's
   keyring (the api cannot read it) and sent as ``Authorization: Bearer``;
3. the request is ``POST`` ``{"tool", "input", "context": {organization_id, project_id, task_id,
   run_no, role}}``, with the tool's ``timeout_s``, no redirects followed, and the answer read up
   to ``MAX_RESPONSE_BYTES``;
4. a 2xx JSON answer is the result; anything else is a typed error (``plugin_unavailable``,
   ``plugin_error`` with the status, ``plugin_bad_response``).

A tool of the plugin's MCP server (FR-PLG-04) takes steps 1 and 2 the same way, then is a
``tools/call`` on the server (:mod:`aifp.agents.mcp_client`): its text content and structured
content are the result, and an MCP tool error is ``plugin_error``.

The gateway then scans the result and keeps it within the tool's ``max_result_bytes``
(:mod:`aifp.tools.plugin_tools`). Every call is in the attempt's tool audit like any tool call.
"""

from __future__ import annotations

import json
from typing import Any
from uuid import UUID

import httpx
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from aifp.agents import mcp_client, mcp_oauth, org_plugins, plugin_sign_in
from aifp.core.logging import get_logger
from aifp.core.netguard import UrlRejectedError, check_endpoint
from aifp.core.pinned_http import pinned_transport
from aifp.core.sealing import KeyRing, UnsealError
from aifp.tools.plugin_tools import PluginCallContext, PluginCallError, PluginToolSpec

log = get_logger(__name__)

MAX_RESPONSE_BYTES = 256 * 1024
USER_AGENT = "aifp-plugin-caller/1"


async def tools_for(session: AsyncSession, org_id: UUID, role: str) -> list[PluginToolSpec]:
    """The plugin tools ``role`` has in the organization (a tenant session)."""
    rows = await session.execute(
        text(
            "SELECT id, name, version, manifest, token_kek_id IS NOT NULL AS has_token, "
            "oauth_grant_id "
            "FROM org_plugins WHERE organization_id = :o AND status = 'active' ORDER BY name"
        ),
        {"o": org_id},
    )
    found: list[PluginToolSpec] = []
    for row in rows:
        server = row.manifest.get("mcp") or {}
        if role in server.get("roles", []):
            for tool in server.get("discovered", []):  # the snapshot taken at install
                found.append(
                    PluginToolSpec(
                        name=org_plugins.tool_name(row.name, tool["name"]),
                        description=str(tool["description"]),
                        input_schema=dict(tool["input_schema"]),
                        endpoint=str(server["url"]),
                        timeout_s=int(server.get("timeout_s", 15)),
                        max_result_bytes=int(server.get("max_result_bytes", 16 * 1024)),
                        plugin_id=row.id,
                        plugin=row.name,
                        plugin_version=int(row.version),
                        tool=str(tool["name"]),
                        has_token=bool(row.has_token),
                        kind="mcp",
                        oauth_grant_id=row.oauth_grant_id,
                    )
                )
        for tool in row.manifest.get("tools", []):
            if role not in tool.get("roles", []):
                continue
            found.append(
                PluginToolSpec(
                    name=org_plugins.tool_name(row.name, tool["name"]),
                    description=str(tool["description"]),
                    input_schema=dict(tool["input_schema"]),
                    endpoint=str(tool["endpoint"]),
                    timeout_s=int(tool.get("timeout_s", 15)),
                    max_result_bytes=int(tool.get("max_result_bytes", 16 * 1024)),
                    plugin_id=row.id,
                    plugin=row.name,
                    plugin_version=int(row.version),
                    tool=str(tool["name"]),
                    has_token=bool(row.has_token),
                )
            )
    return found


class HttpPluginCaller:
    def __init__(
        self,
        *,
        system_sessions: async_sessionmaker[AsyncSession] | None,
        keyring: KeyRing | None,
        allow_private: bool = False,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.system_sessions = system_sessions
        self.keyring = keyring
        self.allow_private = allow_private
        self.transport = transport

    async def _token(self, spec: PluginToolSpec, org_id: UUID) -> str | None:
        if spec.oauth_grant_id is not None:
            if self.system_sessions is None or self.keyring is None:
                msg = "this worker cannot read the plugin's sign-in"
                raise PluginCallError("plugin_unavailable", msg)
            try:
                return await plugin_sign_in.access_token(
                    self.system_sessions, self.keyring, org_id, spec.oauth_grant_id,
                    mcp_oauth.Network(allow_private=self.allow_private),
                )  # fmt: skip
            except plugin_sign_in.SignInExpiredError as exc:
                raise PluginCallError("plugin_unavailable", str(exc)) from None
        if not spec.has_token:
            return None
        if self.system_sessions is None or self.keyring is None:
            msg = "this worker cannot unseal the plugin's token"
            raise PluginCallError("plugin_unavailable", msg)
        async with self.system_sessions() as session, session.begin():
            row = (
                await session.execute(
                    text(
                        "SELECT token_ciphertext, token_nonce, token_wrapped_dek, token_kek_id "
                        "FROM org_plugins WHERE id = :id AND organization_id = :o"
                    ),
                    {"id": spec.plugin_id, "o": org_id},
                )
            ).one_or_none()
        if row is None or row.token_ciphertext is None:
            raise PluginCallError("plugin_unavailable", "the plugin's token is gone")
        try:
            return self.keyring.unseal(
                ciphertext=bytes(row.token_ciphertext),
                nonce=bytes(row.token_nonce),
                wrapped_dek=bytes(row.token_wrapped_dek),
                kek_id=int(row.token_kek_id),
                associated_data=org_plugins.token_aad(org_id, spec.plugin_id),
            )
        except UnsealError:
            log.warning("plugin.token_unsealable", plugin=spec.plugin)
            raise PluginCallError(
                "plugin_unavailable", "the plugin's token cannot be read"
            ) from None

    async def call(
        self, spec: PluginToolSpec, data: dict[str, Any], context: PluginCallContext
    ) -> Any:
        try:
            checked = await check_endpoint(
                spec.endpoint, allow_private=self.allow_private, resolver=org_plugins.resolve
            )
        except UrlRejectedError as exc:
            raise PluginCallError("plugin_endpoint_rejected", exc.message) from None
        token = await self._token(spec, context.organization_id)
        if spec.kind == "mcp":
            try:
                return await mcp_client.call(
                    checked, spec.tool, data, token=token, timeout_s=spec.timeout_s,
                    allow_private=self.allow_private,
                )  # fmt: skip
            except mcp_client.McpError as exc:
                code = "plugin_error" if exc.code == "plugin_error" else "plugin_unavailable"
                raise PluginCallError(code, exc.message) from None
        headers = {"User-Agent": USER_AGENT, "Content-Type": "application/json"}
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        body = {
            "tool": spec.tool,
            "input": data,
            "context": {
                "organization_id": str(context.organization_id),
                "project_id": str(context.project_id),
                "task_id": str(context.task_id),
                "run_no": context.run_no,
                "role": context.role,
            },
        }
        try:
            async with (
                httpx.AsyncClient(
                    timeout=spec.timeout_s,
                    follow_redirects=False,
                    transport=self.transport
                    or pinned_transport(checked, allow_private=self.allow_private),
                ) as client,
                client.stream("POST", checked.url, headers=headers, json=body) as response,
            ):
                raw = bytearray()
                async for chunk in response.aiter_bytes():
                    raw += chunk
                    if len(raw) > MAX_RESPONSE_BYTES:
                        raise PluginCallError(
                            "plugin_bad_response",
                            f"the answer is larger than {MAX_RESPONSE_BYTES} bytes",
                        )
                status = response.status_code
        except httpx.TimeoutException:
            raise PluginCallError(
                "plugin_unavailable", f"no answer within {spec.timeout_s} s"
            ) from None
        except httpx.HTTPError as exc:
            raise PluginCallError(
                "plugin_unavailable", f"the service could not be reached ({type(exc).__name__})"
            ) from None
        if not 200 <= status < 300:
            raise PluginCallError("plugin_error", f"the service answered {status}")
        try:
            return json.loads(bytes(raw).decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise PluginCallError("plugin_bad_response", "the answer is not JSON") from None
