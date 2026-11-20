from __future__ import annotations

PASSWORD_MIN_LENGTH = 8
PASSWORD_MAX_LENGTH = 256


class PasswordPolicyViolation(ValueError):
    """Stable, secret-free signal that a candidate password is not acceptable."""

    def __init__(self) -> None:
        super().__init__("Password does not meet the password policy.")


def validate_password(password: str) -> str:
    """Validate the one Backend-authoritative policy without retaining the value."""

    if (
        not PASSWORD_MIN_LENGTH <= len(password) <= PASSWORD_MAX_LENGTH
        or not any("A" <= character <= "Z" for character in password)
        or not any("a" <= character <= "z" for character in password)
        or not any("0" <= character <= "9" for character in password)
        or "\x00" in password
        or "\r" in password
        or "\n" in password
    ):
        raise PasswordPolicyViolation
    return password
