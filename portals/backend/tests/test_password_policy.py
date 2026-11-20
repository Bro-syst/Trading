import pytest

from app.infrastructure.security.password_policy import (
    PASSWORD_MAX_LENGTH,
    PASSWORD_MIN_LENGTH,
    PasswordPolicyViolation,
    validate_password,
)


@pytest.mark.parametrize(
    "password",
    [
        "StrongPass1",
        "Long password With Digits 2026",
        "A1" + "a" * (PASSWORD_MAX_LENGTH - 2),
    ],
)
def test_shared_password_policy_accepts_supported_passwords(password: str) -> None:
    assert validate_password(password) == password


@pytest.mark.parametrize(
    "password",
    [
        "A1" + "a" * (PASSWORD_MIN_LENGTH - 3),
        "alllowercase1",
        "ALLUPPERCASE1",
        "NoDigitsHere",
        "StrongPass1\x00",
        "StrongPass1\r",
        "StrongPass1\n",
        "A1" + "a" * (PASSWORD_MAX_LENGTH - 1),
    ],
)
def test_shared_password_policy_rejects_invalid_values_without_echo(
    password: str,
) -> None:
    with pytest.raises(PasswordPolicyViolation) as exc_info:
        validate_password(password)

    assert password not in str(exc_info.value)
    assert password not in repr(exc_info.value)
