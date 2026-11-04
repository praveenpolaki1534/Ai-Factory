"""sandbox-runner HTTP service (internal only, never published).

P0 ships liveness only. Sandbox lifecycle, exec, log streaming, HMAC request signing (SC-18) and
the reaper arrive with the Sandbox MVP in P3 (roadmap E3.7, 08). The Docker socket is not mounted
until then (least privilege).

Run with: ``uvicorn sandbox_runner.app:app --port 8100``.
"""

from __future__ import annotations

from typing import Literal

from fastapi import FastAPI, Response
from pydantic import BaseModel

from sandbox_runner import __version__
from sandbox_runner.settings import SandboxRuntime, Settings


class HealthResponse(BaseModel):
    status: Literal["ok"]
    service: Literal["sandbox-runner"]
    version: str
    runtime: SandboxRuntime


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    app = FastAPI(
        title="AI Factory sandbox-runner",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.settings = settings

    @app.get("/healthz", response_model=HealthResponse)
    async def healthz(response: Response) -> HealthResponse:
        response.headers["Cache-Control"] = "no-store"
        return HealthResponse(
            status="ok",
            service="sandbox-runner",
            version=__version__,
            runtime=settings.sandbox_runtime,
        )

    return app


app = create_app()
