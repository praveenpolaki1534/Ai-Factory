"""Plugin tools in the tool gateway (FR-PLG-03, P10 slice 5).

An organization's active plugins add tools to the roles they name (:mod:`aifp.agents.org_plugins`).
The gateway treats them as untrusted, outward calls:

- the input is validated against the tool's own JSON Schema (``invalid_input`` otherwise);
- the call goes through a :class:`PluginCaller` (the worker's, :mod:`aifp.agents.plugin_calls`),
  which checks the endpoint again, adds its sealed token and POSTs the input;
- the result is untrusted text from outside: scanned for prompt injection, and withheld from the
  model when the scan finds something critical; issued credentials in it are hidden; it is cut
  to the tool's ``max_result_bytes``.

This module holds the types, so the gateway does not depend on the agents layer.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol
from uuid import UUID

from aifp.llm.types import ToolSpec


@dataclass(frozen=True, slots=True)
class PluginToolSpec:
    name: str  # plugin.<plugin>.<tool>
    description: str
    input_schema: dict[str, Any]
    endpoint: str
    timeout_s: int
    max_result_bytes: int
    plugin_id: UUID
    plugin: str
    plugin_version: int
    tool: str
    has_token: bool
    kind: str = "http"  # http: POST to the endpoint; mcp: tools/call on the MCP server
    # The MCP server's sign-in (plugin_oauth_grants) the call's access token comes from, P10 s27.
    oauth_grant_id: UUID | None = None

    def llm_spec(self) -> ToolSpec:
        return ToolSpec(self.name, f"[{self.plugin} plugin] {self.description}", self.input_schema)


@dataclass(frozen=True, slots=True)
class PluginCallContext:
    organization_id: UUID
    project_id: UUID
    task_id: UUID
    run_no: int
    role: str


class PluginCallError(Exception):
    """A plugin call that did not give a result; ``code`` becomes the tool error's code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class PluginCaller(Protocol):
    async def call(
        self, spec: PluginToolSpec, data: dict[str, Any], context: PluginCallContext
    ) -> Any: ...
