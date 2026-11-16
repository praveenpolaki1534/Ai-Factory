"""Preview routes (08 §D3, 12 §4): where the preview gateway sends a preview's requests.

The worker registers a preview once its services answer: which sandbox each service runs in and
on which port. The runner then

- puts each of those sandboxes on its own internal network (``aifp-s-<sandbox>``, the one a
  database sidecar also uses): no route out, and no other sandbox on it;
- attaches the gateway's container (``AIFP_PREVIEW_GATEWAY_CONTAINER``) to that network, so the
  gateway, and only the gateway, can reach the sandbox by its container name;
- answers the gateway's lookup, ``GET /internal/routes/{preview_id}``, signed with
  ``AIFP_SANDBOX_RUNNER_HMAC_SECRET``.

Unregistering detaches the gateway again. Routes live in the runner's memory, like its
sandboxes: after a runner restart a preview has to be started again.
"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass, field
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from sandbox_runner.engine import EngineError
from sandbox_runner.manager import NotFound, SandboxManager
from sandbox_runner.spec import sandbox_network


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RouteService(_Strict):
    name: Literal["backend", "frontend"]
    sandbox_id: UUID
    port: int = Field(ge=1, le=65535)


class RoutePath(_Strict):
    path_prefix: str = Field(min_length=1, max_length=200, pattern=r"^/")
    service: Literal["backend", "frontend"]


class PreviewRouteRequest(_Strict):
    status: Literal["starting", "ready", "error"]
    token_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    expires_at: str = Field(min_length=10, max_length=40)  # ISO 8601, passed through
    services: list[RouteService] = Field(max_length=4)
    routes: list[RoutePath] = Field(max_length=8)


@dataclass
class _Route:
    request: PreviewRouteRequest
    networks: set[str] = field(default_factory=set)  # the gateway is attached to these


class PreviewRoutes:
    def __init__(self, manager: SandboxManager, gateway_container: str | None) -> None:
        self.manager = manager
        self.gateway_container = gateway_container
        self._routes: dict[str, _Route] = {}

    async def _expose(self, sandbox_id: UUID) -> str:
        """Put the sandbox on its own network and attach the gateway; returns the network."""
        sandbox = self.manager.get(sandbox_id)
        if sandbox.status != "ready":
            raise NotFound("the sandbox is not running")
        network = sandbox_network(sandbox_id)
        engine = self.manager.engine
        await engine.ensure_network(network)
        async with self.manager._lock:
            if sandbox.database is None and network not in sandbox.networks:
                if sandbox.spec.network == "none" and sandbox.egress_users == 0:
                    with contextlib.suppress(EngineError):
                        await engine.network_disconnect("none", sandbox.name)
                await engine.network_connect(network, sandbox.name)
            sandbox.networks.add(network)
        if self.gateway_container is not None:
            with contextlib.suppress(EngineError):  # attached already by another preview
                await engine.network_connect(network, self.gateway_container)
        return network

    async def register(self, preview_id: str, request: PreviewRouteRequest) -> None:
        networks = {await self._expose(sid) for sid in {s.sandbox_id for s in request.services}}
        previous = self._routes.get(preview_id)
        self._routes[preview_id] = _Route(request, networks)
        if previous is not None:
            await self._detach(previous.networks - networks)

    async def unregister(self, preview_id: str) -> bool:
        route = self._routes.pop(preview_id, None)
        if route is None:
            return False
        await self._detach(route.networks)
        return True

    async def _detach(self, networks: set[str]) -> None:
        still_used = {n for route in self._routes.values() for n in route.networks}
        for network in networks - still_used:
            if self.gateway_container is not None:
                with contextlib.suppress(EngineError):
                    await self.manager.engine.network_disconnect(network, self.gateway_container)

    async def forget_sandbox(self, sandbox_id: UUID) -> None:
        """The sandbox is going away: its previews have nowhere to send requests."""
        gone = [
            pid
            for pid, route in self._routes.items()
            if any(s.sandbox_id == sandbox_id for s in route.request.services)
        ]
        for preview_id in gone:
            await self.unregister(preview_id)

    def lookup(self, preview_id: str) -> dict[str, Any] | None:
        """What the gateway gets: upstreams by container name, never a tenant or a path."""
        route = self._routes.get(preview_id)
        if route is None:
            return None
        request = route.request
        upstream: dict[str, tuple[str, int]] = {}
        for service in request.services:
            sandbox = self.manager.sandboxes.get(service.sandbox_id)
            if sandbox is not None and sandbox.status == "ready":
                upstream[service.name] = (sandbox.name, service.port)
        return {
            "preview_id": preview_id,
            "status": request.status if upstream else "error",
            "routes": [
                {
                    "path_prefix": r.path_prefix,
                    "service": r.service,
                    "upstream_host": upstream[r.service][0],
                    "upstream_port": upstream[r.service][1],
                }
                for r in request.routes
                if r.service in upstream
            ],
            "services": [
                {"name": name, "host": host, "port": port}
                for name, (host, port) in upstream.items()
            ],
            "token_hash": request.token_hash,
            "expires_at": request.expires_at,
        }
