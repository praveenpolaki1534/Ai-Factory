from __future__ import annotations

import hashlib

import pytest
from argon2 import PasswordHasher

from aifp.core.errors import ProblemError
from aifp.core.pagination import CURSOR_TTL_S, decode_cursor, encode_cursor
from aifp.core.ratelimit import TokenBucketLimiter
from aifp.core.security import (
    PasswordPolicyError,
    check_password_policy,
    csrf_matches,
    csrf_token,
    hash_password,
    hash_token,
    new_token,
    verify_password,
)

GOOD = "violet-harbour-quantum-77"


def test_hash_uses_sc01_parameters() -> None:
    encoded = hash_password(GOOD)
    assert encoded.startswith("$argon2id$v=19$m=65536,t=3,p=4$")
    assert verify_password(encoded, GOOD).ok
    assert not verify_password(encoded, GOOD + "x").ok


def test_nfkc_normalisation_before_hashing() -> None:
    # Full-width digits normalise to ASCII, so both spellings verify.
    fullwidth_sevens = chr(0xFF17) * 2  # FULLWIDTH DIGIT SEVEN x2
    encoded = hash_password(f"harbour-quantum-{fullwidth_sevens}")
    assert verify_password(encoded, "harbour-quantum-77").ok


def test_rehash_flag_when_parameters_change() -> None:
    weak = PasswordHasher(time_cost=1, memory_cost=8192, parallelism=1).hash(GOOD)
    check = verify_password(weak, GOOD)
    assert check.ok
    assert check.needs_rehash


def test_unknown_account_and_garbage_hash_never_verify() -> None:
    assert not verify_password(None, GOOD).ok
    assert not verify_password("not-a-hash", GOOD).ok


@pytest.mark.parametrize(
    ("password", "message"),
    [
        ("short-pw", "at least 12"),
        ("x" * 129, "at most 128"),
        ("Password1234", "known data breaches"),  # case-insensitive match
        ("correct horse battery staple", "known data breaches"),
    ],
)
def test_password_policy_rejections(password: str, message: str) -> None:
    with pytest.raises(PasswordPolicyError, match=message):
        check_password_policy(password)


def test_password_policy_accepts_long_unique_passphrase() -> None:
    assert check_password_policy(GOOD) == GOOD


def test_tokens_are_random_and_stored_as_sha256() -> None:
    raw, digest = new_token()
    assert len(raw) >= 43
    assert digest == hashlib.sha256(raw.encode()).digest() == hash_token(raw)
    assert new_token()[0] != raw


def test_csrf_token_binds_to_session() -> None:
    token = csrf_token("secret-a", "session-1")
    assert csrf_matches("secret-a", "session-1", token)
    assert not csrf_matches("secret-a", "session-2", token)
    assert not csrf_matches("secret-b", "session-1", token)
    assert not csrf_matches("secret-a", "session-1", None)
    assert not csrf_matches("secret-a", "session-1", "")


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_token_bucket_limits_and_refills() -> None:
    clock = FakeClock()
    limiter = TokenBucketLimiter(capacity=3, per_seconds=60, clock=clock)
    assert all(limiter.hit("ip").allowed for _ in range(3))
    denied = limiter.hit("ip")
    assert not denied.allowed
    assert denied.retry_after_s == 20  # one token per 20 s
    assert limiter.hit("other-ip").allowed  # buckets are per key
    clock.now += 20
    assert limiter.hit("ip").allowed


def test_cursor_roundtrip_and_expiry() -> None:
    cursor = encode_cursor({"v": "2026-11-04T10:00:00+00:00", "id": "abc"}, now=1_000_000)
    assert decode_cursor(cursor, now=1_000_100)["id"] == "abc"
    with pytest.raises(ProblemError) as expired:
        decode_cursor(cursor, now=1_000_000 + CURSOR_TTL_S + 1)
    assert expired.value.problem.status == 422


@pytest.mark.parametrize("bad", ["", "not-base64!!", "eyJ0IjoiYSJ9", "W10"])
def test_malformed_cursors_are_422(bad: str) -> None:
    with pytest.raises(ProblemError) as error:
        decode_cursor(bad)
    assert error.value.problem.code.value == "validation_failed"
