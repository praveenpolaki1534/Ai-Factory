"""A Claude Code session as the model side of an attempt (the ``claude_session`` agent backend).

The API backend makes one provider call per turn through the LLM gateway and pays per token. This
backend opens one Claude Code session per attempt through the Claude Agent SDK, which runs the
``claude`` CLI as a child process of the worker. The session is billed to the account the CLI is
signed in with (``claude login`` on the worker host, or ``AIFP_CLAUDE_SESSION_TOKEN`` from
``claude setup-token``), so a Max plan's included usage is spent instead of API credits.

What the session may do is decided here, not by the CLI:

- **No built-in tools.** ``tools=[]`` removes Bash, Edit, Read, WebFetch and the rest. The model
  gets only the platform's tools, served by an in-process MCP server, so every call still goes
  through the :class:`~aifp.tools.gateway.ToolGateway` (leases, path policy, audit, sandbox).
- **No host settings.** ``setting_sources=[]`` and ``strict_mcp_config``: the worker user's
  ``CLAUDE.md``, hooks, plugins and MCP servers are not loaded.
- **An empty working directory.** The CLI never sees the project's worktree.
- **No API key.** ``ANTHROPIC_API_KEY`` and ``ANTHROPIC_AUTH_TOKEN`` are blanked for the child, so
  a key in the worker's environment cannot turn the session into per-token billing.

:class:`SessionBackend` is the seam the runtime depends on; tests script it without a CLI.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import shutil
import tempfile
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol, get_args

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    ClaudeSDKError,
    RateLimitEvent,
    ResultMessage,
    SdkMcpTool,
    TextBlock,
    ToolUseBlock,
    create_sdk_mcp_server,
)

from aifp.core.logging import get_logger
from aifp.llm.adapters.anthropic import provider_tool_name
from aifp.llm.types import (
    AuthError,
    Effort,
    ProviderUnavailable,
    QuotaExhausted,
    ToolSpec,
    Usage,
)

log = get_logger(__name__)
SERVER = "aifp"
PREFIX = f"mcp__{SERVER}__"
EFFORTS = frozenset(get_args(Effort))
CLOSE_TIMEOUT_S = 10.0
PROVIDER = "claude_session"
SYNTHETIC = "<synthetic>"  # the model name on messages the CLI writes itself (errors, notices)
# A structured answer may take a few turns: the CLI asks again when the output fails the schema.
STRUCTURED_TURNS = 8
AUTH_HINT = (
    "the Claude session is not signed in: run `claude login` as the worker's user, or set "
    "AIFP_CLAUDE_SESSION_TOKEN (from `claude setup-token`)"
)
# organizations.settings key: "api" or "claude_session". Unset: sessions, where the worker
# offers them (AIFP_AGENT_BACKEND=claude_session).
ORG_SETTING = "agent_backend"
SESSION = "claude_session"
# The model a session runs for each routing tier (06 §6.4) when the operator pinned none
# (AIFP_CLAUDE_SESSION_MODEL), as Claude Code aliases: most roles are t2 work for the balanced
# model; planning, architecture and security, and the third attempt of a task, get the strongest.
TIER_MODELS = {"t1_light": "haiku", "t2_balanced": "sonnet", "t3_reasoning": "opus"}


def session_tool_name(name: str) -> str:
    """``fs.apply_patch`` as the session's model sees it: ``mcp__aifp__fs__apply_patch``."""
    return PREFIX + provider_tool_name(name)


@dataclass(frozen=True, slots=True)
class SessionSpec:
    system: str
    prompt: str
    tools: tuple[ToolSpec, ...]
    effort: str | None = None
    tier: str | None = None  # the routed tier: picks the model (TIER_MODELS) unless one is pinned


@dataclass(frozen=True, slots=True)
class ToolUse:
    id: str
    name: str  # canonical dotted name
    input: dict[str, Any]


@dataclass(frozen=True, slots=True)
class Turn:
    """One assistant message, or one part of it: the CLI sends a message's blocks separately
    under the same ``message_id``, each carrying the usage the message started with: its output
    tokens are a snapshot taken before most of them were written (the load test of P10 slice 19
    saw 6 of 637). The session's own total comes with :class:`TurnEnd`."""

    message_id: str | None
    model: str
    text: tuple[str, ...] = ()
    tool_uses: tuple[ToolUse, ...] = ()
    usage: Usage | None = None
    error: str | None = None  # authentication_failed, billing_error, rate_limit, ...


@dataclass(frozen=True, slots=True)
class LimitHit:
    """The CLI reported a usage window as rejected. Only a notice: requests can still be served
    (another window, extra usage), so a session stops on the refused request itself, an
    assistant error ``rate_limit``. The notice supplies the window and reset time."""

    kind: str | None = None  # five_hour, seven_day, ...
    resets_at: int | None = None  # unix seconds


@dataclass(frozen=True, slots=True)
class TurnEnd:
    """The model stopped and waits for input (or the session failed)."""

    is_error: bool = False
    detail: str | None = None
    api_status: int | None = None
    usage: Usage | None = None  # the result's usage: the turn's real total since the last one


SessionEvent = Turn | LimitHit | TurnEnd
# A picture beside a tool's result: (media type, base64 data).
Picture = tuple[str, str]
# (canonical tool name, input) -> (result text, is_error, picture or None)
ToolHandler = Callable[[str, dict[str, Any]], Awaitable[tuple[str, bool, Picture | None]]]


class SessionError(Exception):
    """The session could not be started or broke: the CLI is missing, not signed in, or died."""


@dataclass(frozen=True, slots=True)
class StructuredAnswer:
    """One JSON answer from a one-shot session (planning, triage, extraction, classification)."""

    text: str  # the JSON document
    model: str | None
    usage: Usage | None
    latency_ms: int


def prompt_file(cwd: str, system: str) -> dict[str, str]:
    """The system prompt as a file for the CLI. On the command line a long prompt (a playbook
    plus project memory) passes Windows' 32 767-character limit and the CLI cannot start."""
    path = Path(cwd) / "system-prompt.md"
    path.write_text(system, encoding="utf-8")
    return {"type": "file", "path": str(path)}


def served_model(model: str | None) -> str | None:
    """The model a message came from; ``None`` for the CLI's own notices (``<synthetic>``)."""
    return model if model and model != SYNTHETIC else None


def limit_message(kind: str | None, resets_at: int | None) -> str:
    resets = (
        f"; it resets at {datetime.fromtimestamp(resets_at, UTC):%Y-%m-%d %H:%M} UTC"
        if resets_at
        else ""
    )
    return f"The Claude account reached its usage limit ({kind or 'plan'}){resets}"


class LiveSession(Protocol):
    def events(self) -> AsyncIterator[SessionEvent]: ...

    async def send(self, text: str) -> None:
        """Another user message, after a :class:`TurnEnd`."""
        ...

    async def interrupt(self) -> None: ...


class SessionBackend(Protocol):
    def open(
        self, spec: SessionSpec, call_tool: ToolHandler
    ) -> AbstractAsyncContextManager[LiveSession]: ...


def _usage(raw: dict[str, Any] | None) -> Usage | None:
    """Usage as the CLI reports it. Cache writes are split by TTL when it says (the CLI writes
    its system prompt to the 1-hour cache); otherwise they count as 5-minute writes."""
    if not raw:
        return None
    written = int(raw.get("cache_creation_input_tokens") or 0)
    found = raw.get("cache_creation")
    split: dict[str, Any] = found if isinstance(found, dict) else {}
    hour = int(split.get("ephemeral_1h_input_tokens") or 0)
    five = int(split.get("ephemeral_5m_input_tokens") or 0) if split else written
    return Usage(
        input_tokens=int(raw.get("input_tokens") or 0),
        output_tokens=int(raw.get("output_tokens") or 0),
        cache_read_input_tokens=int(raw.get("cache_read_input_tokens") or 0),
        cache_write_input_tokens=written,
        cache_write_5m_tokens=five,
        cache_write_1h_tokens=hour,
    )


class _Live:
    def __init__(self, client: ClaudeSDKClient, canonical: dict[str, str]) -> None:
        self._client = client
        self._canonical = canonical

    async def events(self) -> AsyncIterator[SessionEvent]:
        try:
            async for message in self._client.receive_messages():
                if isinstance(message, AssistantMessage):
                    if message.parent_tool_use_id is not None:
                        continue
                    yield Turn(
                        message_id=message.message_id,
                        model=message.model,
                        text=tuple(b.text for b in message.content if isinstance(b, TextBlock)),
                        tool_uses=tuple(
                            ToolUse(b.id, self._canonical.get(b.name, b.name), dict(b.input))
                            for b in message.content
                            if isinstance(b, ToolUseBlock)
                        ),
                        usage=_usage(message.usage),
                        error=message.error,
                    )
                elif isinstance(message, RateLimitEvent):
                    info = message.rate_limit_info
                    if info.status == "rejected":
                        yield LimitHit(kind=info.rate_limit_type, resets_at=info.resets_at)
                elif isinstance(message, ResultMessage):
                    detail = message.result or "; ".join(message.errors or []) or message.subtype
                    yield TurnEnd(
                        is_error=message.is_error,
                        detail=detail if message.is_error else None,
                        api_status=message.api_error_status,
                        usage=_usage(message.usage),
                    )
        except ClaudeSDKError as exc:
            raise SessionError(f"{type(exc).__name__}: {exc}") from exc

    async def send(self, text: str) -> None:
        try:
            await self._client.query(text)
        except ClaudeSDKError as exc:
            raise SessionError(f"{type(exc).__name__}: {exc}") from exc

    async def interrupt(self) -> None:
        await self._client.interrupt()


@dataclass(frozen=True, slots=True)
class ClaudeCodeBackend:
    """Sessions of the ``claude`` CLI through the Claude Agent SDK."""

    model: str | None = None  # pinned for every session; None: the routed tier's model
    oauth_token: str | None = None  # from `claude setup-token`; None: the host's `claude login`
    cli_path: str | None = None  # None: the SDK's bundled CLI, or `claude` on PATH

    def model_for(self, tier: str | None) -> str | None:
        """The pinned model, else the tier's (:data:`TIER_MODELS`); ``None`` (the account's
        default) for a tier the table does not name."""
        return self.model or TIER_MODELS.get(tier or "")

    def _options(self, spec: SessionSpec, call_tool: ToolHandler, cwd: str) -> ClaudeAgentOptions:
        def served(tool: ToolSpec) -> SdkMcpTool[Any]:
            async def handler(arguments: dict[str, Any]) -> dict[str, Any]:
                text, is_error, picture = await call_tool(tool.name, arguments)
                content: list[dict[str, Any]] = [{"type": "text", "text": text}]
                if picture is not None:  # design.view's or browser.check's picture
                    content.append({"type": "image", "data": picture[1], "mimeType": picture[0]})
                return {"content": content, "is_error": is_error}

            return SdkMcpTool(
                name=provider_tool_name(tool.name),
                description=tool.description,
                input_schema=tool.input_schema,
                handler=handler,
            )

        return ClaudeAgentOptions(
            system_prompt=prompt_file(cwd, spec.system),  # type: ignore[arg-type]
            tools=[],
            mcp_servers={
                SERVER: create_sdk_mcp_server(SERVER, tools=[served(t) for t in spec.tools])
            },
            allowed_tools=[session_tool_name(t.name) for t in spec.tools],
            strict_mcp_config=True,
            permission_mode="dontAsk",
            setting_sources=[],
            cwd=cwd,
            cli_path=self.cli_path,
            model=self.model_for(spec.tier),
            effort=spec.effort if spec.effort in EFFORTS else None,  # type: ignore[arg-type]
            env=self._env(),
        )

    def _env(self) -> dict[str, str]:
        env = {"ANTHROPIC_API_KEY": "", "ANTHROPIC_AUTH_TOKEN": ""}
        if self.oauth_token:
            env["CLAUDE_CODE_OAUTH_TOKEN"] = self.oauth_token
        return env

    async def answer(
        self,
        *,
        system: str,
        prompt: str,
        schema: dict[str, Any],
        effort: str | None = None,
        tier: str | None = None,
    ) -> StructuredAnswer:
        """One JSON answer that matches ``schema``, from a session with no tools at all.

        Raises the gateway's error types, so callers handle a session like a provider:
        :class:`QuotaExhausted` (the plan's usage limit; the run pauses), :class:`AuthError`
        (not signed in) and :class:`ProviderUnavailable` (the CLI failed; retried).
        """
        cwd = await asyncio.to_thread(tempfile.mkdtemp, prefix="aifp-session-")
        client = ClaudeSDKClient(
            ClaudeAgentOptions(
                system_prompt=prompt_file(cwd, system),  # type: ignore[arg-type]
                tools=[],
                strict_mcp_config=True,
                permission_mode="dontAsk",
                setting_sources=[],
                cwd=cwd,
                cli_path=self.cli_path,
                model=self.model_for(tier),
                effort=effort if effort in EFFORTS else None,  # type: ignore[arg-type]
                output_format={"type": "json_schema", "schema": schema},
                max_turns=STRUCTURED_TURNS,
                env=self._env(),
            )
        )
        started = time.perf_counter()
        model: str | None = None
        error: str | None = None
        limit: tuple[str | None, int | None] | None = None
        result: ResultMessage | None = None
        try:
            await client.connect()
            await client.query(prompt)
            async for message in client.receive_response():
                if isinstance(message, AssistantMessage):
                    model = served_model(message.model) or model
                    error = message.error or error
                elif isinstance(message, RateLimitEvent):
                    info = message.rate_limit_info
                    if info.status == "rejected":
                        limit = (info.rate_limit_type, info.resets_at)
                elif isinstance(message, ResultMessage):
                    result = message
        except (ClaudeSDKError, OSError) as exc:
            msg = f"{PROVIDER}: {type(exc).__name__}: {exc}"[:1000]
            raise ProviderUnavailable(msg, provider=PROVIDER) from exc
        finally:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(client.disconnect(), CLOSE_TIMEOUT_S)
            await asyncio.to_thread(shutil.rmtree, cwd, ignore_errors=True)
        status = result.api_error_status if result is not None else None
        detail = ""
        if result is not None and result.is_error:
            detail = (result.result or "; ".join(result.errors or []) or result.subtype)[:800]
        if error in {"rate_limit", "billing_error"} or status == 429:
            msg = (
                limit_message(*limit)
                if limit is not None
                else f"The Claude account has no usage left: {detail or error}"
            )
            raise QuotaExhausted(msg, provider=PROVIDER, model=model)
        if error == "authentication_failed" or status in {401, 403}:
            raise AuthError(f"{PROVIDER}: {AUTH_HINT}", provider=PROVIDER, model=model)
        if result is None:
            msg = f"{PROVIDER}: the session ended without a result"
            raise ProviderUnavailable(msg, provider=PROVIDER, model=model)
        if result.is_error or result.structured_output is None:
            msg = f"{PROVIDER}: no structured answer ({detail or result.subtype})"
            raise ProviderUnavailable(msg, provider=PROVIDER, model=model)
        if model is None and result.model_usage:
            model = next(iter(result.model_usage))
        return StructuredAnswer(
            text=json.dumps(result.structured_output, ensure_ascii=False),
            model=model,
            usage=_usage(result.usage),
            latency_ms=round((time.perf_counter() - started) * 1000),
        )

    @asynccontextmanager
    async def open(self, spec: SessionSpec, call_tool: ToolHandler) -> AsyncIterator[LiveSession]:
        cwd = await asyncio.to_thread(tempfile.mkdtemp, prefix="aifp-session-")
        client = ClaudeSDKClient(self._options(spec, call_tool, cwd))
        try:
            try:
                await client.connect()
                await client.query(spec.prompt)
            except (ClaudeSDKError, OSError) as exc:
                raise SessionError(f"{type(exc).__name__}: {exc}") from exc
            yield _Live(client, {session_tool_name(t.name): t.name for t in spec.tools})
        finally:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(client.disconnect(), CLOSE_TIMEOUT_S)
            await asyncio.to_thread(shutil.rmtree, cwd, ignore_errors=True)
