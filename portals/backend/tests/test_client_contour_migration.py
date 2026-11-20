from __future__ import annotations

import asyncio
import inspect
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from alembic import command
from app.infrastructure.config.settings import Settings, get_settings
from app.infrastructure.security.contours import PortalContour
from app.infrastructure.security.session_lifecycle import SessionRevocationReason
from app.modules.admin.infrastructure.db.repository import SQLAlchemyAdminRepository
from app.modules.auth_hub.infrastructure.db.repository import SQLAlchemyAuthHubRepository

PROJECT_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def postgres_database_url() -> Iterator[str]:
    source_url = make_url(Settings().database_url)
    database_name = f"otc_cpf_s2_{uuid4().hex}"
    maintenance_url = source_url.set(database="postgres")
    asyncio.run(_create_database(maintenance_url, database_name))
    try:
        yield source_url.set(database=database_name).render_as_string(hide_password=False)
    finally:
        asyncio.run(_drop_database(maintenance_url, database_name))


def _alembic_config(database_url: str, monkeypatch: pytest.MonkeyPatch) -> Config:
    monkeypatch.setenv("OTC_DATABASE_URL", database_url)
    get_settings.cache_clear()
    return Config(str(PROJECT_ROOT / "alembic.ini"))


async def _create_database(maintenance_url: URL, database_name: str) -> None:
    assert database_name.startswith("otc_cpf_s2_")
    engine = create_async_engine(maintenance_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            connection = await connection.execution_options(isolation_level="AUTOCOMMIT")
            await connection.execute(text(f'CREATE DATABASE "{database_name}"'))
    finally:
        await engine.dispose()


async def _drop_database(maintenance_url: URL, database_name: str) -> None:
    assert database_name.startswith("otc_cpf_s2_")
    engine = create_async_engine(maintenance_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            connection = await connection.execution_options(isolation_level="AUTOCOMMIT")
            await connection.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = :database_name AND pid <> pg_backend_pid()"
                ),
                {"database_name": database_name},
            )
            await connection.execute(text(f'DROP DATABASE "{database_name}"'))
    finally:
        await engine.dispose()


async def _execute(database_url: str, statement: str, parameters: dict | None = None):
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            result = await connection.execute(text(statement), parameters or {})
            if result.returns_rows:
                return result.mappings().all()
            return None
    finally:
        await engine.dispose()


async def _insert_shared_rows(
    database_url: str,
    *,
    contour: str,
    email: str,
    suffix: str,
    token_purpose: str | None = None,
    session_has_idle_lifecycle: bool = True,
) -> dict[str, UUID]:
    account_id = uuid4()
    account_subject_id = uuid4()
    token_id = uuid4()
    session_id = uuid4()
    now = datetime.now(UTC)
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO auth_hub_accounts "
                    "(id, email, email_normalized, contour, subject_id, password_hash, status) "
                    "VALUES (:id, :email, :email, :contour, :subject_id, :password_hash, 'active')"
                ),
                {
                    "id": account_id,
                    "email": email,
                    "contour": contour,
                    "subject_id": account_subject_id,
                    "password_hash": f"hash-{suffix}",
                },
            )
            token_values = {
                "id": token_id,
                "token_hash": suffix.rjust(64, "0"),
                "contour": contour,
                "subject_id": account_subject_id,
                "email": email,
                "expires_at": now + timedelta(hours=1),
            }
            if token_purpose is None:
                token_statement = (
                    "INSERT INTO auth_hub_password_setup_tokens "
                    "(id, token_hash, contour, subject_id, email, expires_at) "
                    "VALUES (:id, :token_hash, :contour, :subject_id, :email, :expires_at)"
                )
            else:
                token_values["purpose"] = token_purpose
                token_statement = (
                    "INSERT INTO auth_hub_password_setup_tokens "
                    "(id, token_hash, contour, subject_id, email, purpose, expires_at) "
                    "VALUES (:id, :token_hash, :contour, :subject_id, :email, "
                    ":purpose, :expires_at)"
                )
            await connection.execute(text(token_statement), token_values)
            session_values = {
                "id": session_id,
                "contour": contour,
                "subject_id": account_subject_id,
                "refresh_hash": f"r{suffix}".rjust(64, "0"),
                "csrf_hash": f"c{suffix}".rjust(64, "0"),
                "last_seen_at": now,
                "expires_at": now + timedelta(hours=1),
                "idle_expires_at": now + timedelta(minutes=30),
            }
            if session_has_idle_lifecycle:
                session_statement = (
                    "INSERT INTO auth_sessions "
                    "(id, contour, subject_id, refresh_token_hash, csrf_token_hash, "
                    "token_version, last_seen_at, expires_at, idle_expires_at) VALUES "
                    "(:id, :contour, :subject_id, :refresh_hash, :csrf_hash, 1, "
                    ":last_seen_at, :expires_at, :idle_expires_at)"
                )
            else:
                session_statement = (
                    "INSERT INTO auth_sessions "
                    "(id, contour, subject_id, refresh_token_hash, csrf_token_hash, "
                    "token_version, expires_at) VALUES "
                    "(:id, :contour, :subject_id, :refresh_hash, :csrf_hash, 1, "
                    ":expires_at)"
                )
            await connection.execute(text(session_statement), session_values)
    finally:
        await engine.dispose()
    return {"account": account_id, "token": token_id, "session": session_id}


async def _assert_contour_rejected(
    database_url: str,
    table_name: str,
    contour: str,
    *,
    token_has_purpose: bool = False,
    session_has_idle_lifecycle: bool = True,
) -> None:
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            with pytest.raises(IntegrityError):
                if table_name == "auth_hub_accounts":
                    await connection.execute(
                        text(
                            "INSERT INTO auth_hub_accounts "
                            "(id, email, email_normalized, contour, subject_id, status) "
                            "VALUES (:id, 'invalid@example.test', 'invalid@example.test', "
                            ":contour, :subject_id, 'active')"
                        ),
                        {"id": uuid4(), "contour": contour, "subject_id": uuid4()},
                    )
                elif table_name == "auth_hub_password_setup_tokens":
                    token_values = {
                        "id": uuid4(),
                        "token_hash": uuid4().hex.rjust(64, "0"),
                        "contour": contour,
                        "subject_id": uuid4(),
                        "expires_at": datetime.now(UTC) + timedelta(hours=1),
                    }
                    if token_has_purpose:
                        token_values["purpose"] = "setup"
                        token_statement = (
                            "INSERT INTO auth_hub_password_setup_tokens "
                            "(id, token_hash, contour, subject_id, email, purpose, "
                            "expires_at) VALUES (:id, :token_hash, :contour, "
                            ":subject_id, 'invalid@example.test', :purpose, :expires_at)"
                        )
                    else:
                        token_statement = (
                            "INSERT INTO auth_hub_password_setup_tokens "
                            "(id, token_hash, contour, subject_id, email, expires_at) "
                            "VALUES (:id, :token_hash, :contour, :subject_id, "
                            "'invalid@example.test', :expires_at)"
                        )
                    await connection.execute(text(token_statement), token_values)
                else:
                    if session_has_idle_lifecycle:
                        session_statement = (
                            "INSERT INTO auth_sessions "
                            "(id, contour, subject_id, refresh_token_hash, "
                            "csrf_token_hash, token_version, last_seen_at, "
                            "expires_at, idle_expires_at) VALUES "
                            "(:id, :contour, :subject_id, :refresh_hash, "
                            ":csrf_hash, 1, :last_seen_at, :expires_at, "
                            ":idle_expires_at)"
                        )
                    else:
                        session_statement = (
                            "INSERT INTO auth_sessions "
                            "(id, contour, subject_id, refresh_token_hash, "
                            "csrf_token_hash, token_version, expires_at) VALUES "
                            "(:id, :contour, :subject_id, :refresh_hash, "
                            ":csrf_hash, 1, :expires_at)"
                        )
                    await connection.execute(
                        text(session_statement),
                        {
                            "id": uuid4(),
                            "contour": contour,
                            "subject_id": uuid4(),
                            "refresh_hash": uuid4().hex.rjust(64, "0"),
                            "csrf_hash": uuid4().hex.rjust(64, "0"),
                            "last_seen_at": datetime.now(UTC),
                            "expires_at": datetime.now(UTC) + timedelta(hours=1),
                            "idle_expires_at": datetime.now(UTC)
                            + timedelta(minutes=30),
                        },
                    )
            await transaction.rollback()
    finally:
        await engine.dispose()


async def _assert_same_contour_email_duplicate_rejected(database_url: str) -> None:
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            with pytest.raises(IntegrityError):
                await connection.execute(
                    text(
                        "INSERT INTO auth_hub_accounts "
                        "(id, email, email_normalized, contour, subject_id, status) "
                        "VALUES (:id, 'shared@example.test', 'shared@example.test', "
                        "'client_panel', :subject_id, 'active')"
                    ),
                    {"id": uuid4(), "subject_id": uuid4()},
                )
            await transaction.rollback()
    finally:
        await engine.dispose()


async def _assert_auth_hub_repository_isolates_shared_email(database_url: str) -> None:
    engine = create_async_engine(database_url, poolclass=NullPool)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with session_factory() as session:
            repository = SQLAlchemyAuthHubRepository(session)
            admin = await repository.get_account_by_email_and_contour(
                email_normalized="shared@example.test",
                contour=PortalContour.ADMIN_PANEL,
            )
            client = await repository.get_account_by_email_and_contour(
                email_normalized="shared@example.test",
                contour=PortalContour.CLIENT_PANEL,
            )
            missing = await repository.get_account_by_email_and_contour(
                email_normalized="missing@example.test",
                contour=PortalContour.CLIENT_PANEL,
            )
        assert admin is not None and admin.contour == PortalContour.ADMIN_PANEL
        assert client is not None and client.contour == PortalContour.CLIENT_PANEL
        assert admin.subject_id != client.subject_id
        assert missing is None
    finally:
        await engine.dispose()


def test_0008_upgrade_preserves_admin_rows_and_accepts_only_two_contours(
    postgres_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = _alembic_config(postgres_database_url, monkeypatch)
    command.upgrade(config, "0007_cross_contour_hardening")
    admin_ids = asyncio.run(
        _insert_shared_rows(
            postgres_database_url,
            contour="admin_panel",
            email="shared@example.test",
            suffix="admin",
            session_has_idle_lifecycle=False,
        )
    )

    command.upgrade(config, "0015_session_lifecycle")
    client_ids = asyncio.run(
        _insert_shared_rows(
            postgres_database_url,
            contour="client_panel",
            email="shared@example.test",
            suffix="client",
            token_purpose="setup",
        )
    )

    rows = asyncio.run(
        _execute(
            postgres_database_url,
            "SELECT id, contour FROM auth_hub_accounts ORDER BY contour",
        )
    )
    assert {(row["id"], row["contour"]) for row in rows} == {
        (admin_ids["account"], "admin_panel"),
        (client_ids["account"], "client_panel"),
    }
    asyncio.run(_assert_auth_hub_repository_isolates_shared_email(postgres_database_url))
    asyncio.run(_assert_same_contour_email_duplicate_rejected(postgres_database_url))
    for table_name in (
        "auth_hub_accounts",
        "auth_hub_password_setup_tokens",
        "auth_sessions",
    ):
        asyncio.run(
            _assert_contour_rejected(
                postgres_database_url,
                table_name,
                "partner_panel",
                token_has_purpose=True,
            )
        )


def test_0008_clean_downgrade_restores_admin_only_checks(
    postgres_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = _alembic_config(postgres_database_url, monkeypatch)
    command.upgrade(config, "0015_session_lifecycle")
    admin_ids = asyncio.run(
        _insert_shared_rows(
            postgres_database_url,
            contour="admin_panel",
            email="admin@example.test",
            suffix="admin",
            token_purpose="setup",
        )
    )

    command.downgrade(config, "0007_cross_contour_hardening")

    rows = asyncio.run(
        _execute(
            postgres_database_url,
            "SELECT id, contour FROM auth_hub_accounts",
        )
    )
    assert rows == [{"id": admin_ids["account"], "contour": "admin_panel"}]
    for table_name in (
        "auth_hub_accounts",
        "auth_hub_password_setup_tokens",
        "auth_sessions",
    ):
        asyncio.run(
            _assert_contour_rejected(
                postgres_database_url,
                table_name,
                "client_panel",
                session_has_idle_lifecycle=False,
            )
        )


def test_0008_downgrade_refuses_client_rows_without_partial_schema_change(
    postgres_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = _alembic_config(postgres_database_url, monkeypatch)
    command.upgrade(config, "0015_session_lifecycle")
    asyncio.run(
        _insert_shared_rows(
            postgres_database_url,
            contour="client_panel",
            email="client@example.test",
            suffix="client",
            token_purpose="setup",
        )
    )

    with pytest.raises(
        RuntimeError,
        match="Cannot downgrade 0008_client_contour_foundation while client_panel rows exist",
    ):
        command.downgrade(config, "0007_cross_contour_hardening")

    revision = asyncio.run(
        _execute(postgres_database_url, "SELECT version_num FROM alembic_version")
    )
    # PostgreSQL transactional DDL rolls the whole downgrade request back to
    # the pre-call S6 head when the 0008 guard refuses its ancestor step.
    assert revision == [{"version_num": "0015_session_lifecycle"}]
    asyncio.run(
        _insert_shared_rows(
            postgres_database_url,
            contour="client_panel",
            email="second-client@example.test",
            suffix="second-client",
            token_purpose="setup",
        )
    )


def test_refresh_repository_cas_contains_every_security_predicate() -> None:
    source = inspect.getsource(SQLAlchemyAdminRepository.rotate_session_if_current)

    assert "AuthSessionModel.contour == contour.value" in source
    assert "AuthSessionModel.id == session_id" in source
    assert "AuthSessionModel.refresh_token_hash == expected_refresh_token_hash" in source
    assert "AuthSessionModel.token_version == expected_token_version" in source
    assert "AuthSessionModel.revoked_at.is_(None)" in source
    assert "AuthSessionModel.reuse_detected_at.is_(None)" in source
    assert "AuthSessionModel.expires_at > now" in source
    assert ".returning(AuthSessionModel)" in source


def test_refresh_repository_real_postgres_race_is_fail_closed(
    postgres_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = _alembic_config(postgres_database_url, monkeypatch)
    command.upgrade(config, "0015_session_lifecycle")

    asyncio.run(_run_refresh_race(postgres_database_url))


async def _run_refresh_race(database_url: str) -> None:
    session_id = uuid4()
    subject_id = uuid4()
    old_refresh_hash = "0" * 64
    now = datetime.now(UTC)
    engine = create_async_engine(database_url, poolclass=NullPool)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO auth_sessions "
                    "(id, contour, subject_id, refresh_token_hash, csrf_token_hash, "
                    "token_version, last_seen_at, expires_at, idle_expires_at) VALUES "
                    "(:id, 'admin_panel', :subject_id, :refresh_hash, :csrf_hash, "
                    "1, :last_seen_at, :expires_at, :idle_expires_at)"
                ),
                {
                    "id": session_id,
                    "subject_id": subject_id,
                    "refresh_hash": old_refresh_hash,
                    "csrf_hash": "c" * 64,
                    "last_seen_at": now,
                    "expires_at": now + timedelta(hours=1),
                    "idle_expires_at": now + timedelta(minutes=30),
                },
            )

        async def rotate_once(marker: str):
            async with session_factory() as session:
                repository = SQLAlchemyAdminRepository(session, settings=Settings())
                rotated = await repository.rotate_session_if_current(
                    contour=PortalContour.ADMIN_PANEL,
                    session_id=session_id,
                    expected_refresh_token_hash=old_refresh_hash,
                    expected_token_version=1,
                    new_refresh_token_hash=marker * 64,
                    new_csrf_token_hash=marker.upper() * 64,
                    now=now,
                    expires_at=now + timedelta(hours=2),
                    idle_expires_at=now + timedelta(hours=1),
                )
                if rotated is None:
                    await repository.mark_session_reuse(
                        contour=PortalContour.ADMIN_PANEL,
                        session_id=session_id,
                        now=now + timedelta(microseconds=1),
                        reason=SessionRevocationReason.REFRESH_REUSE,
                    )
                await session.commit()
                return rotated

        results = await asyncio.gather(rotate_once("a"), rotate_once("b"))

        assert sum(result is not None for result in results) == 1
        assert sum(result is None for result in results) == 1
        async with engine.connect() as connection:
            final = (
                await connection.execute(
                    text(
                        "SELECT refresh_token_hash, token_version, revoked_at, "
                        "revocation_reason, reuse_detected_at "
                        "FROM auth_sessions WHERE id = :id"
                    ),
                    {"id": session_id},
                )
            ).mappings().one()
        assert final["refresh_token_hash"] in {"a" * 64, "b" * 64}
        assert final["token_version"] == 2
        assert final["revoked_at"] is not None
        assert final["revocation_reason"] == "refresh_reuse"
        assert final["reuse_detected_at"] is not None
    finally:
        await engine.dispose()
