"""Liveness and readiness endpoints, outside ``/api/v1`` (13 §1.13)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Literal

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict

from aifp import __version__
from aifp.core.readiness import ReadinessCheck, run_checks

router = APIRouter(tags=["health"])

_NO_STORE = {"Cache-Control": "no-store"}


class HealthResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: Literal["ok"]
    service: Literal["api"]
    version: str


class CheckStatus(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: Literal["ok", "fail"]
    detail: str | None


class ReadinessResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: Literal["ready", "not_ready"]
    checks: dict[str, CheckStatus]


@router.get("/healthz", response_model=HealthResponse, summary="Liveness: process is up")
async def healthz(response: Response) -> HealthResponse:
    response.headers.update(_NO_STORE)
    return HealthResponse(status="ok", service="api", version=__version__)


@router.get(
    "/readyz",
    response_model=ReadinessResponse,
    summary="Readiness: dependencies reachable and schema at head",
    responses={503: {"model": ReadinessResponse, "description": "One or more checks failed"}},
)
async def readyz(request: Request, response: Response) -> ReadinessResponse:
    checks: Mapping[str, ReadinessCheck] = request.app.state.readiness_checks
    results = await run_checks(checks)
    ready = all(r.ok for r in results.values())
    response.headers.update(_NO_STORE)
    if not ready:
        response.status_code = 503
    return ReadinessResponse(
        status="ready" if ready else "not_ready",
        checks={
            name: CheckStatus(status="ok" if r.ok else "fail", detail=r.detail)
            for name, r in results.items()
        },
    )
