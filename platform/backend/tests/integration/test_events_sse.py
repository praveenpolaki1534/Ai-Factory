"""SSE over a real uvicorn server: live delivery, Last-Event-ID backfill, isolation (13 §3).

httpx's ASGI transport buffers whole responses, so streaming is tested against a real server.
"""

from __future__ import annotations

import asyncio
import json
import socket
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
import uvicorn

from aifp.main_api import create_app
from tests.integration.conftest import PASSWORD, make_settings

MARKDOWN = b"# Live PRD\n"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture
async def live(db_urls: tuple[str, str]) -> AsyncIterator[str]:
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    app = create_app(make_settings(db_urls[0], app_base_url=base))
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    task = asyncio.create_task(server.serve())
    for _ in range(100):
        if server.started:
            break
        await asyncio.sleep(0.05)
    assert server.started
    for _ in range(100):  # the LISTEN connection is established by the lifespan
        if app.state.event_broker.connected:
            break
        await asyncio.sleep(0.05)
    try:
        yield base
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, timeout=10)


async def _signed_in(base: str, email: str) -> tuple[httpx.AsyncClient, str, str]:
    client = httpx.AsyncClient(base_url=base, headers={"Origin": base}, timeout=10)
    reg = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": PASSWORD, "display_name": email.split("@")[0]},
    )
    assert reg.status_code == 201, reg.text
    csrf = reg.json()["csrf_token"]
    project = await client.post(
        "/api/v1/projects", json={"name": "Live", "mode": "build"}, headers={"X-CSRF-Token": csrf}
    )
    assert project.status_code == 201
    return client, csrf, str(project.json()["id"])


async def _read_events(response: httpx.Response, count: int) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    current: dict[str, Any] = {}
    async for line in response.aiter_lines():
        if line.startswith("id: "):
            current["id"] = int(line[4:])
        elif line.startswith("event: "):
            current["event"] = line[7:]
        elif line.startswith("data: "):
            current["data"] = json.loads(line[6:])
        elif line == "" and current:
            events.append(current)
            current = {}
            if len(events) >= count:
                break
    return events


async def test_live_delivery_and_backfill(live: str) -> None:
    client, csrf, pid = await _signed_in(live, "sse@live.test")
    url = f"/api/v1/projects/{pid}/events"
    try:
        async with client.stream("GET", url) as stream:
            assert stream.status_code == 200
            assert stream.headers["content-type"].startswith("text/event-stream")
            assert stream.headers["x-accel-buffering"] == "no"
            reader = asyncio.create_task(_read_events(stream, 2))
            await asyncio.sleep(0.3)  # subscribed and waiting
            for name in ("a.md", "b.md"):
                upload = await client.post(
                    f"/api/v1/projects/{pid}/documents",
                    files=[("files", (name, MARKDOWN + name.encode(), "text/markdown"))],
                    headers={"X-CSRF-Token": csrf},
                )
                assert upload.status_code == 202
            events = await asyncio.wait_for(reader, timeout=10)
        assert [e["event"] for e in events] == ["document.uploaded", "document.uploaded"]
        assert [e["data"]["data"]["filename"] for e in events] == ["a.md", "b.md"]
        envelope = events[0]["data"]
        assert set(envelope) == {"type", "ts", "project_id", "run_id", "task_id", "data"}
        assert envelope["project_id"] == pid
        assert envelope["ts"].endswith("Z")

        # Reconnect after the first event: only the later one is replayed.
        async with client.stream(
            "GET", url, headers={"Last-Event-ID": str(events[0]["id"])}
        ) as again:
            replayed = await asyncio.wait_for(_read_events(again, 1), timeout=10)
        assert [e["id"] for e in replayed] == [events[1]["id"]]

        async with client.stream("GET", url, params={"types": "run."}) as filtered:
            reader = asyncio.create_task(_read_events(filtered, 1))
            await asyncio.sleep(0.5)
            assert not reader.done()  # document.* events are filtered out
            reader.cancel()
    finally:
        await client.aclose()


async def test_other_tenants_cannot_subscribe(live: str) -> None:
    owner, _csrf, pid = await _signed_in(live, "own@live.test")
    stranger, _csrf2, _pid2 = await _signed_in(live, "other@live.test")
    try:
        response = await stranger.get(f"/api/v1/projects/{pid}/events")
        assert response.status_code == 404
        async with httpx.AsyncClient(base_url=live) as anonymous_client:
            anonymous = await anonymous_client.get(f"/api/v1/projects/{pid}/events")
        assert anonymous.status_code == 401
    finally:
        await owner.aclose()
        await stranger.aclose()
