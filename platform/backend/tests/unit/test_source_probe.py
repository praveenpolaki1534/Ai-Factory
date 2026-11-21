"""The source application is up when it answers at all; a generated one, when its health route
answers 200.

A real application (the RealWorld Conduit API in .NET) has no ``/health`` route: waiting for a
200 there called it "did not start" while it ran, and nothing was recorded from it.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from aifp.adapters.aspnetcore import AspNetCoreAdapter
from aifp.gates.runner import GateRunner


class Client:
    """A running server whose health route does not exist."""

    def __init__(self, status: int) -> None:
        self.status = status
        self.probes = 0

    async def service_exit(self, _: Any) -> int | None:
        return None

    async def probe(self, _: Any, path: str) -> int:
        self.probes += 1
        return self.status


def _runner(status: int) -> tuple[GateRunner, Client]:
    client = Client(status)
    runner = GateRunner(None, SimpleNamespace(client=client), probe_timeout_s=0.2)  # type: ignore[arg-type]
    return runner, client


async def test_a_source_answering_404_on_the_health_path_is_up() -> None:
    runner, client = _runner(404)
    status, error = await runner._healthy(object(), AspNetCoreAdapter(), any_answer=True)  # type: ignore[arg-type]
    assert (status, error) == (200, "")
    assert client.probes == 1


async def test_a_generated_app_still_needs_its_health_route() -> None:
    runner, _ = _runner(404)
    status, _ = await runner._healthy(object(), AspNetCoreAdapter())  # type: ignore[arg-type]
    assert status == 404


async def test_a_source_answering_500_is_not_up() -> None:
    runner, _ = _runner(503)
    status, _ = await runner._healthy(object(), AspNetCoreAdapter(), any_answer=True)  # type: ignore[arg-type]
    assert status == 503
