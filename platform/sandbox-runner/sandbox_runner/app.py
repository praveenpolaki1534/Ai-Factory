"""sandbox-runner HTTP service (internal only, never published; ADR-005, 08 Part C).

``/healthz`` is open (liveness). Everything under ``/v1`` needs a signed request
(:mod:`sandbox_runner.auth`, 09 SC-18); without configured keys every ``/v1`` request is 401.

| Method & path | Purpose |
|---|---|
| ``POST /v1/sandboxes`` | Create a hardened container (idempotent on ``sandbox_id``) |
| ``GET /v1/sandboxes/{id}`` | Inspect |
| ``DELETE /v1/sandboxes/{id}`` | Destroy (idempotent) |
| ``POST /v1/sandboxes/{id}/exec`` | Start a command |
| ``GET /v1/sandboxes/{id}/exec/{exec_id}?wait_s=`` | Status and output; waits up to ``wait_s`` |
| ``POST /v1/sandboxes/{id}/exec/{exec_id}/kill`` | Kill the command's process group |
| ``POST /v1/sandboxes/{id}/browse`` | Screenshots of its service, by a companion browser |
| ``POST /v1/sandboxes/{id}/e2e`` | Its end-to-end tests against its service, recorded on request |
| ``POST /v1/sandboxes/{id}/browser`` | A few steps in its application, and the screen it shows |
| ``POST /v1/designs/view`` | A screen of a public Figma prototype, or the map of its screens |
| ``POST /v1/sandboxes/{id}/audit`` | Accessibility (axe-core) and performance of its web app |
| ``POST /v1/sandboxes/{id}/services`` | Start a long-running service |
| ``GET /v1/sandboxes/{id}/services/{sid}`` | Status and log tail |
| ``POST /v1/sandboxes/{id}/services/{sid}/probe`` | HTTP probe from inside the sandbox |
| ``DELETE /v1/sandboxes/{id}/services/{sid}`` | Stop; returns the log tail |

Run with: ``uvicorn sandbox_runner.app:app --port 8100``. The runner needs the Docker socket and
``AIFP_WORKSPACE_ROOT`` or ``AIFP_WORKSPACE_VOLUME``; it never receives platform secrets.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi import Path as PathParam
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from sandbox_runner import __version__
from sandbox_runner.audit import AuditRequest
from sandbox_runner.auth import AuthError, Verifier
from sandbox_runner.browser import BrowserRequest
from sandbox_runner.design import DesignRequest
from sandbox_runner.design import parse as design_answer
from sandbox_runner.e2e import E2ERequest
from sandbox_runner.engine import DockerCli, Engine, EngineError
from sandbox_runner.manager import (
    Capacity,
    Conflict,
    ExecState,
    NotFound,
    Sandbox,
    SandboxManager,
    ServiceState,
)
from sandbox_runner.preview import PreviewRouteRequest, PreviewRoutes
from sandbox_runner.settings import SandboxRuntime, Settings
from sandbox_runner.spec import (
    DEPENDENCY_DIR_NAMES,
    BrowseRequest,
    CreateSandbox,
    DatabaseRequest,
    ExecRequest,
    ProbeRequest,
    ServiceRequest,
    SnapshotRequest,
    network_name,
)
from sandbox_runner.tty import MAX_WAIT_S as TTY_MAX_WAIT_S
from sandbox_runner.tty import TtyManager, TtyState

log = logging.getLogger("sandbox_runner")
MAX_WAIT_S = 30


class HealthResponse(BaseModel):
    status: Literal["ok"]
    service: Literal["sandbox-runner"]
    version: str
    runtime: SandboxRuntime
    # Admission (08 §C11): live sandboxes, how many the host admits, the creates waiting in line
    # and the longest wait. Counts only, nothing about tenants.
    sandboxes: int = 0
    capacity: int = 0
    waiting: int = 0
    oldest_wait_s: float = 0.0


async def signed(request: Request) -> str:
    """The key id of a correctly signed request (09 SC-18); 401 otherwise."""
    verifier: Verifier = request.app.state.verifier
    path = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    try:
        return verifier.verify(request.headers, request.method, path, await request.body())
    except AuthError as exc:
        log.warning("auth_failed reason=%s path=%s", exc.reason, request.url.path)
        raise HTTPException(status_code=401, detail="unauthorized") from exc


Signed = Annotated[str, Depends(signed)]
PreviewId = Annotated[str, PathParam(pattern=r"^[a-z2-7]{26}$")]


def _sandbox_json(sandbox: Sandbox) -> dict[str, Any]:
    spec = sandbox.spec
    return {
        "sandbox_id": str(spec.sandbox_id),
        "status": sandbox.status,
        "kind": spec.kind,
        "network_name": network_name(spec.project_id) if spec.network == "project" else None,
        "created_at": sandbox.created_at,
        "expires_at": sandbox.expires_at,
        "running_execs": sum(1 for e in sandbox.execs.values() if e.status == "running"),
        "services": [
            {"service_id": str(s.id), "name": s.name, "port": s.port, "stopped": s.stopped}
            for s in sandbox.services.values()
        ],
    }


def _ended_lost(state: ExecState) -> bool:
    """Whether the command ended lost (read after a wait, which the type checker cannot see)."""
    return state.status == "lost"


def _exec_json(state: ExecState) -> dict[str, Any]:
    return {
        "exec_id": str(state.id),
        "status": state.status,
        "exit_code": state.exit_code,
        "duration_ms": state.duration_ms,
        "stdout": state.stdout.decode("utf-8", "replace"),
        "stderr": state.stderr.decode("utf-8", "replace"),
        "stdout_bytes": state.stdout_bytes,
        "stderr_bytes": state.stderr_bytes,
        "output_truncated": state.truncated,
        "dropped_env": state.dropped_env,
    }


def _service_json(state: ServiceState, log_tail: str) -> dict[str, Any]:
    return {
        "service_id": str(state.id),
        "name": state.name,
        "internal_host": "127.0.0.1",
        "internal_port": state.port,
        "status": "exited" if state.exit_code is not None or state.stopped else "running",
        "exit_code": state.exit_code,
        "log_tail": log_tail,
    }


def create_app(settings: Settings | None = None, engine: Engine | None = None) -> FastAPI:
    settings = settings or Settings()
    manager = SandboxManager(engine or DockerCli(settings.docker_bin), settings)

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        with contextlib.suppress(Exception):  # the capacity is worked out again on first use
            await manager.capacity()
        reaper = asyncio.create_task(manager.reap_forever())
        try:
            yield
        finally:
            reaper.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await reaper

    app = FastAPI(
        title="AI Factory sandbox-runner",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.manager = manager
    app.state.verifier = Verifier(settings.keys())
    routes = PreviewRoutes(manager, settings.preview_gateway_container)
    # Terminals need an engine that can keep a command's input open (the Docker CLI can).
    attach_engine = manager.engine if hasattr(manager.engine, "attach") else None
    ttys = TtyManager(manager, attach_engine) if attach_engine is not None else None  # type: ignore[arg-type]
    app.state.ttys = ttys
    app.state.preview_routes = routes
    gateway_secret = settings.sandbox_runner_hmac_secret
    # The gateway has its own key: it can look routes up and nothing else.
    gateway_verifier = Verifier(
        {"gateway": gateway_secret.get_secret_value()} if gateway_secret is not None else {}
    )

    @app.exception_handler(NotFound)
    async def _not_found(_: Request, exc: NotFound) -> Response:
        return _problem(404, "not_found", str(exc))

    @app.exception_handler(Conflict)
    async def _conflict(_: Request, exc: Conflict) -> Response:
        return _problem(409, "conflict", str(exc))

    @app.exception_handler(Capacity)
    async def _capacity(_: Request, exc: Capacity) -> Response:
        response = _problem(429, "capacity_exhausted", str(exc), retry_after_s=exc.retry_after_s)
        response.headers["Retry-After"] = str(exc.retry_after_s)
        return response

    @app.exception_handler(EngineError)
    async def _engine(_: Request, exc: EngineError) -> Response:
        log.error("engine_error %s: %s", exc, exc.detail[-2000:])
        return _problem(502, "engine_error", str(exc))

    @app.exception_handler(ValueError)
    async def _value(_: Request, exc: ValueError) -> Response:
        return _problem(400, "invalid_request", str(exc))

    @app.get("/healthz", response_model=HealthResponse)
    async def healthz(response: Response) -> HealthResponse:
        response.headers["Cache-Control"] = "no-store"
        usage = manager.usage()
        return HealthResponse(
            status="ok",
            service="sandbox-runner",
            version=__version__,
            runtime=settings.sandbox_runtime,
            sandboxes=int(usage["sandboxes"]),
            capacity=int(usage["capacity"]),
            waiting=int(usage["waiting"]),
            oldest_wait_s=float(usage["oldest_wait_s"]),
        )

    @app.get("/v1/health")
    async def health(_: Signed) -> dict[str, Any]:
        return {
            "status": "ok",
            "runtime": settings.sandbox_runtime.value,
            **manager.usage(),
            "max_per_host": settings.sandbox_max_per_host,
            "images": sorted(settings.sandbox_images),
            "egress": settings.egress_network is not None,
            "databases": sorted(settings.database_images),
            # What `dependency_dirs` may name: a worker asks only for what this runner takes.
            "dependency_dirs": sorted(DEPENDENCY_DIR_NAMES),
        }

    @app.post("/v1/sandboxes")
    async def create(spec: CreateSandbox, response: Response, _: Signed) -> dict[str, Any]:
        sandbox, created = await manager.create(spec)
        response.status_code = 201 if created else 200
        return _sandbox_json(sandbox)

    @app.get("/v1/sandboxes/{sandbox_id}")
    async def inspect(sandbox_id: UUID, _: Signed) -> dict[str, Any]:
        return _sandbox_json(manager.get(sandbox_id))

    @app.delete("/v1/sandboxes/{sandbox_id}")
    async def destroy(sandbox_id: UUID, _: Signed) -> dict[str, Any]:
        await routes.forget_sandbox(sandbox_id)
        if ttys is not None:
            await ttys.forget_sandbox(sandbox_id)
        await manager.destroy(sandbox_id)
        return {"sandbox_id": str(sandbox_id), "status": "destroyed"}

    @app.post("/v1/sandboxes/{sandbox_id}/exec", status_code=202)
    async def start_exec(sandbox_id: UUID, body: ExecRequest, _: Signed) -> dict[str, Any]:
        state = manager.start_exec(sandbox_id, body)
        return {"exec_id": str(state.id), "status": state.status, "dropped_env": state.dropped_env}

    @app.get("/v1/sandboxes/{sandbox_id}/exec/{exec_id}")
    async def exec_status(
        sandbox_id: UUID,
        exec_id: UUID,
        _: Signed,
        wait_s: Annotated[int, Query(ge=0, le=MAX_WAIT_S)] = 0,
    ) -> dict[str, Any]:
        state = manager.exec_state(sandbox_id, exec_id)
        if wait_s and state.status == "running":
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(state.done.wait(), wait_s)
            if _ended_lost(state):
                # Lost with its sandbox (the container was gone): 404 "no such sandbox", as a
                # poll that came a moment later gets, so the worker starts over in a new one.
                manager.get(sandbox_id)
        return _exec_json(state)

    @app.post("/v1/sandboxes/{sandbox_id}/exec/{exec_id}/kill")
    async def kill(sandbox_id: UUID, exec_id: UUID, _: Signed) -> dict[str, Any]:
        return _exec_json(await manager.kill_exec(sandbox_id, exec_id))

    @app.post("/v1/sandboxes/{sandbox_id}/databases")
    async def create_database(
        sandbox_id: UUID, body: DatabaseRequest, response: Response, _: Signed
    ) -> dict[str, Any]:
        state, name, created = await manager.create_database(sandbox_id, body)
        response.status_code = 201 if created else 200
        return {
            "database_id": str(body.database_id),
            "engine": body.engine,
            "host": "db",
            "port": 5432,
            "name": name,
            "url": state.url(name),
        }

    @app.post("/v1/sandboxes/{sandbox_id}/databases/{database_id}/snapshot")
    async def snapshot_database(
        sandbox_id: UUID, database_id: UUID, body: SnapshotRequest, _: Signed
    ) -> dict[str, Any]:
        tables = await manager.snapshot_database(sandbox_id, database_id, body)
        return {"database_id": str(database_id), "tables": tables}

    @app.post("/v1/sandboxes/{sandbox_id}/browse")
    async def browse(sandbox_id: UUID, body: BrowseRequest, _: Signed) -> dict[str, Any]:
        done = await manager.browse(sandbox_id, body)
        return {
            "browse_id": str(body.browse_id),
            "exit_code": done.exit_code,
            "timed_out": done.exit_code is None,
            "output_tail": (done.stdout + done.stderr).decode("utf-8", "replace")[-4000:],
        }

    @app.post("/v1/sandboxes/{sandbox_id}/e2e")
    async def e2e(sandbox_id: UUID, body: E2ERequest, _: Signed) -> dict[str, Any]:
        done = await manager.e2e(sandbox_id, body)
        return {
            "run_id": str(body.run_id),
            "exit_code": done.exit_code,
            "timed_out": done.exit_code is None,
            "output_tail": (done.stdout + done.stderr).decode("utf-8", "replace")[-4000:],
        }

    @app.post("/v1/sandboxes/{sandbox_id}/browser")
    async def browser(sandbox_id: UUID, body: BrowserRequest, _: Signed) -> dict[str, Any]:
        done = await manager.browser(sandbox_id, body)
        return {
            "check_id": str(body.check_id),
            "exit_code": done.exit_code,
            "timed_out": done.exit_code is None,
            "output_tail": (done.stdout + done.stderr).decode("utf-8", "replace")[-4000:],
        }

    @app.post("/v1/designs/view")
    async def design(body: DesignRequest, _: Signed) -> dict[str, Any]:
        if settings.egress_network is None:
            raise HTTPException(status_code=409, detail="the runner has no egress network")
        done = await manager.design(body)
        return {
            "view_id": str(body.view_id),
            "exit_code": done.exit_code,
            "timed_out": done.exit_code is None,
            "answer": design_answer(done.stdout),
            "output_tail": done.stderr.decode("utf-8", "replace")[-2000:],
        }

    @app.post("/v1/sandboxes/{sandbox_id}/audit")
    async def audit(sandbox_id: UUID, body: AuditRequest, _: Signed) -> dict[str, Any]:
        done = await manager.audit(sandbox_id, body)
        return {
            "audit_id": str(body.audit_id),
            "exit_code": done.exit_code,
            "timed_out": done.exit_code is None,
            "output_tail": (done.stdout + done.stderr).decode("utf-8", "replace")[-4000:],
        }

    @app.post("/v1/sandboxes/{sandbox_id}/services", status_code=201)
    async def start_service(sandbox_id: UUID, body: ServiceRequest, _: Signed) -> dict[str, Any]:
        return _service_json(await manager.start_service(sandbox_id, body), "")

    @app.get("/v1/sandboxes/{sandbox_id}/services/{service_id}")
    async def service(sandbox_id: UUID, service_id: UUID, _: Signed) -> dict[str, Any]:
        return _service_json(*await manager.service_status(sandbox_id, service_id))

    @app.post("/v1/sandboxes/{sandbox_id}/services/{service_id}/probe")
    async def probe(
        sandbox_id: UUID, service_id: UUID, body: ProbeRequest, _: Signed
    ) -> dict[str, Any]:
        status = await manager.probe(sandbox_id, service_id, body.path, body.timeout_s)
        return {"reachable": status is not None, "status_code": status}

    @app.delete("/v1/sandboxes/{sandbox_id}/services/{service_id}")
    async def stop_service(sandbox_id: UUID, service_id: UUID, _: Signed) -> dict[str, Any]:
        return _service_json(*await manager.stop_service(sandbox_id, service_id))

    def terminals() -> TtyManager:
        if ttys is None:
            raise HTTPException(status_code=501, detail="this engine has no terminals")
        return ttys

    @app.post("/v1/sandboxes/{sandbox_id}/tty", status_code=201)
    async def open_tty(sandbox_id: UUID, body: TtyRequest, _: Signed) -> dict[str, Any]:
        state = await terminals().open(sandbox_id, body.tty_id, body.cols, body.rows)
        return _tty_json(state, "", state.end, 0)

    @app.post("/v1/sandboxes/{sandbox_id}/tty/{tty_id}/input")
    async def tty_input(
        sandbox_id: UUID, tty_id: UUID, body: TtyInput, _: Signed
    ) -> dict[str, Any]:
        await terminals().write(sandbox_id, tty_id, body.data)
        return {"accepted": True}

    @app.post("/v1/sandboxes/{sandbox_id}/tty/{tty_id}/resize")
    async def tty_resize(
        sandbox_id: UUID, tty_id: UUID, body: TtySize, _: Signed
    ) -> dict[str, Any]:
        await terminals().resize(sandbox_id, tty_id, body.cols, body.rows)
        return {"resized": True}

    @app.get("/v1/sandboxes/{sandbox_id}/tty/{tty_id}")
    async def tty_output(
        sandbox_id: UUID,
        tty_id: UUID,
        _: Signed,
        after: Annotated[int, Query(ge=0)] = 0,
        wait_s: Annotated[float, Query(ge=0, le=TTY_MAX_WAIT_S)] = 0,
    ) -> dict[str, Any]:
        text, end, missed, state = await terminals().read(sandbox_id, tty_id, after, wait_s)
        return _tty_json(state, text, end, missed)

    @app.delete("/v1/sandboxes/{sandbox_id}/tty/{tty_id}")
    async def close_tty(sandbox_id: UUID, tty_id: UUID, _: Signed) -> dict[str, Any]:
        state = await terminals().close(sandbox_id, tty_id)
        return _tty_json(state, "", state.end, 0)

    @app.put("/v1/preview-routes/{preview_id}")
    async def register_route(
        preview_id: PreviewId, body: PreviewRouteRequest, _: Signed
    ) -> dict[str, Any]:
        await routes.register(preview_id, body)
        return {"preview_id": preview_id, "registered": True}

    @app.delete("/v1/preview-routes/{preview_id}")
    async def unregister_route(preview_id: PreviewId, _: Signed) -> dict[str, Any]:
        return {"preview_id": preview_id, "registered": not await routes.unregister(preview_id)}

    @app.get("/internal/routes/{preview_id}")
    async def lookup_route(preview_id: PreviewId, request: Request) -> dict[str, Any]:
        path = request.url.path + (f"?{request.url.query}" if request.url.query else "")
        try:
            gateway_verifier.verify(request.headers, request.method, path, b"")
        except AuthError as exc:
            log.warning("route_lookup_refused reason=%s", exc.reason)
            raise HTTPException(status_code=401, detail="unauthorized") from exc
        found = routes.lookup(preview_id)
        if found is None:
            raise NotFound("no such preview")
        return found

    return app


class TtySize(BaseModel):
    cols: int = Field(default=120, ge=20, le=400)
    rows: int = Field(default=32, ge=5, le=200)


class TtyRequest(TtySize):
    tty_id: UUID


class TtyInput(BaseModel):
    data: str = Field(min_length=1, max_length=4096)


def _tty_json(state: TtyState, text: str, end: int, missed: int) -> dict[str, Any]:
    return {
        "tty_id": str(state.tty_id),
        "data": text,
        "next": end,
        "missed": missed,
        "closed": state.closed,
        "exit_code": state.exit_code,
    }


def _problem(status: int, code: str, detail: str, **extra: Any) -> Response:
    return JSONResponse({"code": code, "detail": detail, **extra}, status_code=status)


app = create_app()
