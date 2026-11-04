"""Identifiers (03 §13): UUIDv7 primary keys and request IDs.

Python 3.12 has no ``uuid.uuid7``; this implements RFC 9562 §5.7:
``unix_ts_ms (48) | ver=7 (4) | rand_a (12) | var=0b10 (2) | rand_b (62)``.
IDs sort by creation millisecond; ordering within one millisecond is random.
"""

from __future__ import annotations

import os
import re
import time
import uuid

_UUID_VERSION = 7
_MAX_TS_MS = (1 << 48) - 1
_RAND_BYTES = 10  # 80 random bits; 74 are used
_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{8,128}$")


def uuid7(*, timestamp_ms: int | None = None, random_bytes: bytes | None = None) -> uuid.UUID:
    ms = time.time_ns() // 1_000_000 if timestamp_ms is None else timestamp_ms
    if not 0 <= ms <= _MAX_TS_MS:
        msg = f"timestamp_ms out of range for UUIDv7: {ms}"
        raise ValueError(msg)
    rand = os.urandom(_RAND_BYTES) if random_bytes is None else random_bytes
    if len(rand) != _RAND_BYTES:
        msg = f"random_bytes must be exactly {_RAND_BYTES} bytes"
        raise ValueError(msg)

    rand_int = int.from_bytes(rand, "big")
    rand_a = rand_int >> 68 & 0xFFF  # 12 bits
    rand_b = rand_int & ((1 << 62) - 1)  # 62 bits
    value = (ms << 80) | (_UUID_VERSION << 76) | (rand_a << 64) | (0b10 << 62) | rand_b
    return uuid.UUID(int=value)


def uuid7_timestamp_ms(value: uuid.UUID) -> int:
    if value.version != _UUID_VERSION:
        msg = "not a UUIDv7"
        raise ValueError(msg)
    return value.int >> 80


def new_request_id() -> str:
    return f"req_{uuid7().hex}"


def sanitize_request_id(candidate: str | None) -> str:
    """Accept a caller-supplied ``X-Request-ID`` only if it is short and log-safe."""
    if candidate and _REQUEST_ID.fullmatch(candidate):
        return candidate
    return new_request_id()
