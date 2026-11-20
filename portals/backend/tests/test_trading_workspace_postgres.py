from __future__ import annotations

import asyncio
from collections.abc import Iterator
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from test_admin_client_management_postgres import (
    ACTOR_ID,
    _create_actor,
    _create_database,
    _drop_database,
    _factory,
    _service,
)

from alembic import command
from app.infrastructure.config.settings import Settings, get_settings
from app.infrastructure.db.engine import create_database_engine
from app.infrastructure.db.schema import EXPECTED_SCHEMA_REVISION
from app.modules.client_iam.application.errors import ClientManagementError

PREVIOUS = "0015_session_lifecycle"


@pytest.fixture
def workspace_database(monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[Config, str]]:
    source = make_url(Settings().database_url)
    database_name = f"otc_cpf_s6_{uuid4().hex}"
    maintenance = source.set(database="postgres")
    asyncio.run(_create_database(maintenance, database_name))
    try:
        url = source.set(database=database_name).render_as_string(hide_password=False)
        monkeypatch.setenv("OTC_DATABASE_URL", url)
        get_settings.cache_clear()
        config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
        command.upgrade(config, PREVIOUS)
        yield config, url
    finally:
        get_settings.cache_clear()
        asyncio.run(_drop_database(maintenance, database_name))


def test_auth_schema_can_share_database_without_adopting_public_tables(
    workspace_database: tuple[Config, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config, url = workspace_database
    # The fixture initialized the historical standalone schema in public. The
    # new auth configuration must ignore its tables and its migration history.
    monkeypatch.setenv("OTC_DATABASE_SCHEMA", "auth")
    get_settings.cache_clear()
    command.upgrade(config, "head")
    command.upgrade(config, "head")
    command.check(config)

    async def read_revisions() -> tuple[str, str, str]:
        engine = create_database_engine(Settings())
        try:
            async with engine.connect() as connection:
                schema = await connection.scalar(text("SELECT current_schema()"))
                current = await connection.scalar(text("SELECT version_num FROM alembic_version"))
                previous = await connection.scalar(
                    text("SELECT version_num FROM public.alembic_version")
                )
                return schema, current, previous
        finally:
            await engine.dispose()

    assert asyncio.run(read_revisions()) == ("auth", EXPECTED_SCHEMA_REVISION, PREVIOUS)


@pytest.mark.parametrize("existing", [(), ("active",)])
def test_seeds_or_adopts_account_and_preserves_users_on_downgrade(
    workspace_database: tuple[Config, str],
    existing: tuple[str, ...],
) -> None:
    config, url = workspace_database
    before = asyncio.run(_insert_accounts(url, existing))
    command.upgrade(config, "head")
    account_id, user_id = asyncio.run(_exercise_workspace(url))
    if before:
        assert account_id == before[0]
    command.downgrade(config, PREVIOUS)
    assert asyncio.run(_read_workspace(url)) == ([account_id], [user_id], PREVIOUS)
    assert len(asyncio.run(_insert_accounts(url, ("active",)))) == 1


@pytest.mark.parametrize("existing", [("active", "active"), ("blocked",), ("archived",)])
def test_requires_explicit_reconciliation_without_changing_legacy_data(
    workspace_database: tuple[Config, str],
    existing: tuple[str, ...],
) -> None:
    config, url = workspace_database
    before = asyncio.run(_insert_accounts(url, existing))
    with pytest.raises(RuntimeError, match="reconcile existing accounts"):
        command.upgrade(config, "head")
    assert asyncio.run(_read_workspace(url)) == (sorted(before), [], PREVIOUS)

    async def assert_unavailable() -> None:
        engine, factory = _factory(url)
        try:
            async with factory() as session:
                with pytest.raises(ClientManagementError) as failure:
                    await _service(session).list_staff(limit=10, offset=0)
                assert failure.value.code == "staff_workspace_unavailable"
        finally:
            await engine.dispose()

    asyncio.run(assert_unavailable())


async def _insert_accounts(url: str, statuses: tuple[str, ...]) -> list[UUID]:
    engine, factory = _factory(url)
    try:
        async with factory.begin() as session:
            return [
                (
                    await session.execute(
                        text("INSERT INTO client_accounts (status) VALUES (:status) RETURNING id"),
                        {"status": status},
                    )
                ).scalar_one()
                for status in statuses
            ]
    finally:
        await engine.dispose()


async def _read_workspace(url: str) -> tuple[list[UUID], list[UUID], str]:
    engine, factory = _factory(url)
    try:
        async with factory() as session:
            accounts = list(
                (await session.scalars(text("SELECT id FROM client_accounts ORDER BY id"))).all()
            )
            users = list(
                (await session.scalars(text("SELECT id FROM client_users ORDER BY id"))).all()
            )
            revision = (
                await session.execute(text("SELECT version_num FROM alembic_version"))
            ).scalar_one()
            return accounts, users, revision
    finally:
        await engine.dispose()


async def _exercise_workspace(url: str) -> tuple[UUID, UUID]:
    await _create_actor(url)
    with pytest.raises(IntegrityError):
        await _insert_accounts(url, ("active",))
    engine, factory = _factory(url)
    try:
        async with factory() as session:
            service = _service(session)
            assert (await service.list_staff(limit=10, offset=0)).total == 0
            kwargs = {
                "actor_id": ACTOR_ID,
                "email": "staff@example.test",
                "password": "Strong-local-Password1",
                "idempotency_key": "trading-staff-creation",
            }
            first = await service.add_staff(**kwargs)
            assert first.user.role_code == "client_user"
            assert (await service.add_staff(**kwargs)).user.id == first.user.id
            assert (await service.list_staff(limit=10, offset=0)).total == 1
            assert await _read_workspace(url) == (
                [first.user.client_account_id],
                [first.user.id],
                EXPECTED_SCHEMA_REVISION,
            )
            return first.user.client_account_id, first.user.id
    finally:
        await engine.dispose()
