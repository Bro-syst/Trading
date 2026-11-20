import pytest

from app.infrastructure.config.settings import Settings
from app.infrastructure.security.secret_protector import SecretProtectionError, SecretProtector


def test_secret_protector_wraps_and_reveals_totp_secret() -> None:
    protector = SecretProtector(Settings(cookie_secure=False))
    secret = "JBSWY3DPEHPK3PXP"

    protected = protector.protect(secret)

    assert protected is not None
    assert protected.startswith(f"sp2:{protector.active_key_id}:")
    assert secret not in protected
    assert protector.reveal(protected) == secret


def test_secret_protector_rejects_tampered_value() -> None:
    protector = SecretProtector(Settings(cookie_secure=False))
    protected = protector.protect("JBSWY3DPEHPK3PXP")
    assert protected is not None

    prefix = f"sp2:{protector.active_key_id}:"
    tamper_index = len(prefix)
    replacement = "A" if protected[tamper_index] != "A" else "B"
    tampered = f"{prefix}{replacement}{protected[tamper_index + 1:]}"

    with pytest.raises(SecretProtectionError):
        protector.reveal(tampered)


@pytest.mark.parametrize("value", ["LEGACYSECRET", "tp1:legacy-envelope"])
def test_secret_protector_rejects_plaintext_and_legacy_runtime_values(value: str) -> None:
    protector = SecretProtector(Settings(cookie_secure=False))

    with pytest.raises(SecretProtectionError):
        protector.reveal(value)


def test_secret_protector_decrypts_previous_key_and_rotates_to_active_key() -> None:
    old_key = "old-deployment-totp-wrap-key-0123456789abcdef"
    active_key = "active-deployment-totp-wrap-key-0123456789abcdef"
    old_protector = SecretProtector(
        Settings(cookie_secure=False, totp_secret_wrap_key=old_key)
    )
    protected_with_old_key = old_protector.protect("JBSWY3DPEHPK3PXP")
    assert protected_with_old_key is not None

    rotating_protector = SecretProtector(
        Settings(
            cookie_secure=False,
            totp_secret_wrap_key=active_key,
            totp_secret_previous_wrap_keys=(old_key,),
        )
    )

    assert rotating_protector.needs_rotation(protected_with_old_key)
    assert rotating_protector.reveal(protected_with_old_key) == "JBSWY3DPEHPK3PXP"
    rotated = rotating_protector.rotate(protected_with_old_key)
    assert rotated.startswith(f"sp2:{rotating_protector.active_key_id}:")
    assert not rotating_protector.needs_rotation(rotated)
    assert rotating_protector.reveal(rotated) == "JBSWY3DPEHPK3PXP"


def test_secret_protector_rejects_envelope_when_key_is_not_configured() -> None:
    protected = SecretProtector(
        Settings(
            cookie_secure=False,
            totp_secret_wrap_key="retired-totp-wrap-key-0123456789abcdef",
        )
    ).protect("JBSWY3DPEHPK3PXP")
    assert protected is not None

    with pytest.raises(SecretProtectionError, match="key is unavailable"):
        SecretProtector(
            Settings(
                cookie_secure=False,
                totp_secret_wrap_key="active-totp-wrap-key-0123456789abcdef",
            )
        ).reveal(protected)


def test_protect_is_idempotent_for_current_envelope() -> None:
    protector = SecretProtector(Settings(cookie_secure=False))
    protected = protector.protect("JBSWY3DPEHPK3PXP")
    assert protected is not None

    assert protector.protect(protected) == protected
