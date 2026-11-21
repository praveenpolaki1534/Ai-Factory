"""The Docker CLI's process handling, without Docker: a cancelled call kills its ``docker``
process, and output a leftover process keeps open is read for a bounded time only. Either one
could otherwise hold a caller (often under the manager's lock) forever."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from sandbox_runner import engine as engine_module
from sandbox_runner.engine import DockerCli


class FakeProcess:
    """An ``asyncio.subprocess.Process`` with its streams and exit in the test's hands."""

    def __init__(self) -> None:
        self.stdin = None
        self.stdout = asyncio.StreamReader()
        self.stderr = asyncio.StreamReader()
        self.returncode: int | None = None
        self.killed = False
        self._ended = asyncio.Event()

    def end(self, code: int) -> None:
        self.returncode = code
        self._ended.set()

    async def wait(self) -> int:
        await self._ended.wait()
        assert self.returncode is not None
        return self.returncode

    def kill(self) -> None:
        self.killed = True
        self.end(-9)


def spawning(monkeypatch: pytest.MonkeyPatch, process: FakeProcess) -> None:
    async def spawn(*args: Any, **kwargs: Any) -> FakeProcess:
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)


async def test_a_cancelled_call_kills_its_docker_process(monkeypatch: pytest.MonkeyPatch) -> None:
    process = FakeProcess()
    spawning(monkeypatch, process)
    call = asyncio.create_task(DockerCli()._run(["exec", "box", "npm", "ci"], timeout_s=60))
    await asyncio.sleep(0.05)
    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call
    assert process.killed


async def test_output_held_open_after_the_command_ended_is_read_for_a_bounded_time(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(engine_module, "DRAIN_TIMEOUT_S", 0.1)
    process = FakeProcess()
    spawning(monkeypatch, process)
    process.stdout.feed_data(b"added 312 packages\n")
    process.stderr.feed_eof()
    process.end(0)  # it exited; a process it started still holds stdout open (no end of file)

    with caplog.at_level("WARNING", logger="sandbox_runner"):
        done = await asyncio.wait_for(DockerCli()._run(["exec", "box", "npm", "ci"]), 3)
    assert done.exit_code == 0
    assert done.stdout == b"added 312 packages\n"
    assert done.stdout_bytes == len(done.stdout)
    assert not process.killed
    assert "output still open" in caplog.text
