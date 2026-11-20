from __future__ import annotations

import hmac
from urllib.parse import urlparse

SAFE_METHODS = {"GET", "HEAD", "OPTIONS", "TRACE"}


class CSRFValidationError(ValueError):
    pass


def enforce_csrf_and_same_origin(
    *,
    method: str,
    csrf_cookie: str | None,
    csrf_header: str | None,
    origin: str | None,
    referer: str | None,
    allowed_origins: tuple[str, ...],
) -> None:
    if method.upper() in SAFE_METHODS:
        return

    if not csrf_cookie or not csrf_header:
        raise CSRFValidationError("Missing CSRF token.")

    if not hmac.compare_digest(csrf_cookie, csrf_header):
        raise CSRFValidationError("CSRF token mismatch.")

    if not is_allowed_same_origin(origin=origin, referer=referer, allowed_origins=allowed_origins):
        raise CSRFValidationError("Same-origin validation failed.")


def is_allowed_same_origin(
    *,
    origin: str | None,
    referer: str | None,
    allowed_origins: tuple[str, ...],
) -> bool:
    normalized_allowed = {_normalize_origin(value) for value in allowed_origins}
    normalized_allowed.discard(None)

    if origin:
        return _normalize_origin(origin) in normalized_allowed
    if referer:
        return _normalize_origin(referer) in normalized_allowed
    return False


def _normalize_origin(value: str) -> str | None:
    parsed = urlparse(value)
    if not parsed.scheme or not parsed.netloc:
        return None
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"
