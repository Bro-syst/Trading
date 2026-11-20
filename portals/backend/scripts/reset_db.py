# ruff: noqa: E402

from __future__ import annotations

import argparse
import asyncio
import fcntl
import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.engine.url import make_url

from alembic import command

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = PROJECT_ROOT / "src"
ALEMBIC_INI_PATH = PROJECT_ROOT / "alembic.ini"
RESET_CONFIRMATION_TOKEN = "RESET"
RESET_LOCK_PATH = PROJECT_ROOT / ".tmp" / "otc-db-reset.lock"

if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from app.infrastructure.config.settings import get_settings
from app.infrastructure.db.engine import create_database_engine, dispose_engine
from app.infrastructure.db.migration_environment import validate_migration_environment
from app.infrastructure.db.session import clear_session_factory


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Drop and recreate the PostgreSQL public schema for local "
            "OTC Desk Backend."
        )
    )
    parser.add_argument(
        "--env",
        choices=("dev", "test"),
        required=True,
        help="Required disposable target environment.",
    )
    parser.add_argument(
        "--seed",
        action="store_true",
        help="Reserved flag for future seed loading. Currently no-op.",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Skip interactive confirmation prompt.",
    )
    return parser


def build_alembic_config() -> Config:
    return Config(str(ALEMBIC_INI_PATH))


def get_alembic_head_revision(config: Config) -> str:
    script_directory = ScriptDirectory.from_config(config)
    head_revision = script_directory.get_current_head()
    if head_revision is None:
        raise RuntimeError("Alembic head revision is not configured.")
    return head_revision


def upgrade_database_to_head() -> str:
    config = build_alembic_config()
    command.upgrade(config, "head")
    return get_alembic_head_revision(config)


@contextmanager
def reset_lock() -> Iterator[None]:
    RESET_LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    with RESET_LOCK_PATH.open("w", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def print_reset_warning() -> None:
    settings = get_settings()
    print("")
    print("Внимание: будет полностью удалена текущая схема public и все данные в ней.")
    print(f"Database URL: {_safe_database_url(settings.database_url)}")
    print("Команда предназначена только для локальной разработки и тестового контура.")
    print("Если продолжить, существующие таблицы и данные будут безвозвратно удалены.")
    print("")


def _safe_database_url(database_url: str) -> str:
    return make_url(database_url).render_as_string(hide_password=True)


def request_reset_confirmation() -> bool:
    print_reset_warning()
    try:
        answer = input(f"Для подтверждения введите {RESET_CONFIRMATION_TOKEN}: ").strip()
    except EOFError:
        print("Операция отменена: подтверждение не получено.", file=sys.stderr)
        return False

    if answer != RESET_CONFIRMATION_TOKEN:
        print("Операция отменена. Данные не изменялись.", file=sys.stderr)
        return False

    return True


async def reset_database(*, env_name: str, seed: bool = False) -> None:
    with reset_lock():
        get_settings.cache_clear()
        clear_session_factory()
        await dispose_engine()
        settings = get_settings()
        validate_migration_environment(
            app_env=settings.app_env,
            selected_environment=env_name,
        )
        if settings.app_env == "prod" or env_name == "prod":
            raise RuntimeError("Refusing to reset database when OTC_APP_ENV=prod.")
        if settings.database_schema != "public":
            raise RuntimeError("Use a fresh database for the shared Trading and auth schemas.")
        previous_migration_environment = os.environ.get(
            "OTC_MIGRATION_ENVIRONMENT"
        )
        os.environ["OTC_MIGRATION_ENVIRONMENT"] = env_name
        engine = None
        try:
            engine = create_database_engine(
                settings,
                use_null_pool=True,
            )
            async with engine.begin() as connection:
                await connection.execute(
                    text(
                        """
                        SELECT pg_terminate_backend(pid)
                          FROM pg_stat_activity
                         WHERE datname = current_database()
                           AND pid <> pg_backend_pid()
                        """
                    )
                )
                await connection.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
                await connection.execute(text("CREATE SCHEMA public"))
                await connection.execute(text("GRANT ALL ON SCHEMA public TO CURRENT_USER"))

            await engine.dispose()
            engine = None
            head_revision = await asyncio.to_thread(upgrade_database_to_head)

            print("[reset-db] Схема public успешно пересоздана.")
            print(f"[reset-db] Схема синхронизирована с migration head: {head_revision}")

            if seed:
                print(
                    "[reset-db] Флаг --seed получен, но загрузка seed-данных "
                    "пока не реализована."
                )
        finally:
            if engine is not None:
                await engine.dispose()
            if previous_migration_environment is None:
                os.environ.pop("OTC_MIGRATION_ENVIRONMENT", None)
            else:
                os.environ[
                    "OTC_MIGRATION_ENVIRONMENT"
                ] = previous_migration_environment


def main() -> int:
    args = build_parser().parse_args()
    if not args.yes and not request_reset_confirmation():
        return 1
    asyncio.run(reset_database(env_name=args.env, seed=args.seed))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
