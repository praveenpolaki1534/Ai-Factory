"""Opaque keyset cursors (13 §1.6, 05 §5.6): base64url JSON, valid for 24 hours."""

from __future__ import annotations

import base64
import binascii
import json
import time
from typing import Any

from aifp.core.errors import ProblemCode, ProblemError, problem

CURSOR_TTL_S = 24 * 60 * 60
DEFAULT_LIMIT = 50
MAX_LIMIT = 200


def invalid_cursor(message: str = "Invalid cursor") -> ProblemError:
    return problem(ProblemCode.VALIDATION_FAILED, 422, message)


def encode_cursor(values: dict[str, Any], *, now: float | None = None) -> str:
    payload = {**values, "t": int(now if now is not None else time.time())}
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str, *, now: float | None = None) -> dict[str, Any]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode()))
    except (binascii.Error, ValueError, UnicodeDecodeError) as exc:
        raise invalid_cursor() from exc
    if not isinstance(data, dict) or not isinstance(data.get("t"), int):
        raise invalid_cursor()
    if (now if now is not None else time.time()) - data["t"] > CURSOR_TTL_S:
        raise invalid_cursor("Cursor expired; restart from the first page")
    return data
