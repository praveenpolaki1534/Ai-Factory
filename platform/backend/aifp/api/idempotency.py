"""``Idempotency-Key`` on job-creating endpoints (13 §1.7; :mod:`aifp.iam.idempotency`)."""

from __future__ import annotations

from typing import Annotated

from fastapi import Header
from fastapi.responses import JSONResponse

from aifp.iam.idempotency import Stored

IdempotencyKeyHeader = Annotated[str | None, Header(alias="Idempotency-Key", max_length=200)]
REPLAYED = "Idempotent-Replayed"


def replayed(stored: Stored, headers: dict[str, str] | None = None) -> JSONResponse:
    """The response an earlier request with the same key got, marked as a replay."""
    return JSONResponse(
        stored.body, status_code=stored.status, headers={REPLAYED: "true", **(headers or {})}
    )
