from __future__ import annotations

import asyncio
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection

from app.infrastructure.config.settings import Settings
from app.infrastructure.db.engine import get_engine

PROJECT_ROOT = Path(__file__).resolve().parents[4]
ALEMBIC_INI_PATH = PROJECT_ROOT / "alembic.ini"


@dataclass(frozen=True)
class ReadinessCheckResult:
    ready: bool
    reason: str | None
    checks: dict[str, str]


@cache
def get_expected_migration_head() -> str:
    config = Config(str(ALEMBIC_INI_PATH))
    script_directory = ScriptDirectory.from_config(config)
    head_revision = script_directory.get_current_head()
    if head_revision is None:
        raise RuntimeError("Alembic head revision is not configured.")
    return head_revision


async def evaluate_runtime_readiness(settings: Settings) -> ReadinessCheckResult:
    try:
        return await asyncio.wait_for(
            _probe_database_and_schema(settings),
            timeout=float(settings.operational_readiness_timeout_seconds),
        )
    except TimeoutError:
        return ReadinessCheckResult(
            ready=False,
            reason="timeout",
            checks={"database": "fail", "schema": "unknown"},
        )
    except SQLAlchemyError:
        return ReadinessCheckResult(
            ready=False,
            reason="database_unavailable",
            checks={"database": "fail", "schema": "unknown"},
        )
    except Exception:
        return ReadinessCheckResult(
            ready=False,
            reason="runtime_check_failed",
            checks={"database": "fail", "schema": "unknown"},
        )


async def _probe_database_and_schema(settings: Settings) -> ReadinessCheckResult:
    engine = get_engine(settings)
    async with engine.connect() as connection:
        await connection.execute(text("SELECT 1"))
        current_revision = await _fetch_current_migration_revision(connection)

    if current_revision is None:
        return ReadinessCheckResult(
            ready=False,
            reason="schema_revision_unavailable",
            checks={"database": "ok", "schema": "fail"},
        )

    if current_revision != get_expected_migration_head():
        return ReadinessCheckResult(
            ready=False,
            reason="schema_revision_mismatch",
            checks={"database": "ok", "schema": "fail"},
        )

    return ReadinessCheckResult(
        ready=True,
        reason=None,
        checks={"database": "ok", "schema": "ok"},
    )


async def _fetch_current_migration_revision(connection: AsyncConnection) -> str | None:
    try:
        result = await connection.execute(text("SELECT version_num FROM alembic_version"))
    except SQLAlchemyError:
        return None
    return result.scalar_one_or_none()
