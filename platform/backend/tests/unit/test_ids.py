from __future__ import annotations

import uuid

import pytest
from hypothesis import given
from hypothesis import strategies as st

from aifp.core.ids import (
    new_request_id,
    sanitize_request_id,
    uuid7,
    uuid7_timestamp_ms,
)

MAX_TS_MS = (1 << 48) - 1


@given(
    timestamp_ms=st.integers(min_value=0, max_value=MAX_TS_MS),
    random_bytes=st.binary(min_size=10, max_size=10),
)
def test_uuid7_layout(timestamp_ms: int, random_bytes: bytes) -> None:
    value = uuid7(timestamp_ms=timestamp_ms, random_bytes=random_bytes)

    assert value.version == 7
    assert value.variant == uuid.RFC_4122
    assert uuid7_timestamp_ms(value) == timestamp_ms


@given(
    earlier=st.integers(min_value=0, max_value=MAX_TS_MS - 1),
    delta=st.integers(min_value=1, max_value=10_000),
    rand_a=st.binary(min_size=10, max_size=10),
    rand_b=st.binary(min_size=10, max_size=10),
)
def test_uuid7_sorts_by_millisecond(earlier: int, delta: int, rand_a: bytes, rand_b: bytes) -> None:
    later = min(earlier + delta, MAX_TS_MS)
    first = uuid7(timestamp_ms=earlier, random_bytes=rand_a)
    second = uuid7(timestamp_ms=later, random_bytes=rand_b)
    assert first < second


def test_uuid7_defaults_are_unique() -> None:
    assert len({uuid7() for _ in range(1000)}) == 1000


@pytest.mark.parametrize("bad", [-1, MAX_TS_MS + 1])
def test_uuid7_rejects_out_of_range_timestamp(bad: int) -> None:
    with pytest.raises(ValueError, match="out of range"):
        uuid7(timestamp_ms=bad)


def test_uuid7_rejects_wrong_random_length() -> None:
    with pytest.raises(ValueError, match="exactly 10 bytes"):
        uuid7(random_bytes=b"short")


def test_timestamp_of_non_v7_is_rejected() -> None:
    with pytest.raises(ValueError, match="not a UUIDv7"):
        uuid7_timestamp_ms(uuid.uuid4())


def test_request_ids() -> None:
    generated = new_request_id()
    assert generated.startswith("req_")
    assert sanitize_request_id("req_abc12345") == "req_abc12345"
    # Unsafe or oversized caller values are replaced, not echoed into logs.
    for unsafe in [None, "", "short", "has space in it", "x" * 200, "inject\nnewline"]:
        assert sanitize_request_id(unsafe).startswith("req_")
