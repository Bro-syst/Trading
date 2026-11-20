from __future__ import annotations

import base64
import binascii
import hashlib
import secrets
from typing import overload

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.infrastructure.config.settings import Settings


class SecretProtectionError(ValueError):
    pass


class SecretProtector:
    """Versioned authenticated encryption for TOTP secrets at rest."""

    _prefix = "sp2:"
    _nonce_size = 12
    _tag_size = 16
    _key_id_size = 16
    _hkdf_salt = b"otc:totp-secret:aes-gcm:v2"
    _hkdf_info = b"otc:totp-secret:key"
    _aad_prefix = b"otc:totp-secret:envelope:v2:"

    def __init__(self, settings: Settings) -> None:
        active_key = self._derive_key(settings.totp_secret_wrap_key)
        previous_keys = tuple(
            self._derive_key(value)
            for value in settings.totp_secret_previous_wrap_keys
        )
        self.active_key_id = self._key_id(active_key)
        self._keys = {
            self._key_id(key): key
            for key in (active_key, *previous_keys)
        }
        if len(self._keys) != 1 + len(previous_keys):
            raise SecretProtectionError("TOTP encryption key identifiers must be unique.")

    @overload
    def protect(self, value: None) -> None: ...

    @overload
    def protect(self, value: str) -> str: ...

    def protect(self, value: str | None) -> str | None:
        if value is None:
            return None
        if value.startswith(self._prefix):
            return self.rotate(value)
        if value.startswith("tp1:"):
            raise SecretProtectionError(
                "Legacy protected secrets must be migrated before runtime use."
            )
        nonce = secrets.token_bytes(self._nonce_size)
        plaintext = value.encode("utf-8")
        key = self._keys[self.active_key_id]
        ciphertext = AESGCM(key).encrypt(
            nonce,
            plaintext,
            self._associated_data(self.active_key_id),
        )
        payload = nonce + ciphertext
        encoded = base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")
        return f"{self._prefix}{self.active_key_id}:{encoded}"

    @overload
    def reveal(self, value: None) -> None: ...

    @overload
    def reveal(self, value: str) -> str: ...

    def reveal(self, value: str | None) -> str | None:
        if value is None:
            return None
        if not value.startswith(self._prefix):
            raise SecretProtectionError(
                "TOTP secret is not protected by a supported envelope."
            )
        try:
            key_id, encoded = value.removeprefix(self._prefix).split(":", 1)
        except ValueError as exc:
            raise SecretProtectionError("Protected secret is malformed.") from exc
        if len(key_id) != self._key_id_size or any(
            character not in "0123456789abcdef" for character in key_id
        ):
            raise SecretProtectionError("Protected secret key identifier is malformed.")
        key = self._keys.get(key_id)
        if key is None:
            raise SecretProtectionError("Protected secret key is unavailable.")
        padded = encoded + ("=" * (-len(encoded) % 4))
        try:
            payload = base64.b64decode(
                padded.encode("ascii"),
                altchars=b"-_",
                validate=True,
            )
        except (ValueError, UnicodeEncodeError, binascii.Error) as exc:
            raise SecretProtectionError("Protected secret is malformed.") from exc
        minimum_size = self._nonce_size + self._tag_size + 1
        if len(payload) < minimum_size:
            raise SecretProtectionError("Protected secret is too short.")
        nonce = payload[: self._nonce_size]
        ciphertext = payload[self._nonce_size :]
        try:
            plaintext = AESGCM(key).decrypt(
                nonce,
                ciphertext,
                self._associated_data(key_id),
            )
        except InvalidTag:
            raise SecretProtectionError(
                "Protected secret authentication failed."
            ) from None
        try:
            return plaintext.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise SecretProtectionError("Protected secret plaintext is invalid.") from exc

    def rotate(self, value: str) -> str:
        key_id = self.key_id_for(value)
        plaintext = self.reveal(value)
        if key_id == self.active_key_id:
            return value
        return self.protect(plaintext)

    def needs_rotation(self, value: str) -> bool:
        return self.key_id_for(value) != self.active_key_id

    def key_id_for(self, value: str) -> str:
        if not value.startswith(self._prefix):
            raise SecretProtectionError(
                "TOTP secret is not protected by a supported envelope."
            )
        key_id, separator, _ = value.removeprefix(self._prefix).partition(":")
        if not separator or len(key_id) != self._key_id_size:
            raise SecretProtectionError("Protected secret is malformed.")
        return key_id

    @classmethod
    def _derive_key(cls, value: str) -> bytes:
        return HKDF(
            algorithm=hashes.SHA256(),
            length=32,
            salt=cls._hkdf_salt,
            info=cls._hkdf_info,
        ).derive(value.encode("utf-8"))

    @classmethod
    def _key_id(cls, key: bytes) -> str:
        return hashlib.sha256(key).hexdigest()[: cls._key_id_size]

    @classmethod
    def _associated_data(cls, key_id: str) -> bytes:
        return cls._aad_prefix + key_id.encode("ascii")
