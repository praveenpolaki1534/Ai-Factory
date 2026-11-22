"""The container engine behind the runner (ADR-005): the only code that talks to Docker.

:class:`DockerCli` drives the ``docker`` command line with argument arrays, never a shell. The
hardened ``docker run`` arguments come from :func:`sandbox_runner.spec.container_args`. Tests use
an in-memory engine with the same interface.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from dataclasses import dataclass, field
from typing import Protocol

log = logging.getLogger("sandbox_runner")
MAX_STREAM_BYTES = 1024 * 1024
CONTROL_TIMEOUT_S = 120.0
# Output still unread once the command ended is read for this long at most: a process the
# command left behind can hold the pipe open, and the caller (often under the manager's lock)
# must not wait for it.
DRAIN_TIMEOUT_S = 5.0


class EngineError(Exception):
    """A Docker operation failed; ``detail`` is for logs, not for tenants."""

    def __init__(self, message: str, detail: str = "") -> None:
        super().__init__(message)
        self.detail = detail


@dataclass(frozen=True, slots=True)
class Completed:
    exit_code: int | None  # None: the engine gave up waiting (host-side timeout)
    stdout: bytes
    stderr: bytes
    stdout_bytes: int
    stderr_bytes: int
    truncated: bool


@dataclass(frozen=True, slots=True)
class Container:
    name: str
    running: bool
    labels: dict[str, str] = field(default_factory=dict)
    state: str = ""  # Docker's State: created, running, exited, dead, ...; "" when not known

    @property
    def stopped(self) -> bool:
        """It ran and ended (``exited``, ``dead``). A ``created`` container is still starting,
        possibly another runner's, and is not stopped. Without a known state, not running."""
        if self.state:
            return self.state in {"exited", "dead"}
        return not self.running


def container_gone(output: bytes | str) -> bool:
    """Whether a ``docker exec`` or ``docker network connect`` failed because its container no
    longer exists or no longer runs: the Docker CLI's own error, never the command's output."""
    text = output.decode("utf-8", "replace") if isinstance(output, bytes) else output
    text = text.lstrip()
    return text.startswith("Error response from daemon:") and (
        "No such container" in text or "is not running" in text
    )


class Engine(Protocol):
    async def run(self, args: list[str]) -> None: ...

    async def run_once(self, args: list[str], timeout_s: float) -> Completed:
        """``docker run`` in the foreground: the container's exit and output, or no exit code
        when it ran past ``timeout_s`` (then it is killed)."""
        ...

    async def remove(self, name: str) -> None: ...

    async def containers(self) -> list[Container]: ...

    async def ensure_network(self, name: str) -> None: ...

    async def remove_network(self, name: str) -> None: ...

    async def list_networks(self) -> list[str]: ...

    async def ensure_volume(self, name: str, labels: dict[str, str]) -> None:
        """A named volume, created with ``labels`` when it does not exist yet."""
        ...

    async def network_connect(self, network: str, name: str) -> None: ...

    async def network_disconnect(self, network: str, name: str) -> None: ...

    async def exec(
        self,
        name: str,
        argv: list[str],
        *,
        workdir: str,
        env: dict[str, str],
        stdin: bytes | None = None,
        timeout_s: float,
        detach: bool = False,
    ) -> Completed: ...


class _Output:
    """One stream's output: up to :data:`MAX_STREAM_BYTES` kept, and the size it had in all.
    Filled as it is read, so what was read is still there when the reading is cut short."""

    def __init__(self) -> None:
        self.kept: list[bytes] = []
        self.size = self.total = 0

    def add(self, chunk: bytes) -> None:
        self.total += len(chunk)
        if self.size < MAX_STREAM_BYTES:
            self.kept.append(chunk[: MAX_STREAM_BYTES - self.size])
            self.size += len(self.kept[-1])

    def result(self) -> tuple[bytes, int]:
        return b"".join(self.kept), self.total


async def _read(
    stream: asyncio.StreamReader | None, into: _Output | None = None
) -> tuple[bytes, int]:
    output = into if into is not None else _Output()
    if stream is not None:
        while chunk := await stream.read(65536):
            output.add(chunk)
    return output.result()


def _kill(process: asyncio.subprocess.Process) -> None:
    if process.returncode is None:
        with contextlib.suppress(ProcessLookupError):
            process.kill()


class AttachedProcess:
    """The ``docker exec`` behind an interactive command."""

    def __init__(self, process: asyncio.subprocess.Process) -> None:
        self.process = process

    async def write(self, data: bytes) -> None:
        if self.process.stdin is None or self.process.returncode is not None:
            raise EngineError("the command has ended")
        self.process.stdin.write(data)
        with contextlib.suppress(BrokenPipeError, ConnectionResetError):
            await self.process.stdin.drain()

    async def read(self, size: int) -> bytes:
        return await self.process.stdout.read(size) if self.process.stdout is not None else b""

    async def wait(self) -> int:
        return await self.process.wait()

    async def kill(self) -> None:
        if self.process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                self.process.kill()
            await self.process.wait()


class DockerCli:
    def __init__(self, binary: str = "docker") -> None:
        self.binary = binary

    async def _run(
        self, args: list[str], *, stdin: bytes | None = None, timeout_s: float = CONTROL_TIMEOUT_S
    ) -> Completed:
        process = await asyncio.create_subprocess_exec(
            self.binary,
            *args,
            stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out_buffer, err_buffer = _Output(), _Output()
        readers = asyncio.gather(
            _read(process.stdout, out_buffer), _read(process.stderr, err_buffer)
        )
        code: int | None
        try:
            if stdin is not None and process.stdin is not None:
                process.stdin.write(stdin)
                with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                    await process.stdin.drain()
                process.stdin.close()
            try:
                code = await asyncio.wait_for(process.wait(), timeout_s)
            except TimeoutError:
                _kill(process)
                await process.wait()
                code = None
        except BaseException:
            # Cancelled: the caller gave up (a destroy that stopped waiting for this command, a
            # request that went away). The docker process must not outlive it.
            _kill(process)
            readers.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await readers  # the readers end at once; nothing is left pending
            raise
        try:
            await asyncio.wait_for(readers, DRAIN_TIMEOUT_S)
        except TimeoutError:
            log.warning(
                "docker %s: output still open %.0fs after it ended; kept what was read",
                args[0] if args else "",
                DRAIN_TIMEOUT_S,
            )
        (out, out_total), (err, err_total) = out_buffer.result(), err_buffer.result()
        return Completed(
            code,
            out,
            err,
            out_total,
            err_total,
            out_total > MAX_STREAM_BYTES or err_total > MAX_STREAM_BYTES,
        )

    async def attach(
        self, name: str, argv: list[str], *, workdir: str, env: dict[str, str]
    ) -> AttachedProcess:
        """An interactive command in the container: its input and output stay open (the
        terminal, :mod:`sandbox_runner.tty`)."""
        args = ["exec", "--interactive", "--workdir", workdir]
        for key, value in env.items():
            args += ["--env", f"{key}={value}"]
        process = await asyncio.create_subprocess_exec(
            self.binary,
            *args,
            name,
            *argv,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        return AttachedProcess(process)

    async def _control(self, args: list[str]) -> str:
        done = await self._run(args)
        if done.exit_code != 0:
            raise EngineError(f"docker {args[0]} failed", done.stderr.decode("utf-8", "replace"))
        return done.stdout.decode("utf-8", "replace")

    async def run(self, args: list[str]) -> None:
        await self._control(args)

    async def run_once(self, args: list[str], timeout_s: float) -> Completed:
        done = await self._run(args, timeout_s=timeout_s)
        if done.exit_code is None:  # past its time: the client died, the container may not
            name = args[args.index("--name") + 1] if "--name" in args else None
            if name is not None:
                with contextlib.suppress(EngineError):
                    await self.remove(name)
        return done

    async def remove(self, name: str) -> None:
        done = await self._run(["rm", "--force", "--volumes", name])
        if done.exit_code != 0 and b"No such container" not in done.stderr:
            raise EngineError("docker rm failed", done.stderr.decode("utf-8", "replace"))

    async def containers(self) -> list[Container]:
        out = await self._control(
            [
                "ps",
                "--all",
                "--no-trunc",
                "--filter",
                "label=aifp.sandbox",
                "--format",
                "{{json .}}",
            ]
        )
        found: list[Container] = []
        for line in out.splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            labels = dict(
                item.split("=", 1) for item in str(row.get("Labels", "")).split(",") if "=" in item
            )
            state = str(row.get("State") or "")
            found.append(Container(str(row["Names"]), state == "running", labels, state))
        return found

    async def ensure_network(self, name: str) -> None:
        done = await self._run(["network", "inspect", name])
        if done.exit_code == 0:
            return
        await self._control(
            [
                "network",
                "create",
                "--driver",
                "bridge",
                "--internal",
                "--label",
                "aifp.network=1",
                name,
            ]
        )

    async def memory_mb(self) -> int | None:
        """The memory the engine can give containers (``docker info``'s ``MemTotal``: the Docker
        Desktop VM's on Windows and macOS), in MiB; None when it cannot be read."""
        done = await self._run(["info", "--format", "{{.MemTotal}}"], timeout_s=30)
        text = done.stdout.decode("utf-8", "replace").strip()
        if done.exit_code != 0 or not text.isdigit():
            return None
        return int(text) // (1024 * 1024)

    async def ensure_volume(self, name: str, labels: dict[str, str]) -> None:
        # Idempotent: creating a volume that exists returns it unchanged, labels and all.
        args = ["volume", "create"]
        for key, value in labels.items():
            args += ["--label", f"{key}={value}"]
        await self._control([*args, name])

    async def list_networks(self) -> list[str]:
        """The networks this runner's kind creates (label ``aifp.network``), by name."""
        out = await self._control(
            ["network", "ls", "--filter", "label=aifp.network", "--format", "{{.Name}}"]
        )
        return [line.strip() for line in out.splitlines() if line.strip()]

    async def remove_network(self, name: str) -> None:
        done = await self._run(["network", "rm", name])
        if done.exit_code != 0 and b"not found" not in done.stderr:
            raise EngineError("docker network rm failed", done.stderr.decode("utf-8", "replace"))

    async def network_connect(self, network: str, name: str) -> None:
        await self._control(["network", "connect", network, name])

    async def network_disconnect(self, network: str, name: str) -> None:
        done = await self._run(["network", "disconnect", "--force", network, name])
        if done.exit_code != 0 and b"is not connected" not in done.stderr:
            raise EngineError(
                "docker network disconnect failed", done.stderr.decode("utf-8", "replace")
            )

    async def exec(
        self,
        name: str,
        argv: list[str],
        *,
        workdir: str,
        env: dict[str, str],
        stdin: bytes | None = None,
        timeout_s: float,
        detach: bool = False,
    ) -> Completed:
        args = ["exec", "--workdir", workdir]
        if detach:
            args.append("--detach")
        elif stdin is not None:
            args.append("--interactive")
        for key, value in env.items():
            args += ["--env", f"{key}={value}"]
        return await self._run([*args, name, *argv], stdin=stdin, timeout_s=timeout_s)
