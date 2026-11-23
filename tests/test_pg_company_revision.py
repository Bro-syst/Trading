"""Revision migration tests against an explicitly disposable PostgreSQL database."""
import os
import unittest
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

import platform_pg_migrate


@unittest.skipUnless(os.getenv('PG_SLICE_TEST_URL'), 'requires isolated PostgreSQL test database')
class CompanyRevisionMigrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_upgrade_and_legacy_updates(self):
        schema = 'test_revision_' + uuid4().hex
        url = os.environ['PG_SLICE_TEST_URL']
        admin = create_async_engine(url, hide_parameters=True)
        async with admin.begin() as connection:
            await connection.execute(text(f'CREATE SCHEMA {schema}'))
        engine = create_async_engine(url, hide_parameters=True, connect_args={'server_settings': {'search_path': schema}})
        try:
            # Build the old schema before upgrading, with a pre-existing company.
            async with engine.begin() as connection:
                for migration in platform_pg_migrate.MIGRATIONS[:15]:
                    await migration(connection)
                await connection.execute(text("INSERT INTO companies(name,inn_status) VALUES ('Synthetic', 'missing')"))
            await platform_pg_migrate.migrate(engine)
            async with engine.begin() as connection:
                self.assertEqual(await connection.scalar(text('SELECT revision FROM companies')), 1)
                await connection.execute(text("UPDATE companies SET name='Synthetic changed', revision=999"))
                self.assertEqual(await connection.scalar(text('SELECT revision FROM companies')), 2)
                await connection.execute(text('UPDATE companies SET name=name'))
                self.assertEqual(await connection.scalar(text('SELECT revision FROM companies')), 3)
                self.assertEqual(await connection.scalar(text('SELECT version FROM platform_schema_version')),
                                 len(platform_pg_migrate.MIGRATIONS))
        finally:
            await engine.dispose()
            async with admin.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA {schema} CASCADE'))
            await admin.dispose()
