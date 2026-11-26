"""Tests use an explicitly supplied disposable PostgreSQL database."""
import asyncio
import os
import unittest

from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import platform_pg_write_gateway as gateway


@unittest.skipUnless(os.getenv('PG_SLICE_TEST_URL'), 'requires disposable PostgreSQL')
class WriteGatewayTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.engine = create_async_engine(os.environ['PG_SLICE_TEST_URL'], hide_parameters=True)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)

    async def asyncTearDown(self):
        await self.engine.dispose()

    async def test_isolation_timeout_restored_and_transaction_lock_released(self):
        async with self.sessions() as first, self.sessions() as second:
            await first.execute(text("SET lock_timeout = '1234ms'"))
            await first.commit()
            await gateway.acquire(first, applies=True)
            self.assertEqual(await first.scalar(text('SHOW transaction_isolation')), 'read committed')
            self.assertEqual(await first.scalar(text('SHOW lock_timeout')), '1234ms')
            pending = asyncio.create_task(gateway.acquire(second, applies=True))
            await asyncio.sleep(0.1)
            self.assertFalse(pending.done())
            await first.rollback()
            await asyncio.wait_for(pending, 2)
            await second.rollback()

    async def test_timeout_rolls_back_before_business_effect(self):
        async with self.sessions() as first, self.sessions() as second:
            await gateway.acquire(first, applies=True)
            try:
                with self.assertRaises(gateway.WriteGatewayBusy):
                    await gateway.acquire(second, applies=True)
                await second.rollback()
                self.assertEqual(await second.scalar(text('SELECT 1')), 1)
            finally:
                await first.rollback()
                await second.rollback()

    async def test_without_wa_schema_no_lock_and_previous_isolation(self):
        # The default schema of the disposable database never has the WA draft applied.
        self.assertFalse(await gateway.applies(self.sessions))
        async with self.sessions() as first, self.sessions() as second:
            try:
                await gateway.acquire(first)
                self.assertEqual(await first.scalar(text('SHOW transaction_isolation')), 'read committed')
                self.assertTrue(await second.scalar(text('SELECT pg_try_advisory_xact_lock(1463897171, 1)')))
                await second.rollback()
                await first.rollback()
                await gateway.acquire(first, isolation='REPEATABLE READ', applies=False)
                self.assertEqual(await first.scalar(text('SHOW transaction_isolation')), 'repeatable read')
                self.assertTrue(await second.scalar(text('SELECT pg_try_advisory_xact_lock(1463897171, 1)')))
            finally:
                await first.rollback()
                await second.rollback()

    async def test_stricter_isolation_requires_applies_read_before_the_transaction(self):
        async with self.sessions() as session:
            with self.assertRaises(ValueError):
                await gateway.acquire(session, isolation='REPEATABLE READ')
            await session.rollback()
