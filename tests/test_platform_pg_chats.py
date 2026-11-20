"""Disposable PostgreSQL slice parity and transaction tests.

Opt in explicitly with PG_SLICE_TEST_URL pointing at a disposable test DB.
Each test owns and drops a random schema; never use a production database.
"""
import asyncio
import os
import sqlite3
import unittest
from uuid import uuid4
from unittest.mock import patch

import agent_api
import trading
import web_core

try:
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
    from sqlalchemy.engine import make_url
    import platform_pg_agent_operations as operations
    import platform_pg_chats as pg
    import platform_pg_migrate
except ModuleNotFoundError:
    pg = None


@unittest.skipUnless(pg is not None and bool(os.getenv('PG_SLICE_TEST_URL')), 'requires explicit isolated PostgreSQL test database')
class PostgreSQLChatTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.schema = 'test_chat_' + uuid4().hex
        url = make_url(os.environ['PG_SLICE_TEST_URL'])
        if url.drivername != 'postgresql+asyncpg' or not url.database:
            raise ValueError('PG_SLICE_TEST_URL must identify an async PostgreSQL test database')
        self.admin = create_async_engine(url, hide_parameters=True)
        async with self.admin.begin() as conn:
            await conn.execute(text(f'CREATE SCHEMA {self.schema}'))
        self.engine = create_async_engine(url, hide_parameters=True, connect_args={'server_settings': {'search_path': self.schema}})
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        await platform_pg_migrate.migrate(self.engine)
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.db.executescript(trading.SCHEMA)
        self.db.executescript(web_core.V2)

    async def asyncTearDown(self):
        self.db.close()
        await self.engine.dispose()
        async with self.admin.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA {self.schema} CASCADE'))
        await self.admin.dispose()

    async def version(self, chat_id):
        async with self.sessions() as session:
            return await pg.entity_version(session, chat_id)

    async def count(self, table):
        async with self.engine.connect() as conn:
            return (await conn.execute(text(f'SELECT count(*) FROM {table}'))).scalar_one()

    async def test_sqlite_parity(self):
        async def compare(command, payload, key):
            expected = agent_api.dispatch(self.db, None, command, payload, [])
            actual = await operations.execute(self.sessions, command, payload, key)
            self.assertEqual(actual, expected)
            return actual
        created = await compare('chat', {'name': ' Тест ', 'platform': 'telegram'}, 'create00000000001')
        chat_id = created['chat_id']
        self.assertEqual(await self.version(chat_id), agent_api.entity_version(self.db, 'chat', chat_id))
        await compare('chat', {'name': 'Тест', 'platform': 'telegram'}, 'create00000000002')
        version = await self.version(chat_id)
        await compare('recipient', {'chat_id': chat_id, 'enabled': True, 'expected_version': version}, 'recipient00000001')
        version = await self.version(chat_id)
        await compare('chat-platform', {'chat_id': chat_id, 'platform': 'whatsapp', 'expected_version': version}, 'platform000000001')
        self.assertEqual(await self.version(chat_id), agent_api.entity_version(self.db, 'chat', chat_id))
        with self.assertRaises(ValueError):
            await operations.execute(self.sessions, 'chat', {'name': 'Тест', 'platform': 'telegram'}, 'badplatform000001')
        with self.assertRaises(ValueError):
            agent_api.dispatch(self.db, None, 'chat', {'name': 'Тест', 'platform': 'telegram'}, [])

    async def test_concurrent_version_conflict_and_rollback(self):
        chat_id = (await operations.execute(self.sessions, 'chat', {'name': 'A'}, 'create00000000003'))['chat_id']
        version = await self.version(chat_id)
        payload = {'chat_id': chat_id, 'enabled': True, 'expected_version': version}
        results = await asyncio.gather(operations.execute(self.sessions, 'recipient', payload, 'recipient00000002'), operations.execute(self.sessions, 'recipient', payload, 'recipient00000003'), return_exceptions=True)
        self.assertEqual(sum(isinstance(r, agent_api.Conflict) for r in results), 1)
        self.assertEqual(sum(isinstance(r, dict) for r in results), 1)
        self.assertEqual(await self.count('operations'), 2)
        self.assertEqual(await self.count('history'), 2)
        with self.assertRaises(ValueError):
            await operations.execute(self.sessions, 'recipient', {'chat_id': chat_id, 'enabled': 'yes', 'expected_version': await self.version(chat_id)}, 'invalid0000000001')
        self.assertEqual(await self.count('operations'), 2)
        self.assertEqual(await self.count('history'), 2)

    async def test_concurrent_idempotency_and_key_conflict(self):
        payload = {'name': 'B', 'platform': 'whatsapp'}
        results = await asyncio.gather(*(operations.execute(self.sessions, 'chat', payload, 'samekey0000000001') for _ in range(5)))
        self.assertTrue(all(r == results[0] for r in results))
        self.assertEqual(await self.count('chats'), 1)
        self.assertEqual(await self.count('operations'), 1)
        self.assertEqual(await self.count('history'), 2)
        with self.assertRaises(agent_api.Conflict):
            await operations.execute(self.sessions, 'chat', {'name': 'C'}, 'samekey0000000001')
        self.assertEqual(await self.count('chats'), 1)

    async def test_partial_write_rolls_back_and_retry_succeeds(self):
        original_history = pg._history
        async def fail_after_insert(*args, **kwargs):
            await original_history(*args, **kwargs)
            raise RuntimeError('simulated failure after chat and history inserts')
        payload = {'name': 'Rollback'}
        with patch.object(pg, '_history', fail_after_insert):
            with self.assertRaises(RuntimeError):
                await operations.execute(self.sessions, 'chat', payload, 'rollback000000001')
        self.assertEqual(await self.count('chats'), 0)
        self.assertEqual(await self.count('history'), 0)
        self.assertEqual(await self.count('operations'), 0)
        result = await operations.execute(self.sessions, 'chat', payload, 'rollback000000001')
        self.assertTrue(result['created'])
        self.assertEqual(await self.count('operations'), 1)

    async def test_concurrent_same_name_different_platform(self):
        results = await asyncio.gather(
            operations.execute(self.sessions, 'chat', {'name': 'Same', 'platform': 'telegram'}, 'same_name_key_001'),
            operations.execute(self.sessions, 'chat', {'name': 'Same', 'platform': 'whatsapp'}, 'same_name_key_002'),
            return_exceptions=True,
        )
        self.assertEqual(sum(isinstance(r, dict) for r in results), 1)
        self.assertEqual(sum(isinstance(r, ValueError) for r in results), 1)
        self.assertEqual(await self.count('chats'), 1)
        self.assertEqual(await self.count('operations'), 1)
        self.assertEqual(await self.count('history'), 2)
