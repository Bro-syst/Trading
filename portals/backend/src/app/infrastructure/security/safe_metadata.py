from __future__ import annotations

import re
from collections.abc import Mapping

UNSAFE_KEY_PATTERN = re.compile(
    r"(^|_)(token|secret|password|passcode|code|otp|totp|recovery|private|key)(_|$)"
)
CAMEL_CASE_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
NON_WORD_SEPARATOR = re.compile(r"[^a-zA-Z0-9]+")


class UnsafeMetadataError(ValueError):
    pass


def assert_safe_metadata_keys(value: object, *, path: str = "metadata") -> None:
    if isinstance(value, Mapping):
        for key, nested_value in value.items():
            key_text = str(key)
            normalized_key = _normalize_metadata_key(key_text)
            if UNSAFE_KEY_PATTERN.search(normalized_key):
                raise UnsafeMetadataError(f"Unsafe metadata key: {path}.{key_text}")
            assert_safe_metadata_keys(nested_value, path=f"{path}.{key_text}")
    elif isinstance(value, (list, tuple)):
        for index, nested_value in enumerate(value):
            assert_safe_metadata_keys(nested_value, path=f"{path}[{index}]")


def safe_metadata_copy(value: Mapping[str, object] | None, *, path: str = "metadata") -> dict:
    copied = dict(value or {})
    assert_safe_metadata_keys(copied, path=path)
    return copied


def _normalize_metadata_key(value: str) -> str:
    with_camel_boundaries = CAMEL_CASE_BOUNDARY.sub("_", value.strip())
    with_separators = NON_WORD_SEPARATOR.sub("_", with_camel_boundaries)
    return with_separators.strip("_").lower()
