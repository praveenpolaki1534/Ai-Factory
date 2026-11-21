"""A client for remote MCP servers (FR-PLG-04, E10.7; P10 slice 6).

An organization's plugin may name a remote MCP server (streamable HTTP) instead of, or next to,
plain endpoints (:mod:`aifp.agents.org_plugins`). Two operations, each in its own MCP session with
the plugin's bearer token and an overall time limit:

- :func:`discover`: the server's tools (name, description, input schema), when the plugin is
  installed; the platform keeps that snapshot, scanned, and agents only ever see it;
- :func:`call`: ``tools/call`` for one tool; the content blocks and any structured content come
  back, and an MCP tool error is a :class:`McpError`.

The connection is pinned to the addresses the endpoint check returned
(:mod:`aifp.core.pinned_http`), so a redirect to another host is refused. Servers on ``stdio``
(a local process) are not supported: they would need the sandbox runner.
"""

from __future__ import annotations

from typing import Any

import anyio
import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from aifp.core.netguard import CheckedUrl
from aifp.core.pinned_http import pinned_transport_v2


class McpError(Exception):
    """The server could not be reached, or the tool answered with an error."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _headers(token: str | None) -> dict[str, str]:
    headers = {"User-Agent": "aifp-mcp-client/1"}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _client(
    checked: CheckedUrl, token: str | None, timeout_s: float, *, allow_private: bool
) -> httpx2.AsyncClient:
    return httpx2.AsyncClient(
        headers=_headers(token),
        timeout=timeout_s,
        transport=pinned_transport_v2(checked, allow_private=allow_private),
    )


def _block(content: Any) -> dict[str, Any]:
    """One content block as plain data: text kept, other kinds named."""
    kind = getattr(content, "type", "unknown")
    if kind == "text":
        return {"type": "text", "text": str(getattr(content, "text", ""))}
    return {"type": str(kind)}  # images, audio, resources: not passed on to the model


async def discover(
    checked: CheckedUrl, *, token: str | None, timeout_s: float, allow_private: bool
) -> list[dict[str, Any]]:
    try:
        with anyio.fail_after(timeout_s):
            async with (
                _client(checked, token, timeout_s, allow_private=allow_private) as http,
                streamable_http_client(checked.url, http_client=http) as streams,
                ClientSession(streams[0], streams[1]) as session,
            ):
                await session.initialize()
                listed = await session.list_tools()
    except TimeoutError:
        raise McpError(
            "mcp_unavailable", f"the MCP server did not answer within {timeout_s} s"
        ) from None
    except Exception as exc:
        raise McpError(
            "mcp_unavailable", f"the MCP server could not be reached ({type(exc).__name__})"
        ) from None
    return [
        {
            "name": str(tool.name),
            "description": str(tool.description or ""),
            "input_schema": dict(tool.input_schema or {"type": "object"}),
        }
        for tool in listed.tools
    ]


async def call(
    checked: CheckedUrl,
    tool: str,
    arguments: dict[str, Any],
    *,
    token: str | None,
    timeout_s: float,
    allow_private: bool,
) -> dict[str, Any]:
    try:
        with anyio.fail_after(timeout_s):
            async with (
                _client(checked, token, timeout_s, allow_private=allow_private) as http,
                streamable_http_client(checked.url, http_client=http) as streams,
                ClientSession(streams[0], streams[1]) as session,
            ):
                await session.initialize()
                result = await session.call_tool(tool, arguments, read_timeout_seconds=timeout_s)
    except TimeoutError:
        raise McpError("mcp_unavailable", f"no answer within {timeout_s} s") from None
    except Exception as exc:
        raise McpError(
            "mcp_unavailable", f"the MCP server could not be reached ({type(exc).__name__})"
        ) from None
    blocks = [_block(c) for c in getattr(result, "content", None) or []]
    if getattr(result, "is_error", False):
        message = next((b["text"] for b in blocks if b.get("text")), "the tool failed")
        raise McpError("plugin_error", f"the MCP tool failed: {message[:300]}")
    answer: dict[str, Any] = {"content": blocks}
    structured = getattr(result, "structured_content", None)
    if structured is not None:
        answer["structured"] = structured
    return answer
