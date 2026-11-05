"""Envelope encryption (09 SC-14): AES-256-GCM payload, RSA-OAEP-SHA256 wrapped DEK, AAD binding."""

from __future__ import annotations

from dataclasses import replace
from uuid import UUID

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519
from pydantic import SecretStr

from aifp.core.sealing import (
    NONCE_BYTES,
    KeyRing,
    Sealed,
    Sealer,
    SealingError,
    UnsealError,
    aad,
    fingerprint,
    generate_key_pair_pem,
    keyring_from_pems,
    keyring_from_settings,
    load_private_key,
    load_public_key,
    sealer_from_settings,
)
from aifp.core.settings import Settings

ORG = UUID("00000000-0000-7000-8000-0000000000a1")
RECORD = UUID("00000000-0000-7000-8000-0000000000c1")
SECRET = "sk-ant-api03-EXAMPLE-not-a-real-key-0123456789abcdefWXYZ"


@pytest.fixture(scope="module")
def pems() -> tuple[tuple[str, str], tuple[str, str]]:
    return generate_key_pair_pem(), generate_key_pair_pem()


@pytest.fixture(scope="module")
def sealer(pems: tuple[tuple[str, str], tuple[str, str]]) -> Sealer:
    return Sealer(load_public_key(pems[0][1]), kek_id=1)


@pytest.fixture(scope="module")
def ring(pems: tuple[tuple[str, str], tuple[str, str]]) -> KeyRing:
    return KeyRing({1: load_private_key(pems[0][0])})


def _aad(**overrides: object) -> bytes:
    values: dict[str, object] = {
        "organization_id": ORG,
        "table": "provider_credentials",
        "record_id": RECORD,
        "purpose": "provider_credential",
    }
    values.update(overrides)
    return aad(**values)  # type: ignore[arg-type]


def _unseal(ring: KeyRing, sealed: Sealed, associated_data: bytes) -> str:
    return ring.unseal(
        ciphertext=sealed.ciphertext,
        nonce=sealed.nonce,
        wrapped_dek=sealed.wrapped_dek,
        kek_id=sealed.kek_id,
        associated_data=associated_data,
    )


def test_round_trip(sealer: Sealer, ring: KeyRing) -> None:
    sealed = sealer.seal(SECRET, _aad())
    assert _unseal(ring, sealed, _aad()) == SECRET
    assert sealed.kek_id == 1
    assert len(sealed.nonce) == NONCE_BYTES
    assert SECRET.encode() not in sealed.ciphertext
    assert len(sealed.wrapped_dek) == 3072 // 8  # one RSA-3072 block


def test_aad_format() -> None:
    assert _aad() == f"{ORG}|provider_credentials|{RECORD}|provider_credential".encode()
    assert aad(organization_id=None, table="t", record_id=RECORD, purpose="p").startswith(b"|t|")


def test_every_seal_uses_a_fresh_dek_and_nonce(sealer: Sealer) -> None:
    first, second = sealer.seal(SECRET, _aad()), sealer.seal(SECRET, _aad())
    assert first.nonce != second.nonce
    assert first.ciphertext != second.ciphertext
    assert first.wrapped_dek != second.wrapped_dek
    assert first.fingerprint == second.fingerprint


@pytest.mark.parametrize(
    "overrides",
    [
        {"record_id": UUID("00000000-0000-7000-8000-0000000000c2")},
        {"organization_id": UUID("00000000-0000-7000-8000-0000000000b1")},
        {"organization_id": None},
        {"table": "project_env_secrets"},
        {"purpose": "git_credential"},
    ],
)
def test_a_value_moved_to_another_row_or_purpose_does_not_decrypt(
    sealer: Sealer, ring: KeyRing, overrides: dict[str, object]
) -> None:
    sealed = sealer.seal(SECRET, _aad())
    with pytest.raises(UnsealError):
        _unseal(ring, sealed, _aad(**overrides))


@pytest.mark.parametrize("field", ["ciphertext", "nonce", "wrapped_dek"])
def test_tampering_is_detected(sealer: Sealer, ring: KeyRing, field: str) -> None:
    sealed = sealer.seal(SECRET, _aad())
    value = bytearray(getattr(sealed, field))
    value[0] ^= 0x01
    tampered = replace(sealed, **{field: bytes(value)})  # type: ignore[arg-type]
    with pytest.raises(UnsealError) as caught:
        _unseal(ring, tampered, _aad())
    assert SECRET not in str(caught.value)


def test_another_kek_cannot_unseal(
    sealer: Sealer, pems: tuple[tuple[str, str], tuple[str, str]]
) -> None:
    sealed = sealer.seal(SECRET, _aad())
    other = KeyRing({1: load_private_key(pems[1][0])})
    with pytest.raises(UnsealError, match="could not be decrypted"):
        _unseal(other, sealed, _aad())


def test_unknown_generation(sealer: Sealer, ring: KeyRing) -> None:
    sealed = replace(sealer.seal(SECRET, _aad()), kek_id=7)
    with pytest.raises(UnsealError, match="kek_id 7"):
        _unseal(ring, sealed, _aad())


def test_rotation_ring_holds_the_previous_generation(
    pems: tuple[tuple[str, str], tuple[str, str]],
) -> None:
    (old_private, old_public), (new_private, new_public) = pems
    old_sealed = Sealer(load_public_key(old_public), kek_id=1).seal(SECRET, _aad())
    new_sealed = Sealer(load_public_key(new_public), kek_id=2).seal(SECRET, _aad())
    ring = keyring_from_pems(new_private, 2, previous=old_private)
    assert ring.kek_ids == {1, 2}
    assert _unseal(ring, old_sealed, _aad()) == SECRET
    assert _unseal(ring, new_sealed, _aad()) == SECRET
    assert ring.matches(load_public_key(new_public), 2)
    assert not ring.matches(load_public_key(old_public), 2)
    with pytest.raises(SealingError, match="AIFP_MASTER_KEY_ID >= 2"):
        keyring_from_pems(new_private, 1, previous=old_private)


def test_fingerprint() -> None:
    fp = fingerprint(SECRET)
    assert fp.startswith("…WXYZ ")
    assert len(fp.split(" ")[1]) == 8
    assert SECRET[:-4] not in fp
    short = fingerprint("abc123")
    assert short.startswith("… ")
    assert "123" not in short


def test_key_loading_rules(pems: tuple[tuple[str, str], tuple[str, str]]) -> None:
    private, public = pems[0]
    escaped = public.replace("\n", "\\n")  # single-line env values
    assert load_public_key(escaped).key_size == 3072
    small_private, small_public = generate_key_pair_pem(bits=2048)
    with pytest.raises(SealingError, match="at least 3072"):
        load_public_key(small_public)
    with pytest.raises(SealingError, match="at least 3072"):
        load_private_key(small_private)
    with pytest.raises(SealingError, match="not a valid"):
        load_public_key("not a key")
    with pytest.raises(SealingError, match="not a valid"):
        load_private_key(public)
    ed = ed25519.Ed25519PrivateKey.generate()
    ed_public = ed.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    with pytest.raises(SealingError, match="must be an RSA key"):
        load_public_key(ed_public.decode())
    with pytest.raises(SealingError):
        KeyRing({})
    with pytest.raises(SealingError):
        Sealer(load_public_key(public), kek_id=0)
    assert load_private_key(private).key_size == 3072


def test_settings_factories(pems: tuple[tuple[str, str], tuple[str, str]]) -> None:
    private, public = pems[0]
    empty = Settings()
    assert sealer_from_settings(empty) is None
    assert keyring_from_settings(empty) is None
    configured = Settings(
        master_public_key=SecretStr(public), master_key=SecretStr(private), master_key_id=3
    )
    sealer = sealer_from_settings(configured)
    ring = keyring_from_settings(configured)
    assert sealer is not None
    assert ring is not None
    assert sealer.kek_id == 3
    assert ring.kek_ids == {3}
    assert ring.matches(sealer.public_key, 3)
