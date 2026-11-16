"""Preview routes on the runner (08 §D3): registering one puts the sandbox on its own network
and attaches the gateway; the gateway's lookup is signed with the gateway's key; unregistering
and destroying detach again."""

from __future__ import annotations

import secrets
import time
from uuid import UUID

from pydantic import SecretStr

from sandbox_runner.auth import sign
from sandbox_runner.spec import container_name, sandbox_network
from tests.test_runner import FakeEngine, Runner, settings, spec

PREVIEW = "abcdefghijklmnopqrstuvwxyz"
GATEWAY_SECRET = "gateway-route-lookup-secret-0123456789abcdef"
GATEWAY = "aifp-preview-gateway"
SANDBOX = UUID("01a1e30e-8635-7252-abbf-2a47db132367")
NETWORK = sandbox_network(SANDBOX)
CONTAINER = container_name(SANDBOX)


def gateway_signed(
    path: str, *, secret: str = GATEWAY_SECRET, key_id: str = "gateway"
) -> dict[str, str]:
    timestamp, nonce = str(int(time.time())), secrets.token_hex(16)
    return {
        "X-AIFP-Key-Id": key_id,
        "X-AIFP-Timestamp": timestamp,
        "X-AIFP-Nonce": nonce,
        "X-AIFP-Signature": sign(secret, timestamp, nonce, "GET", path, b""),
    }


def route(status: str = "ready") -> dict[str, object]:
    return {
        "status": status,
        "token_hash": "ab" * 32,
        "expires_at": "2026-11-16T12:00:00+00:00",
        "services": [{"name": "backend", "sandbox_id": str(SANDBOX), "port": 8000}],
        "routes": [{"path_prefix": "/", "service": "backend"}],
    }


async def runner() -> tuple[Runner, FakeEngine]:
    engine = FakeEngine()
    config = settings(
        preview_gateway_container=GATEWAY,
        sandbox_runner_hmac_secret=SecretStr(GATEWAY_SECRET),
    )
    r = Runner(engine, config)
    created = await r.call("POST", "/v1/sandboxes", spec(sandbox_id=str(SANDBOX), kind="preview"))
    assert created.status_code == 201, created.text
    return r, engine


async def test_a_route_exposes_the_sandbox_to_the_gateway_only() -> None:
    r, engine = await runner()
    path = f"/v1/preview-routes/{PREVIEW}"
    lookup = f"/internal/routes/{PREVIEW}"
    assert (await r.http.get(lookup, headers=gateway_signed(lookup))).status_code == 404

    made = await r.call("PUT", path, route())
    assert made.status_code == 200, made.text
    # The sandbox leaves `none` for its own network, and the gateway joins that network.
    assert engine.networks == [NETWORK]
    assert engine.net_ops == [("disconnect", "none"), ("connect", NETWORK), ("connect", NETWORK)]

    found = await r.http.get(lookup, headers=gateway_signed(lookup))
    assert found.status_code == 200, found.text
    assert found.json() == {
        "preview_id": PREVIEW,
        "status": "ready",
        "routes": [
            {
                "path_prefix": "/",
                "service": "backend",
                "upstream_host": CONTAINER,
                "upstream_port": 8000,
            }
        ],
        "services": [{"name": "backend", "host": CONTAINER, "port": 8000}],
        "token_hash": "ab" * 32,
        "expires_at": "2026-11-16T12:00:00+00:00",
    }

    # Registering again (a restart) changes the route, not the networks.
    again = await r.call("PUT", path, {**route(), "token_hash": "cd" * 32})
    assert again.status_code == 200
    assert len(engine.net_ops) == 4  # only the gateway's (idempotent) attach was repeated
    rotated = await r.http.get(lookup, headers=gateway_signed(lookup))
    assert rotated.json()["token_hash"] == "cd" * 32

    gone = await r.call("DELETE", path)
    assert gone.status_code == 200
    assert engine.net_ops[-1] == ("disconnect", NETWORK)  # the gateway leaves the network
    assert (await r.http.get(lookup, headers=gateway_signed(lookup))).status_code == 404


async def test_only_the_gateway_key_reads_routes_and_only_worker_keys_write_them() -> None:
    r, _ = await runner()
    path = f"/v1/preview-routes/{PREVIEW}"
    lookup = f"/internal/routes/{PREVIEW}"
    assert (await r.call("PUT", path, route())).status_code == 200

    assert (await r.http.get(lookup)).status_code == 401
    wrong = gateway_signed(lookup, secret="x" * 40)
    assert (await r.http.get(lookup, headers=wrong)).status_code == 401
    # The worker's key does not open the gateway's route, nor the gateway's the worker's.
    as_worker = await r.call("GET", lookup)
    assert as_worker.status_code == 401
    forged = await r.http.put(path, json=route(), headers=gateway_signed(path))
    assert forged.status_code == 401
    headers = gateway_signed(lookup)
    assert (await r.http.get(lookup, headers=headers)).status_code == 200
    assert (await r.http.get(lookup, headers=headers)).status_code == 401  # a replay

    for bad in ("short", PREVIEW.upper(), "a" * 27):
        refused = await r.call("PUT", f"/v1/preview-routes/{bad}", route())
        assert refused.status_code == 422, bad
    unknown = {
        **route(),
        "services": [{"name": "backend", "sandbox_id": str(UUID(int=9)), "port": 1}],
    }
    assert (await r.call("PUT", path, unknown)).status_code == 404


async def test_destroying_the_sandbox_ends_its_routes() -> None:
    r, engine = await runner()
    lookup = f"/internal/routes/{PREVIEW}"
    await r.call("PUT", f"/v1/preview-routes/{PREVIEW}", route())
    destroyed = await r.call("DELETE", f"/v1/sandboxes/{SANDBOX}")
    assert destroyed.status_code == 200
    assert ("disconnect", NETWORK) in engine.net_ops
    assert engine.removed_networks == [NETWORK]
    assert (await r.http.get(lookup, headers=gateway_signed(lookup))).status_code == 404
