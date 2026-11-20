from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import importlib.util
import secrets
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from alembic import command
from app.infrastructure.config.settings import Settings, get_settings
from app.infrastructure.security.contours import PortalContour
from app.infrastructure.security.secret_protector import (
    SecretProtectionError,
    SecretProtector,
)
from app.infrastructure.security.totp_key_rotation import TOTPSecretKeyRotationService

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SECRET = "JBSWY3DPEHPK3PXP"
WRAP_KEY = "migration-test-totp-wrap-key-0123456789abcdef"
NEW_WRAP_KEY = "rotation-test-active-wrap-key-0123456789abcdef"


def _load_rotation_script():
    script_path = PROJECT_ROOT / "scripts" / "totp_secret_key_cli.py"
    spec = importlib.util.spec_from_file_location("totp_key_cli_postgres", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def totp_aead_database_url(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    source_url = make_url(Settings().database_url)
    database_name = f"otc_totp_aead_{uuid4().hex}"
    maintenance_url = source_url.set(database="postgres")
    asyncio.run(_create_database(maintenance_url, database_name))
    database_url = source_url.set(database=database_name).render_as_string(
        hide_password=False
    )
    monkeypatch.setenv("OTC_DATABASE_URL", database_url)
    monkeypatch.setenv("OTC_TOTP_SECRET_WRAP_KEY", WRAP_KEY)
    get_settings.cache_clear()
    try:
        yield database_url
    finally:
        get_settings.cache_clear()
        asyncio.run(_drop_database(maintenance_url, database_name))


def test_0013_migrates_plaintext_and_legacy_totp_secrets_atomically(
    totp_aead_database_url: str,
) -> None:
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    command.upgrade(config, "0012_admin_totp_challenge")
    legacy = _legacy_protect(SECRET, WRAP_KEY)
    asyncio.run(
        _seed_all_secret_locations(
            totp_aead_database_url,
            admin_user_secret=SECRET,
            admin_enrollment_secret=legacy,
            client_user_secret=legacy,
            client_enrollment_secret=SECRET,
        )
    )

    command.upgrade(config, "head")

    rows = asyncio.run(_read_secret_rows(totp_aead_database_url))
    protector = SecretProtector(
        Settings(database_url=totp_aead_database_url, totp_secret_wrap_key=WRAP_KEY)
    )
    assert len(rows) == 4
    assert all(row["protected_secret"].startswith("sp2:") for row in rows)
    assert all(SECRET not in row["protected_secret"] for row in rows)
    assert all(protector.reveal(row["protected_secret"]) == SECRET for row in rows)
    assert asyncio.run(_revision(totp_aead_database_url)) == "0016_trading_workspace"

    with pytest.raises(
        RuntimeError,
        match="Cannot downgrade 0013_totp_secret_aead while TOTP secrets exist",
    ):
        command.downgrade(config, "0012_admin_totp_challenge")


def test_0013_rolls_back_every_row_when_one_legacy_secret_is_invalid(
    totp_aead_database_url: str,
) -> None:
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    command.upgrade(config, "0012_admin_totp_challenge")
    asyncio.run(
        _seed_all_secret_locations(
            totp_aead_database_url,
            admin_user_secret=SECRET,
            admin_enrollment_secret=_legacy_protect(SECRET, WRAP_KEY),
            client_user_secret="tp1:invalid-envelope",
            client_enrollment_secret=SECRET,
        )
    )

    with pytest.raises(RuntimeError, match="Cannot migrate TOTP secret"):
        command.upgrade(config, "head")

    assert asyncio.run(_revision(totp_aead_database_url)) == "0012_admin_totp_challenge"
    rows = asyncio.run(_read_secret_rows(totp_aead_database_url))
    protected_values = [row["protected_secret"] for row in rows]
    assert protected_values.count(SECRET) == 2
    assert "tp1:invalid-envelope" in protected_values
    assert sum(value.startswith("tp1:") for value in protected_values) == 2


def test_0013_fences_preexisting_and_blocked_legacy_writers(
    totp_aead_database_url: str,
) -> None:
    command.upgrade(
        Config(str(PROJECT_ROOT / "alembic.ini")),
        "0012_admin_totp_challenge",
    )
    asyncio.run(
        _seed_all_secret_locations(
            totp_aead_database_url,
            admin_user_secret=SECRET,
            admin_enrollment_secret=SECRET,
            client_user_secret=SECRET,
            client_enrollment_secret=SECRET,
        )
    )
    asyncio.run(_install_migration_pause_trigger(totp_aead_database_url))
    preexisting_writer_id = uuid4()
    writer_ready = threading.Event()
    release_preexisting_writer = threading.Event()
    preexisting_errors: list[Exception] = []
    migration_errors: list[Exception] = []
    blocked_errors: list[Exception] = []

    preexisting_writer = threading.Thread(
        target=_run_async_capture,
        args=(
            _preexisting_legacy_writer(
                totp_aead_database_url,
                admin_id=preexisting_writer_id,
                ready=writer_ready,
                release=release_preexisting_writer,
            ),
            preexisting_errors,
        ),
        daemon=True,
    )
    preexisting_writer.start()
    assert writer_ready.wait(timeout=5)

    migration = threading.Thread(
        target=_upgrade_head_capture,
        args=(migration_errors,),
        daemon=True,
    )
    migration.start()
    asyncio.run(
        _wait_for_admin_table_lock(
            totp_aead_database_url,
            granted=False,
        )
    )

    release_preexisting_writer.set()
    preexisting_writer.join(timeout=5)
    assert not preexisting_writer.is_alive()
    assert preexisting_errors == []
    asyncio.run(
        _wait_for_admin_table_lock(
            totp_aead_database_url,
            granted=True,
        )
    )

    blocked_writer = threading.Thread(
        target=_run_async_capture,
        args=(
            _blocked_legacy_writer(
                totp_aead_database_url,
                admin_id=preexisting_writer_id,
            ),
            blocked_errors,
        ),
        daemon=True,
    )
    blocked_writer.start()
    time.sleep(0.2)
    assert blocked_writer.is_alive()

    migration.join(timeout=15)
    blocked_writer.join(timeout=15)
    assert not migration.is_alive()
    assert not blocked_writer.is_alive()
    assert migration_errors == []
    assert len(blocked_errors) == 1
    assert isinstance(blocked_errors[0], IntegrityError)
    assert asyncio.run(_revision(totp_aead_database_url)) == "0016_trading_workspace"
    rows = asyncio.run(_read_secret_rows(totp_aead_database_url))
    assert len(rows) == 5
    assert all(row["protected_secret"].startswith("sp2:") for row in rows)


def test_rotation_service_rewraps_all_contours_and_is_idempotent(
    totp_aead_database_url: str,
) -> None:
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    command.upgrade(config, "head")
    old_protector = SecretProtector(
        Settings(database_url=totp_aead_database_url, totp_secret_wrap_key=WRAP_KEY)
    )
    old_envelope = old_protector.protect(SECRET)
    assert old_envelope is not None
    asyncio.run(
        _seed_all_secret_locations(
            totp_aead_database_url,
            admin_user_secret=old_envelope,
            admin_enrollment_secret=old_envelope,
            client_user_secret=old_envelope,
            client_enrollment_secret=old_envelope,
        )
    )
    settings = Settings(
        database_url=totp_aead_database_url,
        totp_secret_wrap_key=NEW_WRAP_KEY,
        totp_secret_previous_wrap_keys=(WRAP_KEY,),
    )

    first, second = asyncio.run(_rotate_twice(totp_aead_database_url, settings))

    assert first.scanned == 4
    assert first.rotated == 4
    assert second.scanned == 4
    assert second.rotated == 0
    rows = asyncio.run(_read_secret_rows(totp_aead_database_url))
    protector = SecretProtector(settings)
    assert all(
        row["protected_secret"].startswith(f"sp2:{protector.active_key_id}:")
        for row in rows
    )
    assert all(protector.reveal(row["protected_secret"]) == SECRET for row in rows)


def test_0013_constraints_reject_non_aead_writes_in_all_secret_locations(
    totp_aead_database_url: str,
) -> None:
    command.upgrade(Config(str(PROJECT_ROOT / "alembic.ini")), "head")
    protector = SecretProtector(
        Settings(database_url=totp_aead_database_url, totp_secret_wrap_key=WRAP_KEY)
    )
    protected = protector.protect(SECRET)
    assert protected is not None
    asyncio.run(
        _seed_all_secret_locations(
            totp_aead_database_url,
            admin_user_secret=protected,
            admin_enrollment_secret=protected,
            client_user_secret=protected,
            client_enrollment_secret=protected,
        )
    )

    rejected = asyncio.run(_reject_non_aead_updates(totp_aead_database_url))

    assert rejected == 4
    assert asyncio.run(_totp_aead_constraint_count(totp_aead_database_url)) == 4


def test_rotation_cli_commits_rows_and_audit_in_one_transaction(
    totp_aead_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    command.upgrade(Config(str(PROJECT_ROOT / "alembic.ini")), "head")
    old_envelope = _protected_with_old_key(totp_aead_database_url)
    asyncio.run(_seed_four_equal_envelopes(totp_aead_database_url, old_envelope))
    _configure_rotation(monkeypatch, totp_aead_database_url, include_previous=True)
    module = _load_rotation_script()

    asyncio.run(
        module.execute(
            SimpleNamespace(command="rotate", env="test"),
            correlation_id="rotation-cli-success",
        )
    )

    rows = asyncio.run(_read_secret_rows(totp_aead_database_url))
    audits = asyncio.run(_read_rotation_audits(totp_aead_database_url))
    active = SecretProtector(_rotation_settings(totp_aead_database_url))
    assert all(not active.needs_rotation(row["protected_secret"]) for row in rows)
    assert len(audits) == 1
    assert audits[0]["metadata_json"]["scanned"] == 4
    assert audits[0]["metadata_json"]["rotated"] == 4
    assert audits[0]["metadata_json"]["correlation_id"] == "rotation-cli-success"
    assert audits[0]["metadata_json"]["actor_kind"] == "operator"
    assert audits[0]["metadata_json"]["actor_ref"] == "operator:totp-suite"
    assert audits[0]["metadata_json"]["contour_scope"] == [
        PortalContour.ADMIN_PANEL.value,
        PortalContour.CLIENT_PANEL.value,
    ]
    assert audits[0]["metadata_json"]["result"] == "succeeded"


def test_rotation_cli_rolls_back_rows_when_audit_write_fails(
    totp_aead_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    command.upgrade(Config(str(PROJECT_ROOT / "alembic.ini")), "head")
    old_envelope = _protected_with_old_key(totp_aead_database_url)
    asyncio.run(_seed_four_equal_envelopes(totp_aead_database_url, old_envelope))
    _configure_rotation(monkeypatch, totp_aead_database_url, include_previous=True)
    module = _load_rotation_script()

    class FailingAuditWriter:
        def __init__(self, _session) -> None:
            pass

        async def write(self, _event):
            raise RuntimeError("forced audit failure")

    monkeypatch.setattr(module, "SecurityAuditEventWriter", FailingAuditWriter)

    with pytest.raises(RuntimeError, match="forced audit failure"):
        asyncio.run(
            module.execute(
                SimpleNamespace(command="rotate", env="test"),
                correlation_id="rotation-cli-rollback",
            )
        )

    rows = asyncio.run(_read_secret_rows(totp_aead_database_url))
    assert {row["protected_secret"] for row in rows} == {old_envelope}
    assert asyncio.run(_read_rotation_audits(totp_aead_database_url)) == []


def test_concurrent_rotation_cli_runs_serialize_and_remain_idempotent(
    totp_aead_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    command.upgrade(Config(str(PROJECT_ROOT / "alembic.ini")), "head")
    old_envelope = _protected_with_old_key(totp_aead_database_url)
    asyncio.run(_seed_four_equal_envelopes(totp_aead_database_url, old_envelope))
    _configure_rotation(monkeypatch, totp_aead_database_url, include_previous=True)
    module = _load_rotation_script()

    async def rotate_twice() -> None:
        await asyncio.gather(
            module.execute(
                SimpleNamespace(command="rotate", env="test"),
                correlation_id="rotation-concurrent-one",
            ),
            module.execute(
                SimpleNamespace(command="rotate", env="test"),
                correlation_id="rotation-concurrent-two",
            ),
        )

    asyncio.run(rotate_twice())

    audits = asyncio.run(_read_rotation_audits(totp_aead_database_url))
    assert sorted(row["metadata_json"]["rotated"] for row in audits) == [0, 4]
    active = SecretProtector(_rotation_settings(totp_aead_database_url))
    rows = asyncio.run(_read_secret_rows(totp_aead_database_url))
    assert all(not active.needs_rotation(row["protected_secret"]) for row in rows)


def test_removed_key_failure_leaves_rows_and_audit_unchanged(
    totp_aead_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    command.upgrade(Config(str(PROJECT_ROOT / "alembic.ini")), "head")
    old_envelope = _protected_with_old_key(totp_aead_database_url)
    asyncio.run(_seed_four_equal_envelopes(totp_aead_database_url, old_envelope))
    _configure_rotation(monkeypatch, totp_aead_database_url, include_previous=False)
    module = _load_rotation_script()

    with pytest.raises(SecretProtectionError, match="key is unavailable"):
        asyncio.run(
            module.execute(
                SimpleNamespace(command="rotate", env="test"),
                correlation_id="rotation-removed-key",
            )
        )

    rows = asyncio.run(_read_secret_rows(totp_aead_database_url))
    assert {row["protected_secret"] for row in rows} == {old_envelope}
    assert asyncio.run(_read_rotation_audits(totp_aead_database_url)) == []


async def _create_database(maintenance_url: URL, database_name: str) -> None:
    assert database_name.startswith("otc_totp_aead_")
    engine = create_async_engine(maintenance_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            connection = await connection.execution_options(
                isolation_level="AUTOCOMMIT"
            )
            await connection.execute(text(f'CREATE DATABASE "{database_name}"'))
    finally:
        await engine.dispose()


async def _drop_database(maintenance_url: URL, database_name: str) -> None:
    assert database_name.startswith("otc_totp_aead_")
    engine = create_async_engine(maintenance_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            connection = await connection.execution_options(
                isolation_level="AUTOCOMMIT"
            )
            await connection.execute(
                text(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = :name AND pid <> pg_backend_pid()"
                ),
                {"name": database_name},
            )
            await connection.execute(text(f'DROP DATABASE "{database_name}"'))
    finally:
        await engine.dispose()


async def _install_migration_pause_trigger(database_url: str) -> None:
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "CREATE FUNCTION test_pause_totp_migration() RETURNS trigger "
                    "LANGUAGE plpgsql AS $$ BEGIN PERFORM pg_sleep(1.5); "
                    "RETURN NEW; END $$"
                )
            )
            await connection.execute(
                text(
                    "CREATE TRIGGER test_pause_totp_migration_trigger "
                    "BEFORE UPDATE OF totp_secret ON admin_users FOR EACH ROW "
                    "WHEN (OLD.totp_secret IS DISTINCT FROM NEW.totp_secret) "
                    "EXECUTE FUNCTION test_pause_totp_migration()"
                )
            )
    finally:
        await engine.dispose()


async def _preexisting_legacy_writer(
    database_url: str,
    *,
    admin_id: UUID,
    ready: threading.Event,
    release: threading.Event,
) -> None:
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            try:
                await connection.execute(
                    text(
                        "INSERT INTO admin_users "
                        "(id, email, email_normalized, role, status, totp_secret, "
                        "totp_enabled) VALUES (:id, :email, :email, "
                        "'platform_admin', 'active', :secret, true)"
                    ),
                    {
                        "id": admin_id,
                        "email": f"writer-{admin_id}@example.test",
                        "secret": "PREMIGRATIONSECRET",
                    },
                )
                ready.set()
                if not release.wait(timeout=10):
                    raise RuntimeError("Pre-migration writer release timed out.")
                await transaction.commit()
            finally:
                if transaction.is_active:
                    await transaction.rollback()
    finally:
        await engine.dispose()


async def _blocked_legacy_writer(database_url: str, *, admin_id: UUID) -> None:
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "UPDATE admin_users SET totp_secret='tp1:blocked-writer' "
                    "WHERE id=:id"
                ),
                {"id": admin_id},
            )
    finally:
        await engine.dispose()


async def _wait_for_admin_table_lock(
    database_url: str,
    *,
    granted: bool,
) -> None:
    engine = create_async_engine(database_url, poolclass=NullPool)
    deadline = time.monotonic() + 8
    try:
        while time.monotonic() < deadline:
            async with engine.connect() as connection:
                found = await connection.scalar(
                    text(
                        "SELECT EXISTS (SELECT 1 FROM pg_locks "
                        "WHERE relation='admin_users'::regclass "
                        "AND mode='AccessExclusiveLock' AND granted=:granted)"
                    ),
                    {"granted": granted},
                )
            if found:
                return
            await asyncio.sleep(0.05)
    finally:
        await engine.dispose()
    raise AssertionError(
        f"Timed out waiting for Admin table AccessExclusiveLock granted={granted}."
    )


def _run_async_capture(coroutine, errors: list[Exception]) -> None:
    try:
        asyncio.run(coroutine)
    except Exception as exc:  # test thread must return the exact failure
        errors.append(exc)


def _upgrade_head_capture(errors: list[Exception]) -> None:
    try:
        command.upgrade(Config(str(PROJECT_ROOT / "alembic.ini")), "head")
    except Exception as exc:  # test thread must return the exact failure
        errors.append(exc)


async def _seed_all_secret_locations(
    database_url: str,
    *,
    admin_user_secret: str,
    admin_enrollment_secret: str,
    client_user_secret: str,
    client_enrollment_secret: str,
) -> None:
    now = datetime.now(UTC)
    admin_id = uuid4()
    client_user_id = uuid4()
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO admin_users "
                    "(id, email, email_normalized, role, status, totp_secret, "
                    "totp_enabled) VALUES (:id, :email, :email, "
                    "'platform_admin', 'active', :secret, true)"
                ),
                {
                    "id": admin_id,
                    "email": f"admin-{admin_id}@example.test",
                    "secret": admin_user_secret,
                },
            )
            await connection.execute(
                text(
                    "INSERT INTO admin_totp_enrollments "
                    "(id, admin_id, secret, expires_at) "
                    "VALUES (:id, :admin_id, :secret, :expires_at)"
                ),
                {
                    "id": uuid4(),
                    "admin_id": admin_id,
                    "secret": admin_enrollment_secret,
                    "expires_at": now + timedelta(minutes=10),
                },
            )
            account_id = await connection.scalar(text("SELECT id FROM client_accounts"))
            if account_id is None:
                account_id = (
                    await connection.execute(
                        text("INSERT INTO client_accounts DEFAULT VALUES RETURNING id")
                    )
                ).scalar_one()
            await connection.execute(
                text(
                    "INSERT INTO client_users "
                    "(id, client_account_id, email, email_normalized, role_code, "
                    "status, totp_secret, totp_enabled) VALUES "
                    "(:id, :account_id, :email, :email, 'client_admin', 'active', "
                    ":secret, true)"
                ),
                {
                    "id": client_user_id,
                    "account_id": account_id,
                    "email": f"client-{client_user_id}@example.test",
                    "secret": client_user_secret,
                },
            )
            await connection.execute(
                text(
                    "INSERT INTO client_totp_enrollments "
                    "(id, client_user_id, secret, expires_at) "
                    "VALUES (:id, :client_user_id, :secret, :expires_at)"
                ),
                {
                    "id": uuid4(),
                    "client_user_id": client_user_id,
                    "secret": client_enrollment_secret,
                    "expires_at": now + timedelta(minutes=10),
                },
            )
    finally:
        await engine.dispose()


async def _read_secret_rows(database_url: str) -> list[dict[str, str]]:
    engine = create_async_engine(database_url, poolclass=NullPool)
    statements = (
        "SELECT totp_secret AS protected_secret FROM admin_users",
        "SELECT secret AS protected_secret FROM admin_totp_enrollments",
        "SELECT totp_secret AS protected_secret FROM client_users",
        "SELECT secret AS protected_secret FROM client_totp_enrollments",
    )
    rows: list[dict[str, str]] = []
    try:
        async with engine.connect() as connection:
            for statement in statements:
                rows.extend(
                    dict(row)
                    for row in (await connection.execute(text(statement))).mappings()
                )
        return rows
    finally:
        await engine.dispose()


async def _reject_non_aead_updates(database_url: str) -> int:
    engine = create_async_engine(database_url, poolclass=NullPool)
    statements = (
        "UPDATE admin_users SET totp_secret='PLAINTEXT'",
        "UPDATE admin_totp_enrollments SET secret='tp1:legacy'",
        "UPDATE client_users SET totp_secret='PLAINTEXT'",
        "UPDATE client_totp_enrollments SET secret='tp1:legacy'",
    )
    rejected = 0
    try:
        for statement in statements:
            try:
                async with engine.begin() as connection:
                    await connection.execute(text(statement))
            except IntegrityError:
                rejected += 1
        return rejected
    finally:
        await engine.dispose()


async def _totp_aead_constraint_count(database_url: str) -> int:
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return int(
                await connection.scalar(
                    text(
                        "SELECT count(*) FROM pg_constraint "
                        "WHERE conname IN ("
                        "'ck_admin_users_admin_users_totp_secret_aead',"
                        "'ck_admin_totp_enrollments_admin_totp_enrollments_secret_aead',"
                        "'ck_client_users_client_users_totp_secret_aead',"
                        "'ck_client_totp_enrollments_client_totp_enrollments_secret_aead'"
                        ")"
                    )
                )
                or 0
            )
    finally:
        await engine.dispose()


async def _read_rotation_audits(database_url: str) -> list[dict]:
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            rows = (
                await connection.execute(
                    text(
                        "SELECT event_type, metadata_json FROM security_audit_events "
                        "WHERE event_type='operator.totp_secrets.rotated' "
                        "ORDER BY created_at, id"
                    )
                )
            ).mappings()
            return [dict(row) for row in rows]
    finally:
        await engine.dispose()


def _protected_with_old_key(database_url: str) -> str:
    protected = SecretProtector(
        Settings(database_url=database_url, totp_secret_wrap_key=WRAP_KEY)
    ).protect(SECRET)
    assert protected is not None
    return protected


async def _seed_four_equal_envelopes(database_url: str, envelope: str) -> None:
    await _seed_all_secret_locations(
        database_url,
        admin_user_secret=envelope,
        admin_enrollment_secret=envelope,
        client_user_secret=envelope,
        client_enrollment_secret=envelope,
    )


def _configure_rotation(
    monkeypatch: pytest.MonkeyPatch,
    database_url: str,
    *,
    include_previous: bool,
) -> None:
    monkeypatch.setenv("OTC_DATABASE_URL", database_url)
    monkeypatch.setenv("OTC_TOTP_SECRET_WRAP_KEY", NEW_WRAP_KEY)
    monkeypatch.setenv(
        "OTC_OPERATOR_ACTOR_REF",
        "operator:totp-suite",
    )
    if include_previous:
        monkeypatch.setenv("OTC_TOTP_SECRET_PREVIOUS_WRAP_KEYS", WRAP_KEY)
    else:
        monkeypatch.delenv("OTC_TOTP_SECRET_PREVIOUS_WRAP_KEYS", raising=False)


def _rotation_settings(database_url: str) -> Settings:
    return Settings(
        database_url=database_url,
        totp_secret_wrap_key=NEW_WRAP_KEY,
        totp_secret_previous_wrap_keys=(WRAP_KEY,),
    )


async def _revision(database_url: str) -> str:
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return (
                await connection.execute(text("SELECT version_num FROM alembic_version"))
            ).scalar_one()
    finally:
        await engine.dispose()


async def _rotate_twice(database_url: str, settings: Settings):
    engine = create_async_engine(database_url, poolclass=NullPool)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with session_factory() as session:
            async with session.begin():
                first = await TOTPSecretKeyRotationService(
                    session,
                    SecretProtector(settings),
                ).rotate()
            async with session.begin():
                second = await TOTPSecretKeyRotationService(
                    session,
                    SecretProtector(settings),
                ).rotate()
        return first, second
    finally:
        await engine.dispose()


def _legacy_protect(value: str, wrap_key: str) -> str:
    key = hashlib.sha256(wrap_key.encode("utf-8")).digest()
    nonce = secrets.token_bytes(16)
    ciphertext = _legacy_xor(value.encode("utf-8"), nonce=nonce, key=key)
    mac = hmac.new(key, b"totp-v1" + nonce + ciphertext, hashlib.sha256).digest()
    encoded = base64.urlsafe_b64encode(nonce + mac + ciphertext).decode("ascii").rstrip("=")
    return f"tp1:{encoded}"


def _legacy_xor(value: bytes, *, nonce: bytes, key: bytes) -> bytes:
    output = bytearray()
    counter = 0
    while len(output) < len(value):
        output.extend(
            hmac.new(
                key,
                b"totp-stream" + nonce + counter.to_bytes(4, "big"),
                hashlib.sha256,
            ).digest()
        )
        counter += 1
    return bytes(source ^ mask for source, mask in zip(value, output, strict=False))
