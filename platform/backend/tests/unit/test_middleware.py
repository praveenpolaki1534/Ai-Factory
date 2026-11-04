from __future__ import annotations

from aifp.core.settings import Settings
from aifp.main_api import create_app
from tests.helpers import make_client


async def test_request_id_is_propagated(unit_settings: Settings) -> None:
    app = create_app(unit_settings, readiness_checks={})
    async with make_client(app) as client:
        response = await client.get("/healthz", headers={"X-Request-ID": "req_from_caller_1"})
    assert response.headers["x-request-id"] == "req_from_caller_1"


async def test_request_id_is_generated_when_missing_or_unsafe(unit_settings: Settings) -> None:
    app = create_app(unit_settings, readiness_checks={})
    async with make_client(app) as client:
        generated = await client.get("/healthz")
        replaced = await client.get("/healthz", headers={"X-Request-ID": "bad id"})

    assert generated.headers["x-request-id"].startswith("req_")
    assert replaced.headers["x-request-id"].startswith("req_")
    assert replaced.headers["x-request-id"] != "bad id"
