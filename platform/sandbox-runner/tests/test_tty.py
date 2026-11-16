"""Terminals on the runner (08 §C2, 13 §4): a shell's input and output over signed requests,
with positions so nothing is lost or repeated, and limits per sandbox."""

from __future__ import annotations

import asyncio
from uuid import UUID, uuid4

from sandbox_runner.spec import container_name
from sandbox_runner.tty import MAX_BUFFER_CHARS, MAX_TTYS_PER_SANDBOX
from tests.test_runner import FakeEngine, Runner, spec

SANDBOX = UUID("01a1e30e-8635-7252-abbf-2a47db132367")


class FakeShell:
    """Echoes what it is sent, in upper case; ``exit`` ends it with code 3."""

    def __init__(self) -> None:
        self.output: asyncio.Queue[bytes] = asyncio.Queue()
        self.code: asyncio.Future[int] = asyncio.get_running_loop().create_future()
        self.output.put_nowait(b"$ ")

    async def write(self, data: bytes) -> None:
        if data.strip() == b"exit":
            self.finish(3)
        else:
            self.output.put_nowait(data.upper())

    def finish(self, code: int) -> None:
        if not self.code.done():
            self.code.set_result(code)
        self.output.put_nowait(b"")

    async def read(self, size: int) -> bytes:
        return await self.output.get()

    async def wait(self) -> int:
        return await self.code

    async def kill(self) -> None:
        self.finish(-9)


class TtyEngine(FakeEngine):
    def __init__(self) -> None:
        super().__init__()
        self.shells: list[FakeShell] = []
        self.attached: list[tuple[str, list[str], str, dict[str, str]]] = []

    async def attach(
        self, name: str, argv: list[str], *, workdir: str, env: dict[str, str]
    ) -> FakeShell:
        self.attached.append((name, argv, workdir, env))
        shell = FakeShell()
        self.shells.append(shell)
        return shell


async def runner() -> tuple[Runner, TtyEngine]:
    engine = TtyEngine()
    r = Runner(engine)
    created = await r.call("POST", "/v1/sandboxes", spec(sandbox_id=str(SANDBOX), kind="preview"))
    assert created.status_code == 201, created.text
    return r, engine


async def test_a_shell_is_opened_typed_into_read_and_closed() -> None:
    r, engine = await runner()
    base = f"/v1/sandboxes/{SANDBOX}/tty"
    tty = str(uuid4())
    opened = await r.call("POST", base, {"tty_id": tty, "cols": 100, "rows": 30})
    assert opened.status_code == 201, opened.text
    name, argv, workdir, env = engine.attached[0]
    assert (name, workdir, env) == (
        container_name(SANDBOX),
        "/workspace",
        {"TERM": "xterm-256color"},
    )
    # The pseudo-terminal is made inside the container, with the asked size.
    assert argv[:2] == ["script", "-qefc"]
    assert " 30 100 " in argv[2]
    assert argv[3] == "/dev/null"
    again = await r.call("POST", base, {"tty_id": tty, "cols": 100, "rows": 30})
    assert again.status_code == 201
    assert len(engine.attached) == 1  # the same terminal, not a second shell

    first = (await r.call("GET", f"{base}/{tty}?after=0&wait_s=2")).json()
    assert (first["data"], first["next"], first["closed"]) == ("$ ", 2, False)
    typed = await r.call("POST", f"{base}/{tty}/input", {"data": "ls\n"})
    assert typed.status_code == 200
    more = (await r.call("GET", f"{base}/{tty}?after=2&wait_s=2")).json()
    assert (more["data"], more["next"], more["missed"]) == ("LS\n", 5, 0)
    # Asking again from an earlier position returns the same characters: nothing is consumed.
    replay = (await r.call("GET", f"{base}/{tty}?after=0")).json()
    assert replay["data"] == "$ LS\n"
    idle = (await r.call("GET", f"{base}/{tty}?after=5&wait_s=0.2")).json()
    assert (idle["data"], idle["closed"]) == ("", False)  # nothing new: it waited, then answered

    resized = await r.call("POST", f"{base}/{tty}/resize", {"cols": 80, "rows": 24})
    assert resized.status_code == 200
    stty = engine.execs[-1][1]
    assert stty[:2] == ["sh", "-c"]
    assert stty[-2:] == ["24", "80"]

    await r.call("POST", f"{base}/{tty}/input", {"data": "exit\n"})
    ended = (await r.call("GET", f"{base}/{tty}?after=5&wait_s=2")).json()
    assert (ended["closed"], ended["exit_code"]) == (True, 3)
    refused = await r.call("POST", f"{base}/{tty}/input", {"data": "ls\n"})
    assert refused.status_code == 404  # the shell has ended
    closed = await r.call("DELETE", f"{base}/{tty}")
    assert closed.json()["closed"] is True


async def test_limits_unknown_terminals_and_a_destroyed_sandbox() -> None:
    r, engine = await runner()
    base = f"/v1/sandboxes/{SANDBOX}/tty"
    ids = [str(uuid4()) for _ in range(MAX_TTYS_PER_SANDBOX + 1)]
    for tty in ids[:MAX_TTYS_PER_SANDBOX]:
        assert (await r.call("POST", base, {"tty_id": tty})).status_code == 201
    full = await r.call("POST", base, {"tty_id": ids[-1]})
    assert full.status_code == 429  # too many shells in one sandbox

    assert (await r.call("GET", f"{base}/{uuid4()}")).status_code == 404
    other = f"/v1/sandboxes/{uuid4()}/tty/{ids[0]}"
    assert (await r.call("GET", other)).status_code == 404  # not that sandbox's terminal
    big = await r.call("POST", f"{base}/{ids[0]}/input", {"data": "x" * 5000})
    assert big.status_code == 422
    assert (await r.http.get(f"{base}/{ids[0]}")).status_code == 401  # unsigned

    # Output beyond what is kept: the reader is told how much it missed.
    shell = engine.shells[0]
    shell.output.put_nowait(b"y" * (MAX_BUFFER_CHARS + 10))
    late = (await r.call("GET", f"{base}/{ids[0]}?after=0&wait_s=2")).json()
    assert late["next"] == MAX_BUFFER_CHARS + 12
    assert late["missed"] == 12
    assert len(late["data"]) == MAX_BUFFER_CHARS

    destroyed = await r.call("DELETE", f"/v1/sandboxes/{SANDBOX}")
    assert destroyed.status_code == 200
    assert all(shell.code.done() for shell in engine.shells)  # the shells went with it
    assert (await r.call("GET", f"{base}/{ids[0]}")).status_code == 404


async def test_an_engine_without_interactive_commands_has_no_terminals() -> None:
    r = Runner(FakeEngine())
    await r.call("POST", "/v1/sandboxes", spec(sandbox_id=str(SANDBOX)))
    answer = await r.call("POST", f"/v1/sandboxes/{SANDBOX}/tty", {"tty_id": str(uuid4())})
    assert answer.status_code == 501
