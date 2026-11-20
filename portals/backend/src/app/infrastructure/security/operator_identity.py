from __future__ import annotations

import os
import re
from collections.abc import Mapping

OPERATOR_ACTOR_ENVIRONMENT_NAME = "OTC_OPERATOR_ACTOR_REF"
_ACTOR_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:@/-]{2,127}\Z")


class OperatorIdentityError(ValueError):
    pass


def require_operator_actor_ref(
    environment: Mapping[str, str] | None = None,
) -> str:
    """Resolve the supervisor-provided operator identity without using argv."""

    source = environment if environment is not None else os.environ
    candidate = source.get(OPERATOR_ACTOR_ENVIRONMENT_NAME, "").strip()
    if not _ACTOR_PATTERN.fullmatch(candidate):
        raise OperatorIdentityError(
            f"{OPERATOR_ACTOR_ENVIRONMENT_NAME} must contain a valid operator reference."
        )
    return candidate
