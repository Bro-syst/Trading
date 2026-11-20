from __future__ import annotations


class PlatformAdminManagementError(Exception):
    """Stable application error exposed by operator management adapters."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


class PlatformAdminIdentityInvariantError(RuntimeError):
    """Raised when the Admin and Auth Hub identity aggregate has drifted."""
