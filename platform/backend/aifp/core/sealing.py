"""Envelope encryption for sealed secrets (09 SC-14, 05 §1 "Sealed secrets").

- Payload: AES-256-GCM under a fresh random 256-bit data key (DEK) per record, 96-bit random nonce.
- DEK wrapping: RSA-OAEP with SHA-256 (MGF1-SHA-256) under the key-encryption key (KEK), an RSA key
  pair of at least 3072 bits. ``kek_id`` records the KEK generation (SC-17 rotation).
- AAD binds a ciphertext to its row: ``"{organization_id}|{table}|{record_id}|{purpose}"``
  (``organization_id`` is empty for platform rows). A value copied to another row, table or purpose
  fails to decrypt.

The ``api`` holds only the public key (:class:`Sealer`): it can seal, never unseal. Only the
``worker`` holds private keys (:class:`KeyRing`). Plaintext is never logged or put in exception
messages; Python strings cannot be wiped, so callers keep plaintext in the narrowest scope.
"""

from __future__ import annotations

import hashlib
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from uuid import UUID

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from aifp.core.settings import Settings

MIN_RSA_BITS = 3072
DEK_BYTES = 32
NONCE_BYTES = 12
# Below this length the last four characters would reveal too much of the secret.
FINGERPRINT_MIN_LENGTH_FOR_SUFFIX = 16

_OAEP = padding.OAEP(
    mgf=padding.MGF1(algorithm=hashes.SHA256()), algorithm=hashes.SHA256(), label=None
)


class SealingError(Exception):
    """Key material is missing, malformed or too weak. Messages never contain secret values."""


class UnsealError(SealingError):
    """A sealed value could not be decrypted (wrong key, wrong row binding or tampering)."""


@dataclass(frozen=True, slots=True)
class Sealed:
    """The five stored columns of a sealed value (05 §1.1 ``SEALED()``)."""

    ciphertext: bytes
    nonce: bytes
    wrapped_dek: bytes
    kek_id: int
    fingerprint: str


def aad(*, organization_id: UUID | None, table: str, record_id: UUID, purpose: str) -> bytes:
    """Additional authenticated data that binds a sealed value to one row and purpose."""
    org = str(organization_id) if organization_id is not None else ""
    return f"{org}|{table}|{record_id}|{purpose}".encode()


def fingerprint(secret: str) -> str:
    """Display-only identifier: ``…<last 4> <first 8 hex of SHA-256>`` (09 SC-14).

    Short secrets show only the hash prefix, so the suffix never discloses a large share of them.
    """
    digest = hashlib.sha256(secret.encode()).hexdigest()[:8]
    if len(secret) < FINGERPRINT_MIN_LENGTH_FOR_SUFFIX:
        return f"… {digest}"
    return f"…{secret[-4:]} {digest}"


def _pem_bytes(pem: str) -> bytes:
    # Env files cannot hold multi-line values portably; accept PEM with literal "\n" escapes too.
    text = pem.strip().replace("\\n", "\n")
    return text.encode()


def load_public_key(pem: str) -> rsa.RSAPublicKey:
    try:
        key = serialization.load_pem_public_key(_pem_bytes(pem))
    except (ValueError, TypeError) as exc:
        msg = "the KEK public key is not a valid PEM public key"
        raise SealingError(msg) from exc
    if not isinstance(key, rsa.RSAPublicKey):
        msg = "the KEK public key must be an RSA key"
        raise SealingError(msg)
    if key.key_size < MIN_RSA_BITS:
        msg = f"the KEK public key has {key.key_size} bits; at least {MIN_RSA_BITS} are required"
        raise SealingError(msg)
    return key


def load_private_key(pem: str) -> rsa.RSAPrivateKey:
    try:
        key = serialization.load_pem_private_key(_pem_bytes(pem), password=None)
    except (ValueError, TypeError) as exc:
        msg = "the KEK private key is not a valid unencrypted PEM private key"
        raise SealingError(msg) from exc
    if not isinstance(key, rsa.RSAPrivateKey):
        msg = "the KEK private key must be an RSA key"
        raise SealingError(msg)
    if key.key_size < MIN_RSA_BITS:
        msg = f"the KEK private key has {key.key_size} bits; at least {MIN_RSA_BITS} are required"
        raise SealingError(msg)
    return key


def _public_numbers_equal(a: rsa.RSAPublicKey, b: rsa.RSAPublicKey) -> bool:
    return a.public_numbers() == b.public_numbers()


class Sealer:
    """Seals with the current KEK public key (the ``api`` side)."""

    def __init__(self, public_key: rsa.RSAPublicKey, kek_id: int) -> None:
        if kek_id < 1:
            msg = "kek_id must be >= 1"
            raise SealingError(msg)
        self.public_key = public_key
        self.kek_id = kek_id

    def seal(self, secret: str, associated_data: bytes) -> Sealed:
        dek = AESGCM.generate_key(bit_length=DEK_BYTES * 8)
        nonce = secrets.token_bytes(NONCE_BYTES)
        ciphertext = AESGCM(dek).encrypt(nonce, secret.encode(), associated_data)
        wrapped = self.public_key.encrypt(dek, _OAEP)
        return Sealed(
            ciphertext=ciphertext,
            nonce=nonce,
            wrapped_dek=wrapped,
            kek_id=self.kek_id,
            fingerprint=fingerprint(secret),
        )


class KeyRing:
    """Private KEKs by generation (the ``worker`` side). Unseals; seals only through
    :meth:`sealer`, for values the worker obtains itself (an OAuth token it receives or
    refreshes, 17 §6), never one the api handed it."""

    def __init__(self, keys: Mapping[int, rsa.RSAPrivateKey]) -> None:
        if not keys:
            msg = "a key ring needs at least one private key"
            raise SealingError(msg)
        self._keys = dict(keys)

    @property
    def kek_ids(self) -> frozenset[int]:
        return frozenset(self._keys)

    def sealer(self) -> Sealer:
        """A sealer for the current (highest) generation, from its public half."""
        current = max(self._keys)
        return Sealer(self._keys[current].public_key(), current)

    def matches(self, public_key: rsa.RSAPublicKey, kek_id: int) -> bool:
        """True if ``public_key`` belongs to the private key held for ``kek_id``."""
        private = self._keys.get(kek_id)
        return private is not None and _public_numbers_equal(private.public_key(), public_key)

    def unseal(
        self,
        *,
        ciphertext: bytes,
        nonce: bytes,
        wrapped_dek: bytes,
        kek_id: int,
        associated_data: bytes,
    ) -> str:
        private = self._keys.get(kek_id)
        if private is None:
            msg = f"no private key is configured for kek_id {kek_id}"
            raise UnsealError(msg)
        try:
            dek = private.decrypt(wrapped_dek, _OAEP)
            plaintext = AESGCM(dek).decrypt(nonce, ciphertext, associated_data)
        except (ValueError, InvalidTag) as exc:
            # Wrong key, a value moved to another row (AAD mismatch) or tampering. No detail leaks.
            msg = f"sealed value could not be decrypted (kek_id {kek_id})"
            raise UnsealError(msg) from exc
        return plaintext.decode()


def keyring_from_pems(current: str, current_id: int, previous: str | None = None) -> KeyRing:
    """The worker's ring: the current KEK plus, during rotation, the previous generation."""
    keys = {current_id: load_private_key(current)}
    if previous:
        if current_id <= 1:
            msg = "AIFP_MASTER_KEY_PREVIOUS needs AIFP_MASTER_KEY_ID >= 2 (it is generation id - 1)"
            raise SealingError(msg)
        keys[current_id - 1] = load_private_key(previous)
    return KeyRing(keys)


def sealer_from_settings(settings: Settings) -> Sealer | None:
    """The api's sealer, or None when ``AIFP_MASTER_PUBLIC_KEY`` is not configured."""
    if settings.master_public_key is None:
        return None
    key = load_public_key(settings.master_public_key.get_secret_value())
    return Sealer(key, settings.master_key_id)


def keyring_from_settings(settings: Settings) -> KeyRing | None:
    """The worker's key ring, or None when ``AIFP_MASTER_KEY`` is not configured."""
    if settings.master_key is None:
        return None
    previous = settings.master_key_previous
    return keyring_from_pems(
        settings.master_key.get_secret_value(),
        settings.master_key_id,
        previous.get_secret_value() if previous is not None else None,
    )


def generate_key_pair_pem(bits: int = MIN_RSA_BITS) -> tuple[str, str]:
    """(private PEM, public PEM) for tests and local dev. Production keys: 12 §9 (openssl)."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=bits)
    private = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    public = (
        key.public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode()
    )
    return private, public
