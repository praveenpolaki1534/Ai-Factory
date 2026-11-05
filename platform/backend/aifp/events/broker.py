"""Live fan-out of ``project_events`` notifications to SSE subscribers (03 §10, ADR-011).

One dedicated asyncpg connection per api process LISTENs on ``project_events``. A notification
carries only ``<project_id>:<event_id>`` and merely wakes the subscribers of that project; they then
read the rows through RLS in their own tenant transaction, so nothing crosses tenants here.
While the listener is disconnected, ``connected`` is False and subscribers poll instead.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Iterator
from typing import Any

import asyncpg

from aifp.core.logging import get_logger

log = get_logger(__name__)

CHANNEL = "project_events"


def asyncpg_dsn(sqlalchemy_url: str) -> str:
    """``postgresql+asyncpg://…`` -> ``postgresql://…`` for direct asyncpg connections."""
    scheme, sep, rest = sqlalchemy_url.partition("://")
    return f"{scheme.split('+', 1)[0]}{sep}{rest}"


class EventBroker:
    def __init__(self, dsn: str, *, reconnect_max_s: float = 10.0) -> None:
        self._dsn = dsn
        self._reconnect_max_s = reconnect_max_s
        self._subscribers: dict[str, set[asyncio.Event]] = {}
        self._task: asyncio.Task[None] | None = None
        self._connection: asyncpg.Connection | None = None
        self.connected = False

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run(), name="event-broker")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    @contextlib.contextmanager
    def subscribe(self, project_id: str) -> Iterator[asyncio.Event]:
        event = asyncio.Event()
        self._subscribers.setdefault(project_id, set()).add(event)
        try:
            yield event
        finally:
            subscribers = self._subscribers.get(project_id)
            if subscribers is not None:
                subscribers.discard(event)
                if not subscribers:
                    del self._subscribers[project_id]

    @property
    def subscriber_count(self) -> int:
        return sum(len(events) for events in self._subscribers.values())

    def _on_notify(self, _connection: Any, _pid: int, _channel: str, payload: str) -> None:
        project_id = payload.partition(":")[0]
        for event in self._subscribers.get(project_id, ()):
            event.set()

    def _wake_all(self) -> None:
        for events in self._subscribers.values():
            for event in events:
                event.set()

    async def _run(self) -> None:
        delay = 0.5
        while True:
            closed = asyncio.Event()
            try:
                self._connection = await asyncpg.connect(self._dsn)
                self._connection.add_termination_listener(lambda _c, done=closed: done.set())
                await self._connection.add_listener(CHANNEL, self._on_notify)
                self.connected = True
                delay = 0.5
                self._wake_all()  # catch up on anything missed while disconnected
                log.info("event_broker.listening", channel=CHANNEL)
                await closed.wait()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # reconnect on any connection failure
                log.warning("event_broker.disconnected", error_type=type(exc).__name__)
            finally:
                self.connected = False
                if self._connection is not None and not self._connection.is_closed():
                    with contextlib.suppress(Exception):
                        await self._connection.close(timeout=2)
                self._connection = None
            await asyncio.sleep(delay)
            delay = min(delay * 2, self._reconnect_max_s)
