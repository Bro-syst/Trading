from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.config import Config
from sqlalchemy import func, select, text, update
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from alembic import command
from app.infrastructure.audit.security_events import SecurityAuditEventWriter
from app.infrastructure.config.settings import Settings, get_settings
from app.infrastructure.db.models.auth_session import AuthSessionModel
from app.infrastructure.db.models.security_audit_event import SecurityAuditEventModel
from app.infrastructure.db.uow import SQLAlchemyUnitOfWork
from app.infrastructure.security.opaque_tokens import OpaqueTokenService
from app.infrastructure.security.secret_protector import SecretProtector
from app.infrastructure.security.totp import StandardTOTPService
from app.modules.client_iam.application.auth_dto import (
    ClientAuthSession,
    ClientPrincipal,
    ClientTOTPRequired,
)
from app.modules.client_iam.application.auth_service import ClientAuthService
from app.modules.client_iam.application.dto import (
    CreateClientAccountCommand,
    OperatorContext,
)
from app.modules.client_iam.application.errors import ClientAuthError
from app.modules.client_iam.application.service import ClientIAMService
from app.modules.client_iam.application.totp_service import ClientTOTPService
from app.modules.client_iam.infrastructure.db.auth_repository import (
    SQLAlchemyClientAuthRepository,
)
from app.modules.client_iam.infrastructure.db.models import (
    ClientTOTPEnrollmentModel,
    ClientTOTPLoginChallengeModel,
    ClientUserModel,
)
from app.modules.client_iam.infrastructure.db.repository import (
    SQLAlchemyClientIAMRepository,
)
from app.modules.client_iam.infrastructure.db.totp_repository import (
    SQLAlchemyClientTOTPRepository,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ORIGIN = "http://localhost:5174"
CONTEXT = OperatorContext(env="test", correlation_id="s5-postgres")
SECRET = "JBSWY3DPEHPK3PXP"


@pytest.fixture
def client_totp_database_url(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    source_url = make_url(Settings().database_url)
    database_name = f"otc_cpf_s5_{uuid4().hex}"
    maintenance_url = source_url.set(database="postgres")
    asyncio.run(_create_database(maintenance_url, database_name))
    database_url = source_url.set(database=database_name).render_as_string(
        hide_password=False
    )
    monkeypatch.setenv("OTC_DATABASE_URL", database_url)
    get_settings.cache_clear()
    command.upgrade(Config(str(PROJECT_ROOT / "alembic.ini")), "0015_session_lifecycle")
    try:
        yield database_url
    finally:
        get_settings.cache_clear()
        asyncio.run(_drop_database(maintenance_url, database_name))


async def _create_database(maintenance_url: URL, database_name: str) -> None:
    assert database_name.startswith("otc_cpf_s5_")
    engine = create_async_engine(maintenance_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            connection = await connection.execution_options(isolation_level="AUTOCOMMIT")
            await connection.execute(text(f'CREATE DATABASE "{database_name}"'))
    finally:
        await engine.dispose()


async def _drop_database(maintenance_url: URL, database_name: str) -> None:
    assert database_name.startswith("otc_cpf_s5_")
    engine = create_async_engine(maintenance_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            connection = await connection.execution_options(isolation_level="AUTOCOMMIT")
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


def _factory(database_url: str):
    engine = create_async_engine(database_url, poolclass=NullPool)
    return engine, async_sessionmaker(
        engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )


async def _bootstrap(session: AsyncSession, *, email="client@example.test"):
    service = ClientIAMService(
        repository=SQLAlchemyClientIAMRepository(session),
        unit_of_work=SQLAlchemyUnitOfWork(session),
        audit_writer=SecurityAuditEventWriter(session),
    )
    return await service.create_account(
        CreateClientAccountCommand(
            email=email,
            password="StrongPass1",
            context=CONTEXT,
        )
    )


def _principal(identity) -> ClientPrincipal:
    return ClientPrincipal(
        identity=identity,
        session=ClientAuthSession(
            id=uuid4(),
            subject_id=identity.user_id,
            refresh_token_hash="unused-refresh",
            csrf_token_hash="unused-csrf",
            token_version=1,
            created_at=datetime.now(UTC),
            expires_at=datetime.now(UTC) + timedelta(days=1),
            revoked_at=None,
        ),
    )


def _code(
    settings: Settings,
    *,
    secret: str = SECRET,
    at_time: datetime | None = None,
) -> str:
    service = StandardTOTPService(settings=settings)
    now = at_time or datetime.now(UTC)
    return service._generate_code(
        secret=secret,
        counter=int(now.timestamp()) // service.period_seconds,
    )


def test_migration_constraints_metadata_and_downgrade_preconditions(
    client_totp_database_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asyncio.run(_assert_constraints(client_totp_database_url))
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    monkeypatch.setenv("OTC_DATABASE_URL", client_totp_database_url)
    get_settings.cache_clear()

    with pytest.raises(
        RuntimeError,
        match="Cannot downgrade 0013_totp_secret_aead while TOTP secrets exist",
    ):
        command.downgrade(config, "0009_client_identity")

    asyncio.run(_replace_factor_with_challenge(client_totp_database_url))
    command.downgrade(config, "0012_admin_totp_challenge")

    with pytest.raises(
        RuntimeError,
        match="Cannot downgrade 0010_client_totp_challenge while Client TOTP data exists",
    ):
        command.downgrade(config, "0009_client_identity")
    asyncio.run(_clear_s5_rows(client_totp_database_url))
    command.downgrade(config, "0009_client_identity")
    assert asyncio.run(_revision(client_totp_database_url)) == "0009_client_identity"
    command.upgrade(config, "0015_session_lifecycle")
    assert asyncio.run(_revision(client_totp_database_url)) == "0015_session_lifecycle"


async def _assert_constraints(database_url: str) -> None:
    engine, session_factory = _factory(database_url)
    try:
        async with session_factory() as session:
            bootstrap = await _bootstrap(session)
            user_id = bootstrap.first_user.id
            now = datetime.now(UTC)
            protected = SecretProtector(Settings(database_url=database_url)).protect(SECRET)
            assert protected and protected != SECRET and protected.startswith("sp2:")

            async def rejected(statement, params):
                nested = await session.begin_nested()
                try:
                    with pytest.raises(IntegrityError):
                        await session.execute(text(statement), params)
                finally:
                    await nested.rollback()

            await rejected(
                "UPDATE client_users SET totp_enabled=true, totp_secret=NULL WHERE id=:id",
                {"id": user_id},
            )
            await rejected(
                "INSERT INTO client_totp_enrollments "
                "(client_user_id, secret, created_at, expires_at) "
                "VALUES (:id, :secret, :now, :now)",
                {"id": user_id, "secret": protected, "now": now},
            )
            await rejected(
                "INSERT INTO client_totp_login_challenges "
                "(client_user_id, token_hash, expires_at, attempt_count, max_attempts) "
                "VALUES (:id, :hash, :expires, -1, 3)",
                {
                    "id": user_id,
                    "hash": "a" * 64,
                    "expires": now + timedelta(minutes=5),
                },
            )
            enrollment = ClientTOTPEnrollmentModel(
                client_user_id=user_id,
                secret=protected,
                expires_at=now + timedelta(minutes=5),
            )
            session.add(enrollment)
            await session.commit()
            stored = await session.get(ClientTOTPEnrollmentModel, enrollment.id)
            assert stored and stored.secret != SECRET and stored.secret.startswith("sp2:")
            indexes = (
                await session.execute(
                    text(
                        "SELECT indexname, indexdef FROM pg_indexes "
                        "WHERE tablename IN "
                        "('client_totp_enrollments','client_totp_login_challenges')"
                    )
                )
            ).all()
            serialized = repr(indexes)
            assert "uq_client_totp_enrollments_pending_user" in serialized
            assert "uq_client_totp_login_challenges_current_user" in serialized
            assert "WHERE ((confirmed_at IS NULL) AND (invalidated_at IS NULL))" in serialized
    finally:
        await engine.dispose()


async def _clear_s5_rows(database_url: str) -> None:
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("DELETE FROM client_totp_login_challenges"))
            await connection.execute(text("DELETE FROM client_totp_enrollments"))
            await connection.execute(
                text("UPDATE client_users SET totp_enabled=false, totp_secret=NULL")
            )
    finally:
        await engine.dispose()


async def _replace_factor_with_challenge(database_url: str) -> None:
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            user_id = await connection.scalar(text("SELECT id FROM client_users LIMIT 1"))
            assert user_id is not None
            await connection.execute(text("DELETE FROM client_totp_enrollments"))
            await connection.execute(
                text("UPDATE client_users SET totp_enabled=false, totp_secret=NULL")
            )
            await connection.execute(
                text(
                    "INSERT INTO client_totp_login_challenges "
                    "(client_user_id, token_hash, expires_at, attempt_count, max_attempts) "
                    "VALUES (:user_id, :token_hash, :expires_at, 0, 3)"
                ),
                {
                    "user_id": user_id,
                    "token_hash": "b" * 64,
                    "expires_at": datetime.now(UTC) + timedelta(minutes=5),
                },
            )
    finally:
        await engine.dispose()


async def _revision(database_url: str) -> str:
    engine = create_async_engine(database_url, poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            return await connection.scalar(text("SELECT version_num FROM alembic_version"))
    finally:
        await engine.dispose()


def test_concurrent_enrollment_replacement_leaves_one_protected_pending_row(
    client_totp_database_url: str,
) -> None:
    asyncio.run(_assert_enrollment_race(client_totp_database_url))


async def _assert_enrollment_race(database_url: str) -> None:
    engine, session_factory = _factory(database_url)
    settings = Settings(database_url=database_url, cookie_secure=False)
    try:
        async with session_factory() as session:
            bootstrap = await _bootstrap(session)
            identity = await SQLAlchemyClientAuthRepository(
                session,
            ).get_identity_by_user_id(bootstrap.first_user.id)
            assert identity
        principal = _principal(identity)

        async def begin_once():
            async with session_factory() as session:
                return await ClientTOTPService(
                    settings=settings,
                    repository=SQLAlchemyClientTOTPRepository(session, settings=settings),
                    unit_of_work=SQLAlchemyUnitOfWork(session),
                    audit_writer=SecurityAuditEventWriter(session),
                ).begin_enrollment(principal)

        results = await asyncio.gather(begin_once(), begin_once())
        assert results[0].enrollment_id != results[1].enrollment_id
        assert all(result.manual_setup_key for result in results)
        async with session_factory() as session:
            rows = (
                await session.scalars(
                    select(ClientTOTPEnrollmentModel).where(
                        ClientTOTPEnrollmentModel.client_user_id == identity.user_id
                    )
                )
            ).all()
            assert len(rows) == 2
            assert sum(row.invalidated_at is None for row in rows) == 1
            assert all(row.secret.startswith("sp2:") for row in rows)
            raw_material = {result.manual_setup_key for result in results}
            assert all(row.secret not in raw_material for row in rows)
    finally:
        await engine.dispose()


def test_password_challenge_attempts_atomic_consume_and_session_race(
    client_totp_database_url: str,
) -> None:
    asyncio.run(_assert_challenge_flow(client_totp_database_url))


async def _assert_challenge_flow(database_url: str) -> None:
    engine, session_factory = _factory(database_url)
    settings = Settings(
        database_url=database_url,
        cookie_secure=False,
        client_totp_login_challenge_max_attempts=3,
    )
    protector = SecretProtector(settings)
    try:
        async with session_factory() as session:
            bootstrap = await _bootstrap(session)
            user = await session.get(ClientUserModel, bootstrap.first_user.id)
            assert user
            user.totp_secret = protector.protect(SECRET)
            user.totp_enabled = True
            await session.commit()

        async with session_factory() as session:
            totp_repo = SQLAlchemyClientTOTPRepository(session, settings=settings)
            result = await ClientAuthService(
                settings=settings,
                repository=SQLAlchemyClientAuthRepository(session),
                totp_repository=totp_repo,
                unit_of_work=SQLAlchemyUnitOfWork(session),
                audit_writer=SecurityAuditEventWriter(session),
            ).login(
                email=bootstrap.first_user.email,
                password="StrongPass1",
                origin=ORIGIN,
                referer=None,
                user_agent=None,
                ip_address=None,
            )
            assert isinstance(result, ClientTOTPRequired)
            raw = result.challenge_token
        async with session_factory() as session:
            challenge = await session.scalar(select(ClientTOTPLoginChallengeModel))
            assert challenge
            assert challenge.token_hash == OpaqueTokenService().hash(raw)
            assert raw not in repr(challenge)
            assert await session.scalar(select(func.count()).select_from(AuthSessionModel)) == 0

        async with session_factory() as session:
            with pytest.raises(ClientAuthError) as wrong_code:
                await ClientTOTPService(
                    settings=settings,
                    repository=SQLAlchemyClientTOTPRepository(
                        session,
                        settings=settings,
                    ),
                    unit_of_work=SQLAlchemyUnitOfWork(session),
                    audit_writer=SecurityAuditEventWriter(session),
                ).verify_login_challenge(
                    challenge_token=raw,
                    code="000000",
                    origin=ORIGIN,
                    referer=None,
                    user_agent=None,
                    ip_address=None,
                )
            assert wrong_code.value.code == "totp_code_invalid"
        async with session_factory() as session:
            challenge = await session.scalar(select(ClientTOTPLoginChallengeModel))
            assert challenge and challenge.attempt_count == 1
            failed = await session.scalar(
                select(SecurityAuditEventModel).where(
                    SecurityAuditEventModel.event_type
                    == "client.auth.totp_challenge_failed"
                )
            )
            assert failed and set(failed.metadata_json) == {
                "challenge_id",
                "failed_attempts",
                "client_account_id",
                "client_user_id",
            }

        async def verify_once():
            async with session_factory() as session:
                try:
                    return await ClientTOTPService(
                        settings=settings,
                        repository=SQLAlchemyClientTOTPRepository(
                            session,
                            settings=settings,
                        ),
                        unit_of_work=SQLAlchemyUnitOfWork(session),
                        audit_writer=SecurityAuditEventWriter(session),
                    ).verify_login_challenge(
                        challenge_token=raw,
                        code=_code(settings),
                        origin=ORIGIN,
                        referer=None,
                        user_agent=None,
                        ip_address=None,
                    )
                except ClientAuthError as exc:
                    return exc.code

        outcomes = await asyncio.gather(verify_once(), verify_once())
        assert sum(not isinstance(item, str) for item in outcomes) == 1
        assert sum(item == "client_login_challenge_consumed" for item in outcomes) == 1
        async with session_factory() as session:
            challenge = await session.scalar(select(ClientTOTPLoginChallengeModel))
            assert challenge and challenge.consumed_at
            assert await session.scalar(select(func.count()).select_from(AuthSessionModel)) == 1
            events = (
                await session.scalars(
                    select(SecurityAuditEventModel).where(
                        SecurityAuditEventModel.event_type
                        == "client.auth.totp_login_succeeded"
                    )
                )
            ).all()
            assert len(events) == 1
            assert raw not in repr(events) and SECRET not in repr(events)

        async with session_factory() as session:
            locked_result = await ClientAuthService(
                settings=settings,
                repository=SQLAlchemyClientAuthRepository(session),
                totp_repository=SQLAlchemyClientTOTPRepository(
                    session,
                    settings=settings,
                ),
                unit_of_work=SQLAlchemyUnitOfWork(session),
                audit_writer=SecurityAuditEventWriter(session),
            ).login(
                email=bootstrap.first_user.email,
                password="StrongPass1",
                origin=ORIGIN,
                referer=None,
                user_agent=None,
                ip_address=None,
            )
            assert isinstance(locked_result, ClientTOTPRequired)
            threshold_raw = locked_result.challenge_token

        threshold_codes = []
        for _ in range(3):
            async with session_factory() as session:
                with pytest.raises(ClientAuthError) as failure:
                    await ClientTOTPService(
                        settings=settings,
                        repository=SQLAlchemyClientTOTPRepository(
                            session,
                            settings=settings,
                        ),
                        unit_of_work=SQLAlchemyUnitOfWork(session),
                        audit_writer=SecurityAuditEventWriter(session),
                    ).verify_login_challenge(
                        challenge_token=threshold_raw,
                        code="000000",
                        origin=ORIGIN,
                        referer=None,
                        user_agent=None,
                        ip_address=None,
                    )
                threshold_codes.append(failure.value.code)
        assert threshold_codes == [
            "totp_code_invalid",
            "totp_code_invalid",
            "client_login_challenge_attempts_exceeded",
        ]
        async with session_factory() as session:
            threshold = await session.scalar(
                select(ClientTOTPLoginChallengeModel).where(
                    ClientTOTPLoginChallengeModel.token_hash
                    == OpaqueTokenService().hash(threshold_raw)
                )
            )
            user = await session.get(ClientUserModel, bootstrap.first_user.id)
            assert threshold and threshold.attempt_count == 3 and threshold.invalidated_at
            assert user and user.locked_until and user.failed_login_attempts == 3
    finally:
        await engine.dispose()


class FailingAuditWriter:
    async def write(self, event):
        del event
        raise RuntimeError("audit failed")


def test_operator_reset_revokes_every_client_session_and_audit_failure_rolls_back(
    client_totp_database_url: str,
) -> None:
    asyncio.run(_assert_operator_reset(client_totp_database_url))


def test_repository_live_queries_threshold_and_conditional_results(
    client_totp_database_url: str,
) -> None:
    asyncio.run(_assert_repository_paths(client_totp_database_url))


def test_confirm_enrollment_filters_terminal_state_before_secret_reveal(
    client_totp_database_url: str,
) -> None:
    asyncio.run(_assert_confirmation_reveal_boundaries(client_totp_database_url))


async def _assert_confirmation_reveal_boundaries(database_url: str) -> None:
    engine, session_factory = _factory(database_url)
    settings = Settings(database_url=database_url, cookie_secure=False)
    now = datetime.now(UTC)
    try:
        async with session_factory() as session:
            bootstrap = await _bootstrap(session)
            user_id = bootstrap.first_user.id
            protected = SecretProtector(settings).protect(SECRET)
            assert protected is not None
            created_at = now - timedelta(minutes=10)
            terminal_enrollments = {
                "expired": ClientTOTPEnrollmentModel(
                    client_user_id=user_id,
                    secret=protected,
                    created_at=created_at,
                    expires_at=now,
                ),
                "confirmed": ClientTOTPEnrollmentModel(
                    client_user_id=user_id,
                    secret=protected,
                    created_at=created_at,
                    expires_at=now + timedelta(minutes=5),
                    confirmed_at=now - timedelta(minutes=1),
                ),
                "invalidated": ClientTOTPEnrollmentModel(
                    client_user_id=user_id,
                    secret=protected,
                    created_at=created_at,
                    expires_at=now + timedelta(minutes=5),
                    invalidated_at=now - timedelta(minutes=1),
                ),
            }
            session.add_all(terminal_enrollments.values())
            await session.commit()
            terminal_ids = {
                state: enrollment.id
                for state, enrollment in terminal_enrollments.items()
            }

            identity = await SQLAlchemyClientAuthRepository(
                session
            ).get_identity_by_user_id(user_id)
            assert identity is not None
            repository = SQLAlchemyClientTOTPRepository(session, settings=settings)
            reveal_calls: list[str | None] = []
            original_reveal = repository.secret_protector.reveal

            def tracked_reveal(value):
                reveal_calls.append(value)
                return original_reveal(value)

            repository.secret_protector.reveal = tracked_reveal
            service = ClientTOTPService(
                settings=settings,
                repository=repository,
                unit_of_work=SQLAlchemyUnitOfWork(session),
                audit_writer=SecurityAuditEventWriter(session),
                clock=lambda: now,
            )
            valid_code = _code(settings, at_time=now)

            for enrollment_id in terminal_ids.values():
                with pytest.raises(ClientAuthError) as error:
                    await service.confirm_enrollment(
                        principal=_principal(identity),
                        enrollment_id=enrollment_id,
                        code=valid_code,
                    )
                assert error.value.code == "totp_enrollment_invalid"
                assert reveal_calls == []

            await session.execute(
                update(ClientTOTPEnrollmentModel)
                .where(
                    ClientTOTPEnrollmentModel.id == terminal_ids["expired"]
                )
                .values(invalidated_at=now)
            )
            await session.commit()
            live = await repository.replace_pending_totp_enrollment(
                user_id=user_id,
                secret=SECRET,
                expires_at=now + timedelta(minutes=5),
                now=now,
            )
            await session.commit()

            result = await service.confirm_enrollment(
                principal=_principal(identity),
                enrollment_id=live.id,
                code=valid_code,
            )
            assert result.status == "enabled"
            assert len(reveal_calls) == 1
    finally:
        await engine.dispose()


async def _assert_repository_paths(database_url: str) -> None:
    engine, session_factory = _factory(database_url)
    settings = Settings(database_url=database_url, cookie_secure=False)
    now = datetime.now(UTC)
    try:
        async with session_factory() as session:
            bootstrap = await _bootstrap(session)
            repository = SQLAlchemyClientTOTPRepository(session, settings=settings)
            reveal_calls: list[str | None] = []
            original_reveal = repository.secret_protector.reveal

            def tracked_reveal(value):
                reveal_calls.append(value)
                return original_reveal(value)

            repository.secret_protector.reveal = tracked_reveal
            user_id = bootstrap.first_user.id
            assert (
                await repository.get_pending_totp_enrollment_summary(user_id=user_id)
                is None
            )
            enrollment = await repository.replace_pending_totp_enrollment(
                user_id=user_id,
                secret=SECRET,
                expires_at=now + timedelta(minutes=5),
                now=now,
            )
            pending = await repository.get_pending_totp_enrollment_summary(
                user_id=user_id,
                for_update=True,
            )
            assert pending and pending.id == enrollment.id
            assert reveal_calls == []
            assert (
                await repository.get_totp_enrollment_for_update(
                    enrollment_id=uuid4(),
                    user_id=user_id,
                    now=now,
                )
                is None
            )
            selected_enrollment = await repository.get_totp_enrollment_for_update(
                enrollment_id=enrollment.id,
                user_id=user_id,
                now=now,
            )
            assert selected_enrollment and selected_enrollment.secret == SECRET
            assert len(reveal_calls) == 1
            assert await repository.enable_totp_from_enrollment(
                enrollment_id=uuid4(),
                user_id=user_id,
                secret=SECRET,
                now=now,
            ) is False
            assert await repository.enable_totp_from_enrollment(
                enrollment_id=enrollment.id,
                user_id=user_id,
                secret=SECRET,
                now=now,
            ) is True
            factor = await repository.get_totp_factor_for_update(user_id=user_id)
            assert factor and factor.secret == SECRET
            assert len(reveal_calls) == 2
            assert await repository.disable_totp(user_id=user_id, now=now) is True
            assert await repository.get_totp_factor_for_update(user_id=user_id) is None
            assert await repository.get_totp_factor_for_update(user_id=uuid4()) is None
            assert len(reveal_calls) == 3
            assert await repository.disable_totp(user_id=uuid4(), now=now) is False

            await repository.replace_totp_login_challenge(
                user_id=user_id,
                token_hash="f" * 64,
                expires_at=now + timedelta(minutes=5),
                max_attempts=3,
                now=now,
            )
            assert await repository.get_totp_login_challenge_for_update("0" * 64) is None
            selected = await repository.get_totp_login_challenge_for_update("f" * 64)
            assert selected
            assert len(reveal_calls) == 3
            challenge = selected
            assert await repository.record_totp_challenge_failure(
                challenge_id=challenge.id,
                user_id=user_id,
                expected_attempt_count=9,
                attempt_count=1,
                invalidated_at=None,
                locked_until=None,
                now=now,
            ) is False
            assert await repository.record_totp_challenge_failure(
                challenge_id=challenge.id,
                user_id=user_id,
                expected_attempt_count=0,
                attempt_count=1,
                invalidated_at=None,
                locked_until=now + timedelta(minutes=1),
                now=now,
            ) is True
            assert await repository.consume_totp_login_challenge(
                challenge_id=challenge.id,
                user_id=user_id,
                token_hash="f" * 64,
                now=now,
            ) is True
            assert await repository.consume_totp_login_challenge(
                challenge_id=challenge.id,
                user_id=user_id,
                token_hash="f" * 64,
                now=now,
            ) is False
            assert await repository.invalidate_totp_enrollments(
                user_id=user_id,
                now=now,
            ) == 0
            assert await repository.invalidate_totp_challenges(
                user_id=user_id,
                now=now,
            ) == 0
            with pytest.raises(RuntimeError, match="TOTP persistence invariant"):
                await repository.replace_pending_totp_enrollment(
                    user_id=uuid4(),
                    secret=SECRET,
                    expires_at=now + timedelta(minutes=5),
                    now=now,
                )
            await session.rollback()
    finally:
        await engine.dispose()


async def _assert_operator_reset(database_url: str) -> None:
    engine, session_factory = _factory(database_url)
    settings = Settings(database_url=database_url, cookie_secure=False)
    protector = SecretProtector(settings)
    try:
        async with session_factory() as session:
            bootstrap = await _bootstrap(session)
            user = await session.get(ClientUserModel, bootstrap.first_user.id)
            assert user
            user.totp_secret = protector.protect(SECRET)
            user.totp_enabled = True
            session.add(
                ClientTOTPEnrollmentModel(
                    client_user_id=user.id,
                    secret=protector.protect(SECRET),
                    expires_at=datetime.now(UTC) + timedelta(minutes=5),
                )
            )
            session.add(
                ClientTOTPLoginChallengeModel(
                    client_user_id=user.id,
                    token_hash="c" * 64,
                    expires_at=datetime.now(UTC) + timedelta(minutes=5),
                    max_attempts=3,
                )
            )
            session.add(
                AuthSessionModel(
                    contour="client_panel",
                    subject_id=user.id,
                    refresh_token_hash="d" * 64,
                    csrf_token_hash="e" * 64,
                    token_version=1,
                    last_seen_at=datetime.now(UTC),
                    expires_at=datetime.now(UTC) + timedelta(days=1),
                    idle_expires_at=datetime.now(UTC) + timedelta(hours=1),
                )
            )
            await session.commit()

        async with session_factory() as session:
            with pytest.raises(RuntimeError, match="audit failed"):
                await ClientTOTPService(
                    settings=settings,
                    repository=SQLAlchemyClientTOTPRepository(session, settings=settings),
                    unit_of_work=SQLAlchemyUnitOfWork(session),
                    audit_writer=FailingAuditWriter(),
                ).reset_by_operator(bootstrap.first_user.id)
        async with session_factory() as session:
            user = await session.get(ClientUserModel, bootstrap.first_user.id)
            enrollment = await session.scalar(select(ClientTOTPEnrollmentModel))
            challenge = await session.scalar(select(ClientTOTPLoginChallengeModel))
            auth_session = await session.scalar(select(AuthSessionModel))
            assert user and user.totp_enabled and user.totp_secret
            assert enrollment and enrollment.invalidated_at is None
            assert challenge and challenge.invalidated_at is None
            assert auth_session and auth_session.revoked_at is None

        async with session_factory() as session:
            result = await ClientTOTPService(
                settings=settings,
                repository=SQLAlchemyClientTOTPRepository(session, settings=settings),
                unit_of_work=SQLAlchemyUnitOfWork(session),
                audit_writer=SecurityAuditEventWriter(session),
            ).reset_by_operator(bootstrap.first_user.id)
            assert result.revoked_sessions == 1
        async with session_factory() as session:
            user = await session.get(ClientUserModel, bootstrap.first_user.id)
            enrollment = await session.scalar(select(ClientTOTPEnrollmentModel))
            challenge = await session.scalar(select(ClientTOTPLoginChallengeModel))
            auth_session = await session.scalar(select(AuthSessionModel))
            event = await session.scalar(
                select(SecurityAuditEventModel).where(
                    SecurityAuditEventModel.event_type
                    == "client.auth.totp_reset_by_operator"
                )
            )
            assert user and not user.totp_enabled and user.totp_secret is None
            assert enrollment and enrollment.invalidated_at
            assert challenge and challenge.invalidated_at
            assert auth_session and auth_session.revoked_at
            assert event and SECRET not in repr(event.metadata_json)
    finally:
        await engine.dispose()
