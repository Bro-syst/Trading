from __future__ import annotations


class ClientIAMError(Exception):
    def __init__(self, *, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class ClientAuthError(Exception):
    """Transport-neutral Client authentication failure with a stable code only."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class ClientUserEmailConflict(Exception):
    """Persistence-level normalized e-mail conflict without driver details."""


class ClientWorkspaceConflict(Exception):
    """Persistence-level single-workspace conflict without driver details."""


class ClientManagementError(Exception):
    """Transport-neutral Admin-operated Client management failure."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def client_error(code: str) -> ClientIAMError:
    messages = {
        "client_account_not_found": "Client account not found.",
        "client_user_not_found": "Client user not found.",
        "client_user_email_exists": "A Client Portal user with this e-mail already exists.",
        "client_account_inactive": "Client account is inactive.",
        "client_workspace_exists": (
            "A Client account already exists and Trading allows exactly one. "
            "Run list-accounts to get its id, then add-user --account-id <id> "
            "to add a user; no data was changed."
        ),
        "client_invalid_role": "Client user role is invalid.",
        "client_invalid_status_transition": "Client lifecycle transition is invalid.",
        "client_password_invalid": "Password must contain between 8 and 256 characters.",
        "client_user_email_invalid": "Client user e-mail is invalid.",
        "client_operation_context_invalid": "Client operation context is invalid.",
    }
    return ClientIAMError(code=code, message=messages[code])
