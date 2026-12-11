"""Credential encryption at rest — wire-compatible with dima/src/lib/crypto/secrets.ts.

Format:  enc:v1:<kid>:<iv b64url>:<ciphertext||tag b64url>
  - AES-256-GCM, 12-byte random IV, 16-byte tag appended to the ciphertext.
  - kid = first 8 hex chars of sha256(raw key) so rotated keys are selectable.
  - Values without the prefix are legacy plaintext and are returned unchanged.
"""

from __future__ import annotations

import base64
import hashlib
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

PREFIX = "enc:v1:"


class CryptoError(Exception):
    pass


def _b64d(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _b64e(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _load_key(raw: str) -> bytes:
    key = base64.b64decode(raw)
    if len(key) != 32:
        raise CryptoError("Encryption keys must be 32 bytes, base64-encoded.")
    return key


def key_id(key: bytes) -> str:
    return hashlib.sha256(key).hexdigest()[:8]


class SecretBox:
    def __init__(self, current: str | None, previous: str | None = None) -> None:
        self._keys: dict[str, bytes] = {}
        self._current: bytes | None = None
        for raw in (current, previous):
            if raw:
                k = _load_key(raw)
                self._keys[key_id(k)] = k
                if self._current is None:
                    self._current = k

    @property
    def enabled(self) -> bool:
        return self._current is not None

    def encrypt(self, plaintext: str) -> str:
        if self._current is None:
            raise CryptoError("TOKEN_ENCRYPTION_KEY is not configured.")
        iv = os.urandom(12)
        ct = AESGCM(self._current).encrypt(iv, plaintext.encode(), None)
        return f"{PREFIX}{key_id(self._current)}:{_b64e(iv)}:{_b64e(ct)}"

    def decrypt(self, value: str | None) -> str | None:
        if value is None or not value.startswith(PREFIX):
            return value
        try:
            kid, iv, ct = value[len(PREFIX) :].split(":")
        except ValueError as exc:
            raise CryptoError("Malformed encrypted value.") from exc
        key = self._keys.get(kid)
        if key is None:
            raise CryptoError(f"No key available for key id {kid}.")
        return AESGCM(key).decrypt(_b64d(iv), _b64d(ct), None).decode()


_box: SecretBox | None = None


def get_box() -> SecretBox:
    global _box
    if _box is None:
        from executive_service.config import get_settings

        s = get_settings()
        _box = SecretBox(
            s.token_encryption_key.get_secret_value() if s.token_encryption_key else None,
            s.token_encryption_key_previous.get_secret_value() if s.token_encryption_key_previous else None,
        )
    return _box


def reveal(value: str | None) -> str | None:
    """Best-effort decrypt for read paths: undecryptable values are treated as absent."""
    try:
        return get_box().decrypt(value)
    except Exception:
        return None
