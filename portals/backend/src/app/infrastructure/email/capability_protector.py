from __future__ import annotations

import base64
import binascii
import hashlib
import json
import secrets
from uuid import UUID

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.infrastructure.config.settings import Settings
from app.infrastructure.email.contracts import (
    PasswordDeliveryCapability,
    PasswordDeliveryPurpose,
)
from app.infrastructure.security.contours import PortalContour


class PasswordDeliveryProtectionError(ValueError):
    pass


class PasswordDeliveryCapabilityProtector:
    """AEAD keyring for a password capability persisted only as ciphertext."""

    _prefix = "pd1:"
    _nonce_size = 12
    _tag_size = 16
    _key_id_size = 16
    _hkdf_salt = b"otc:password-delivery:aes-gcm:v1"
    _hkdf_info = b"otc:password-delivery:key"
    _aad_prefix = b"otc:password-delivery:envelope:v1:"

    def __init__(self, settings: Settings) -> None:
        active_key = self._derive_key(settings.password_delivery_wrap_key)
        previous_keys = tuple(
            self._derive_key(value)
            for value in settings.password_delivery_previous_wrap_keys
        )
        self.active_key_id = self._key_id(active_key)
        self._keys = {
            self._key_id(key): key
            for key in (active_key, *previous_keys)
        }
        if len(self._keys) != 1 + len(previous_keys):
            raise PasswordDeliveryProtectionError(
                "Password-delivery encryption key identifiers must be unique."
            )

    def protect(
        self,
        *,
        token: str,
        recipient_email: str,
        outbox_id: UUID,
        token_id: UUID,
        contour: PortalContour,
        purpose: PasswordDeliveryPurpose,
        template_key: str,
    ) -> str:
        if not token or not recipient_email:
            raise PasswordDeliveryProtectionError(
                "Password-delivery capability input is invalid."
            )
        payload = json.dumps(
            {"token": token, "recipient_email": recipient_email},
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
        nonce = secrets.token_bytes(self._nonce_size)
        key = self._keys[self.active_key_id]
        ciphertext = AESGCM(key).encrypt(
            nonce,
            payload,
            self._associated_data(
                key_id=self.active_key_id,
                outbox_id=outbox_id,
                token_id=token_id,
                contour=contour,
                purpose=purpose,
                template_key=template_key,
            ),
        )
        encoded = base64.urlsafe_b64encode(nonce + ciphertext).decode("ascii").rstrip("=")
        return f"{self._prefix}{self.active_key_id}:{encoded}"

    def reveal(
        self,
        value: str,
        *,
        outbox_id: UUID,
        token_id: UUID,
        contour: PortalContour,
        purpose: PasswordDeliveryPurpose,
        template_key: str,
    ) -> PasswordDeliveryCapability:
        if not value.startswith(self._prefix):
            raise PasswordDeliveryProtectionError(
                "Password-delivery capability uses an unsupported envelope."
            )
        try:
            key_id, encoded = value.removeprefix(self._prefix).split(":", 1)
        except ValueError as exc:
            raise PasswordDeliveryProtectionError(
                "Password-delivery capability is malformed."
            ) from exc
        if len(key_id) != self._key_id_size or any(
            character not in "0123456789abcdef" for character in key_id
        ):
            raise PasswordDeliveryProtectionError(
                "Password-delivery key identifier is malformed."
            )
        key = self._keys.get(key_id)
        if key is None:
            raise PasswordDeliveryProtectionError(
                "Password-delivery encryption key is unavailable."
            )
        padded = encoded + ("=" * (-len(encoded) % 4))
        try:
            encrypted = base64.b64decode(
                padded.encode("ascii"),
                altchars=b"-_",
                validate=True,
            )
        except (ValueError, UnicodeEncodeError, binascii.Error) as exc:
            raise PasswordDeliveryProtectionError(
                "Password-delivery capability is malformed."
            ) from exc
        canonical_encoded = (
            base64.urlsafe_b64encode(encrypted).decode("ascii").rstrip("=")
        )
        if not secrets.compare_digest(canonical_encoded, encoded):
            raise PasswordDeliveryProtectionError(
                "Password-delivery capability is malformed."
            )
        if len(encrypted) < self._nonce_size + self._tag_size + 1:
            raise PasswordDeliveryProtectionError(
                "Password-delivery capability is too short."
            )
        try:
            plaintext = AESGCM(key).decrypt(
                encrypted[: self._nonce_size],
                encrypted[self._nonce_size :],
                self._associated_data(
                    key_id=key_id,
                    outbox_id=outbox_id,
                    token_id=token_id,
                    contour=contour,
                    purpose=purpose,
                    template_key=template_key,
                ),
            )
        except InvalidTag:
            raise PasswordDeliveryProtectionError(
                "Password-delivery capability authentication failed."
            ) from None
        try:
            decoded = json.loads(plaintext.decode("utf-8"))
            token = decoded["token"]
            recipient_email = decoded["recipient_email"]
        except (UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError) as exc:
            raise PasswordDeliveryProtectionError(
                "Password-delivery capability plaintext is invalid."
            ) from exc
        if not isinstance(token, str) or not token or not isinstance(recipient_email, str):
            raise PasswordDeliveryProtectionError(
                "Password-delivery capability plaintext is invalid."
            )
        return PasswordDeliveryCapability(token=token, recipient_email=recipient_email)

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
    def _associated_data(
        cls,
        *,
        key_id: str,
        outbox_id: UUID,
        token_id: UUID,
        contour: PortalContour,
        purpose: PasswordDeliveryPurpose,
        template_key: str,
    ) -> bytes:
        binding = ":".join(
            (
                key_id,
                str(outbox_id),
                str(token_id),
                contour.value,
                purpose,
                template_key,
            )
        )
        return cls._aad_prefix + binding.encode("ascii")
