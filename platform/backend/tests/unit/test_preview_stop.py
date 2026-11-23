"""Stopping a preview service the local development backend runs: the preview drains the
process's error pipe while it runs, and the sandbox client reads what is left when it stops it.
Both reading the pipe at once made asyncio refuse the second reader ("read() called while
another coroutine is already waiting"), found by the full integration run on a loaded machine
(``test_preview.py``). The drain stops first now, and the output keeps both parts in order."""

from __future__ import annotations

import asyncio
from collections import deque
from types import SimpleNamespace
from typing import Any, cast
from uuid import uuid4

from aifp.preview.service import PreviewManager, _drain, _Running
from aifp.sandbox.client import ServiceHandle


class LocalClient:
    """Reads the rest of the pipe after the process is gone, as the local backend does; the end
    of the pipe arrives a moment later, as it does from a process that was just killed."""

    async def stop_service(self, handle: ServiceHandle) -> str:
        assert handle.process is not None
        stderr = cast(asyncio.StreamReader, handle.process.stderr)
        loop = asyncio.get_running_loop()
        loop.call_later(0.01, stderr.feed_data, b"last words\n")
        loop.call_later(0.02, stderr.feed_eof)
        return (await stderr.read()).decode()


async def test_the_drain_stops_before_the_client_reads_the_rest() -> None:
    stderr = asyncio.StreamReader()
    stderr.feed_data(b"started\n")
    process = SimpleNamespace(stderr=stderr, returncode=None)
    handle = ServiceHandle(name="backend", port=8000, process=cast(Any, process))
    running = _Running(handle, uuid4(), tail=deque(maxlen=200))
    running.drain = asyncio.create_task(_drain(stderr, running.tail))
    await asyncio.sleep(0)  # the drain reads the first line, then waits on the pipe
    assert list(running.tail) == ["started\n"]

    preview = uuid4()
    manager = PreviewManager(
        sessions=cast(Any, None),
        sandboxes=cast(Any, SimpleNamespace(client=LocalClient())),
        workspace=cast(Any, None),
    )
    manager._running[preview] = {"backend": running}
    output = await manager._stop_service(preview, cast(Any, None), {"name": "backend"})

    assert output == "started\nlast words\n"
    assert running.drain.done()
    assert preview not in manager._running or "backend" not in manager._running[preview]
