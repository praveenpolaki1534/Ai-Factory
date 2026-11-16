"""Interactive shells in a sandbox (08 §C2, 13 §4): the runner's half of the terminal.

A shell runs inside the sandbox container, under the sandbox's limits and without a network
unless the sandbox has one. The pseudo-terminal is made *inside* the container (``script``), so
the runner needs no terminal of its own and the shell behaves like one a person typed into.

The api talks to it with ordinary signed requests, like everything else on the runner:

- ``POST   /v1/sandboxes/{id}/tty``                 open a shell (``tty_id``, ``cols``, ``rows``)
- ``POST   /v1/sandboxes/{id}/tty/{tty_id}/input``   type into it
- ``POST   /v1/sandboxes/{id}/tty/{tty_id}/resize``  change the window size
- ``GET    /v1/sandboxes/{id}/tty/{tty_id}``         output after a position; waits for more
- ``DELETE /v1/sandboxes/{id}/tty/{tty_id}``         close it

Output is kept as text with a position, so a reader that asks again after a lost answer gets
the same characters. Only the last :data:`MAX_BUFFER_CHARS` are kept; a reader that fell further
behind is told how much it missed.
"""

from __future__ import annotations

import asyncio
import codecs
import contextlib
import time
from dataclasses import dataclass, field
from typing import Protocol
from uuid import UUID

from sandbox_runner.engine import EngineError
from sandbox_runner.manager import Capacity, NotFound, SandboxManager

MAX_TTYS_PER_SANDBOX = 2
MAX_BUFFER_CHARS = 1024 * 1024
MAX_INPUT_BYTES = 4096
MAX_WAIT_S = 25.0
SHELL = "bash"
# The window size is set and the terminal's device recorded before the shell starts: a later
# resize is `stty` on that device, which sends the shell SIGWINCH.
_START = 'stty rows "$1" cols "$2" 2>/dev/null; tty > "$3" 2>/dev/null; exec "$4" -i'
_RESIZE = 'stty -F "$(cat "$1")" rows "$2" cols "$3"'


class Attached(Protocol):
    """A running interactive command: bytes in, bytes out."""

    async def write(self, data: bytes) -> None: ...

    async def read(self, size: int) -> bytes:
        """The next output, or ``b""`` once the command has ended."""
        ...

    async def wait(self) -> int: ...

    async def kill(self) -> None: ...


class AttachEngine(Protocol):
    async def attach(
        self, name: str, argv: list[str], *, workdir: str, env: dict[str, str]
    ) -> Attached: ...


@dataclass
class TtyState:
    tty_id: UUID
    sandbox_id: UUID
    process: Attached
    device_file: str
    created_at: float = field(default_factory=time.time)
    text: str = ""  # the last MAX_BUFFER_CHARS characters of output
    start: int = 0  # position of text[0] in the whole output
    exit_code: int | None = None
    closed: bool = False
    changed: asyncio.Event = field(default_factory=asyncio.Event)
    reader: asyncio.Task[None] | None = None

    @property
    def end(self) -> int:
        return self.start + len(self.text)


class TtyManager:
    def __init__(self, manager: SandboxManager, engine: AttachEngine) -> None:
        self.manager = manager
        self.engine = engine
        self.ttys: dict[UUID, TtyState] = {}

    def _get(self, sandbox_id: UUID, tty_id: UUID) -> TtyState:
        state = self.ttys.get(tty_id)
        if state is None or state.sandbox_id != sandbox_id:
            raise NotFound("no such terminal")
        return state

    async def open(self, sandbox_id: UUID, tty_id: UUID, cols: int, rows: int) -> TtyState:
        known = self.ttys.get(tty_id)
        if known is not None:
            if known.sandbox_id != sandbox_id:
                raise NotFound("no such terminal")
            return known
        sandbox = self.manager.get(sandbox_id)
        if sandbox.status != "ready":
            raise NotFound("the sandbox is not running")
        live = [t for t in self.ttys.values() if t.sandbox_id == sandbox_id and not t.closed]
        if len(live) >= MAX_TTYS_PER_SANDBOX:
            raise Capacity("too many terminals are open in this sandbox")
        device_file = f"/tmp/.aifp-tty-{tty_id.hex}"  # noqa: S108 - the sandbox's own tmpfs
        command = f"sh -c '{_START}' aifp {rows} {cols} {device_file} {SHELL}"
        process = await self.engine.attach(
            sandbox.name,
            ["script", "-qefc", command, "/dev/null"],
            workdir="/workspace",
            env={"TERM": "xterm-256color"},
        )
        state = TtyState(tty_id, sandbox_id, process, device_file)
        state.reader = asyncio.create_task(self._read(state), name=f"tty-{tty_id}")
        self.ttys[tty_id] = state
        return state

    async def _read(self, state: TtyState) -> None:
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        try:
            while chunk := await state.process.read(8192):
                state.text += decoder.decode(chunk)
                extra = len(state.text) - MAX_BUFFER_CHARS
                if extra > 0:
                    state.text = state.text[extra:]
                    state.start += extra
                state.changed.set()
            state.exit_code = await state.process.wait()
        except (EngineError, OSError):
            state.exit_code = state.exit_code if state.exit_code is not None else -1
        finally:
            state.closed = True
            state.changed.set()

    async def write(self, sandbox_id: UUID, tty_id: UUID, data: str) -> None:
        state = self._get(sandbox_id, tty_id)
        raw = data.encode("utf-8")
        if len(raw) > MAX_INPUT_BYTES:
            raise ValueError("input is limited to 4 KiB per request")
        if state.closed:
            raise NotFound("the terminal has ended")
        await state.process.write(raw)

    async def resize(self, sandbox_id: UUID, tty_id: UUID, cols: int, rows: int) -> None:
        state = self._get(sandbox_id, tty_id)
        if state.closed:
            return
        sandbox = self.manager.get(sandbox_id)
        with contextlib.suppress(EngineError):
            await self.manager.engine.exec(
                sandbox.name,
                ["sh", "-c", _RESIZE, "aifp", state.device_file, str(rows), str(cols)],
                workdir="/workspace",
                env={},
                timeout_s=10,
            )

    async def read(
        self, sandbox_id: UUID, tty_id: UUID, after: int, wait_s: float
    ) -> tuple[str, int, int, TtyState]:
        """Output after position ``after``: (text, position after it, characters the reader
        missed because they were no longer kept, the terminal). Waits up to ``wait_s`` for
        output when there is none yet."""
        state = self._get(sandbox_id, tty_id)
        deadline = time.monotonic() + max(0.0, min(wait_s, MAX_WAIT_S))
        while state.end <= after and not state.closed:
            state.changed.clear()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(state.changed.wait(), remaining)
        missed = max(0, state.start - after)
        begin = max(after, state.start)
        return state.text[begin - state.start :], state.end, missed, state

    async def close(self, sandbox_id: UUID, tty_id: UUID) -> TtyState:
        state = self._get(sandbox_id, tty_id)
        await self._end(state)
        return state

    async def _end(self, state: TtyState) -> None:
        if not state.closed:
            with contextlib.suppress(EngineError, OSError, ProcessLookupError):
                await state.process.kill()
        if state.reader is not None:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await asyncio.wait_for(state.reader, 5)
        state.closed = True
        state.changed.set()

    async def forget_sandbox(self, sandbox_id: UUID) -> None:
        """The sandbox is going away, and its shells with it."""
        for tty_id, state in list(self.ttys.items()):
            if state.sandbox_id == sandbox_id:
                await self._end(state)
                del self.ttys[tty_id]
