from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from datetime import UTC, datetime
from urllib.parse import quote

from app.common.totp import TOTPProvisioningData
from app.infrastructure.config.settings import Settings


def _pad_base32_secret(secret: str) -> str:
    return secret + ("=" * ((8 - len(secret) % 8) % 8))


class StandardTOTPService:
    def __init__(self, *, settings: Settings, issuer_name: str | None = None) -> None:
        self.issuer_name = issuer_name or settings.totp_issuer_name
        self.digits = settings.totp_digits
        self.period_seconds = settings.totp_period_seconds
        self.allowed_drift_steps = settings.totp_allowed_drift_steps
        self.secret_num_bytes = settings.totp_secret_num_bytes

    def generate_secret(self) -> str:
        return (
            base64.b32encode(secrets.token_bytes(self.secret_num_bytes)).decode("ascii").rstrip("=")
        )

    def build_provisioning_data(
        self,
        *,
        secret: str,
        account_name: str,
    ) -> TOTPProvisioningData:
        account_label = account_name.strip()
        label = f"{self.issuer_name}:{account_label}"
        otpauth_uri = (
            f"otpauth://totp/{quote(label)}"
            f"?secret={quote(secret)}"
            f"&issuer={quote(self.issuer_name)}"
            "&algorithm=SHA1"
            f"&digits={self.digits}"
            f"&period={self.period_seconds}"
        )
        return TOTPProvisioningData(
            otpauth_uri=otpauth_uri,
            manual_entry_key=secret,
            issuer=self.issuer_name,
            account_label=account_label,
        )

    def verify_code(
        self,
        *,
        secret: str,
        code: str,
        at_time: datetime | None = None,
    ) -> bool:
        timestamp = at_time or datetime.now(UTC)
        counter = int(timestamp.timestamp()) // self.period_seconds
        for offset in range(-self.allowed_drift_steps, self.allowed_drift_steps + 1):
            if self._generate_code(secret=secret, counter=counter + offset) == code:
                return True
        return False

    def _generate_code(self, *, secret: str, counter: int) -> str:
        key = base64.b32decode(_pad_base32_secret(secret), casefold=True)
        msg = counter.to_bytes(8, "big")
        digest = hmac.new(key, msg, hashlib.sha1).digest()
        offset = digest[-1] & 0x0F
        binary = (
            ((digest[offset] & 0x7F) << 24)
            | ((digest[offset + 1] & 0xFF) << 16)
            | ((digest[offset + 2] & 0xFF) << 8)
            | (digest[offset + 3] & 0xFF)
        )
        value = binary % (10**self.digits)
        return f"{value:0{self.digits}d}"
