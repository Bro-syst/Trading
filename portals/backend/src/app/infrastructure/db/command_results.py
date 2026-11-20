from __future__ import annotations

from typing import Any, cast

from sqlalchemy.engine import CursorResult
from sqlalchemy.engine.result import Result


def affected_row_count(result: Result[Any]) -> int:
    """Return the row count for a SQL command result at the adapter boundary."""

    return cast(CursorResult[Any], result).rowcount
