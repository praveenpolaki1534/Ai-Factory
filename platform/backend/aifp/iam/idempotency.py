"""Idempotency keys (13 §1.7, 05 ``idempotency_keys``; E8.4, P8 slice 10).

A client that lost its answer (the api was killed mid-request, the connection dropped) repeats the
request with the same ``Idempotency-Key`` and must not get the work done twice. The key is claimed
and its response stored **in the endpoint's own transaction**:

- the api dies before that transaction commits: the claim rolls back with the work, and the
  repeated request is processed as new;
- it dies after: the repeated request gets the stored response back (``Idempotent-Replayed``),
  and nothing is done again;
- two requests with one key at the same time: the second's claim waits on the first's
  uncommitted row and then replays its response;
- the same key with another request (method, path or body) is ``409 idempotency_conflict``, and
  so is a key the user used in another organization. A request that fails stores nothing, so
  repeating it tries again.

Keys live ``TTL`` (24 h); an expired key is claimed again as new, and ``delete_expired`` (worker
maintenance) removes them.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from aifp.core.errors import ProblemCode, conflict, problem

TTL = timedelta(hours=24)
MIN_LENGTH, MAX_LENGTH = 8, 128
LOCK_KEY = 0x41494650_0009  # 'AIFP' + task id (aifp.jobs.worker), for the expiry task
EXPIRY_INTERVAL_S = 3600.0
EXPIRY_BATCH = 10_000

_CLAIM = text(
    "INSERT INTO idempotency_keys (user_id, key, organization_id, method_path, request_sha256, "
    "expires_at) VALUES (:u, :k, :o, :m, :sha, now() + make_interval(secs => :ttl)) "
    "ON CONFLICT (user_id, key) DO NOTHING RETURNING 1"
)


@dataclass(frozen=True, slots=True)
class Claim:
    """This request holds the key; store its response before the transaction commits."""

    user_id: UUID
    key: str


@dataclass(frozen=True, slots=True)
class Stored:
    """An earlier request with this key finished: answer with what it answered."""

    status: int
    body: Any


def request_digest(method_path: str, body: bytes) -> bytes:
    return hashlib.sha256(method_path.encode("utf-8") + b"\n" + body).digest()


async def claim(
    session: AsyncSession,
    *,
    user_id: UUID,
    organization_id: UUID,
    key: str | None,
    method_path: str,
    body: bytes = b"",
) -> Claim | Stored | None:
    """Claim ``key`` for this request (None without a key). Call inside the endpoint's tenant
    transaction, with the organization's context set."""
    if key is None:
        return None
    if not MIN_LENGTH <= len(key) <= MAX_LENGTH:
        raise problem(
            ProblemCode.VALIDATION_FAILED,
            422,
            detail=f"Idempotency-Key must be {MIN_LENGTH} to {MAX_LENGTH} characters",
        )
    digest = request_digest(method_path, body)
    params = {
        "u": user_id,
        "k": key,
        "o": organization_id,
        "m": method_path,
        "sha": digest,
        "ttl": TTL.total_seconds(),
    }
    if await session.scalar(_CLAIM, params):
        return Claim(user_id, key)
    row = (
        await session.execute(
            text(
                "SELECT method_path, request_sha256, response_status, response_body, "
                "expires_at <= now() AS expired FROM idempotency_keys "
                "WHERE user_id = :u AND key = :k FOR UPDATE"
            ),
            {"u": user_id, "k": key},
        )
    ).one_or_none()
    if row is None:  # the user's key in another organization (row-level security hides it)
        raise conflict(
            "This Idempotency-Key was used for another request", ProblemCode.IDEMPOTENCY_CONFLICT
        )
    if row.expired:
        await session.execute(
            text("DELETE FROM idempotency_keys WHERE user_id = :u AND key = :k"),
            {"u": user_id, "k": key},
        )
        await session.execute(_CLAIM, params)
        return Claim(user_id, key)
    if row.method_path != method_path or bytes(row.request_sha256) != digest:
        raise conflict(
            "This Idempotency-Key was used for another request", ProblemCode.IDEMPOTENCY_CONFLICT
        )
    if row.response_status is None:  # not reached: a claim commits with its response
        raise conflict("The first request with this Idempotency-Key is still in progress")
    return Stored(int(row.response_status), row.response_body)


async def store(session: AsyncSession, held: Claim | None, *, status: int, body: Any) -> None:
    """Store the response of the request that holds the key (JSON-ready ``body``)."""
    if held is None:
        return
    await session.execute(
        text(
            "UPDATE idempotency_keys SET response_status = :s, "
            "response_body = CAST(:b AS jsonb) WHERE user_id = :u AND key = :k"
        ),
        {"s": status, "b": json.dumps(body), "u": held.user_id, "k": held.key},
    )


async def delete_expired(session: AsyncSession) -> int:
    """Worker maintenance (``aifp_system``): remove keys past their 24 hours."""
    result = await session.execute(
        text(
            "DELETE FROM idempotency_keys WHERE ctid IN (SELECT ctid FROM idempotency_keys "
            "WHERE expires_at <= now() LIMIT :n)"
        ),
        {"n": EXPIRY_BATCH},
    )
    return int(result.rowcount or 0)  # type: ignore[attr-defined]
