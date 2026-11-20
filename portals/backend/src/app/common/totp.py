from __future__ import annotations

from dataclasses import dataclass, field

from app.common.api_errors import APIError


@dataclass(frozen=True)
class TOTPProvisioningData:
    otpauth_uri: str = field(repr=False)
    manual_entry_key: str = field(repr=False)
    issuer: str
    account_label: str


def validate_totp_code(*, code: str, digits: int) -> str:
    candidate = code.strip()
    if len(candidate) != digits or not candidate.isdigit():
        raise APIError(
            status_code=400,
            code="totp_code_invalid",
            message="Invalid TOTP code.",
        )
    return candidate
