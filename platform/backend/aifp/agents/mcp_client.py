"""A client for remote MCP servers (FR-PLG-04, E10.7; P10 slice 6).

An organization's plugin may name a remote MCP server (streamable HTTP) instead of, or next to,
plain endpoints (:mod:`aifp.agents.org_plugins`). Two operations, each in its own MCP session with
the plugin's bearer token and an overall time limit:

- :func:`discover`: the server's tools (name, description, input schema), when the plugin is
  installed; the platform keeps that snapshot, scanned, and agents only ever see it;
  :func:`inspect` also returns the server's own name, title and version (the connect wizard's
  Discover step, before anything is stored);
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
    """The server could not be reached, asks for sign-in (``auth_required``, with its
    ``WWW-Authenticate`` challenge), or the tool answered with an error."""

    def __init__(self, code: str, message: str, challenge: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.challenge = challenge


# A plain initialize request: sent only after a session failed, to read the HTTP status the
# client's error hides (a 401 surfaces as "Server returned an error response").
_PROBE = {
    "jsonrpc": "2.0",
    "id": 0,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "aifp-mcp-client", "version": "1"},
    },
}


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


async def _failure(
    checked: CheckedUrl, token: str | None, timeout_s: float, exc: Exception, *, allow_private: bool
) -> McpError:
    """Why a session failed: the server asks for sign-in (401 or 403 to a plain initialize), or
    it could not be reached."""
    try:
        async with _client(checked, token, timeout_s, allow_private=allow_private) as http:
            answer = await http.post(
                checked.url,
                json=_PROBE,
                headers={"Accept": "application/json, text/event-stream"},
            )
    except Exception:  # the probe is best effort: the session's error stands
        answer = None
    if answer is not None and answer.status_code in {401, 403}:
        rejected = "rejected the token" if token is not None else "asks for sign-in"
        return McpError(
            "auth_required",
            f"the MCP server {rejected} (HTTP {answer.status_code})",
            answer.headers.get("www-authenticate"),
        )
    return McpError(
        "mcp_unavailable", f"the MCP server could not be reached ({type(exc).__name__})"
    )


async def inspect(
    checked: CheckedUrl, *, token: str | None, timeout_s: float, allow_private: bool
) -> tuple[dict[str, str], list[dict[str, Any]]]:
    """The server's own description (``name``, ``title``, ``version``, from its initialize
    answer) and its tools."""
    try:
        with anyio.fail_after(timeout_s):
            async with (
                _client(checked, token, timeout_s, allow_private=allow_private) as http,
                streamable_http_client(checked.url, http_client=http) as streams,
                ClientSession(streams[0], streams[1]) as session,
            ):
                started = await session.initialize()
                listed = await session.list_tools()
    except TimeoutError:
        raise McpError(
            "mcp_unavailable", f"the MCP server did not answer within {timeout_s} s"
        ) from None
    except Exception as exc:
        raise await _failure(checked, token, timeout_s, exc, allow_private=allow_private) from None
    info = getattr(started, "server_info", None)
    server = {
        key: str(getattr(info, key, None) or "")[:200] for key in ("name", "title", "version")
    }
    tools = [
        {
            "name": str(tool.name),
            "description": str(tool.description or ""),
            "input_schema": dict(tool.input_schema or {"type": "object"}),
        }
        for tool in listed.tools
    ]
    return server, tools


async def discover(
    checked: CheckedUrl, *, token: str | None, timeout_s: float, allow_private: bool
) -> list[dict[str, Any]]:
    _, tools = await inspect(checked, token=token, timeout_s=timeout_s, allow_private=allow_private)
    return tools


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
