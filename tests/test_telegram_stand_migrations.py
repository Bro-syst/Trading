"""Integration of S1 v19 with Telegram on disposable PostgreSQL schemas."""
import os
import unittest
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

import platform_pg_migrate as migrate


URL = os.environ.get('TELEGRAM_STAGE1_TEST_DATABASE_URL', '')


@unittest.skipUnless(URL, 'set TELEGRAM_STAGE1_TEST_DATABASE_URL to isolated synthetic PostgreSQL')
class StandMigration(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        url = make_url(URL)
        if (url.drivername != 'postgresql+asyncpg' or url.host not in ('127.0.0.1', 'localhost', '::1')
                or not url.database or 'synthetic' not in url.database.lower()):
            raise RuntimeError('migration tests require a local synthetic PostgreSQL database')
        self.schema = 'test_stand_' + uuid4().hex
        self.admin = create_async_engine(url, hide_parameters=True)
        async with self.admin.begin() as db:
            await db.execute(text(f'CREATE SCHEMA {self.schema}'))
        self.engine = create_async_engine(url, hide_parameters=True,
                                          connect_args={'server_settings': {'search_path': self.schema}})
        self.addAsyncCleanup(self.cleanup_schema)

    async def cleanup_schema(self):
        await self.engine.dispose()
        async with self.admin.begin() as db:
            await db.execute(text(f'DROP SCHEMA {self.schema} CASCADE'))
        await self.admin.dispose()

    async def test_v19_upgrade_preserves_positions_and_protection(self):
        with patch.object(migrate, 'VERSION', 19), patch.object(migrate, 'MIGRATIONS', migrate.MIGRATIONS[:19]):
            await migrate.migrate(self.engine)
        namespace, position = uuid4(), uuid4()
        observation, event, version, attachment, attachment_version, link = (uuid4() for _ in range(6))
        async with self.engine.begin() as db:
            await db.execute(text("INSERT INTO chats(id,name,recipient) VALUES (1,'Synthetic source',1)"))
            await db.execute(text("INSERT INTO companies(id,name,inn_status) VALUES (1,'Synthetic company','missing')"))
            await db.execute(text("""INSERT INTO messages(id,chat_id,date,version,text,path,sha256,registered_at)
                VALUES (1,1,'2020-01-01',1,'fake','fake.txt','fake-hash','2020-01-01')"""))
            await db.execute(text('INSERT INTO offers(id,company_id,message_id) VALUES (1,1,1)'))
            await db.execute(text("INSERT INTO terms(id,offer_id,data,active) VALUES (1,1,'{}',1)"))
            await db.execute(text('''INSERT INTO s1_position(installation_namespace,position_id,creation_fingerprint,snapshot,
                creation_result,confirmation_request,offer_id,term_id,company_id,company_revision)
                VALUES (:ns,:position,'fake-fingerprint','{}','{}','{}',1,1,1,1)'''), {'ns': namespace, 'position': position})
            await db.execute(text('''INSERT INTO s1_source_mapping(archive_namespace,telegram_chat_id,chat_id,revision)
                VALUES (:ns,'-55',1,7)'''), {'ns': namespace})
            await db.execute(text('''INSERT INTO s1_source_observation(id,archive_namespace,telegram_chat_id,telegram_message_id)
                VALUES (:id,:ns,'-55','123')'''), {'id': observation, 'ns': namespace})
            await db.execute(text('''INSERT INTO s1_source_event(event_id,source_version_id,observation_id,message_id,
                archive_namespace,update_id,revision,current_state,original_request,original_result,registration_fingerprint)
                VALUES (:event,:version,:observation,1,:ns,'1001',1,'yes','{}','{}','fake')'''),
                {'event': event, 'version': version, 'observation': observation, 'ns': namespace})
            await db.execute(text('''INSERT INTO s1_source_attachment(attachment_version_id,attachment_id,source_version_id,name,state)
                VALUES (:version,:attachment,:source,'fake.txt','verified')'''),
                {'version': attachment_version, 'attachment': attachment, 'source': version})
            await db.execute(text("""INSERT INTO documents(id,message_id,company_id,name,path,sha256,status)
                VALUES (1,1,1,'fake.txt','fake.txt','fake-hash','unverified')"""))
            await db.execute(text('''INSERT INTO s1_position_document(installation_namespace,position_id,link_id,document_id,attachment_version_id)
                VALUES (:ns,:position,:link,1,:attachment)'''),
                {'ns': namespace, 'position': position, 'link': link, 'attachment': attachment_version})
            instance = await db.scalar(text('SELECT instance_ref FROM platform_instance'))
            original = (await db.execute(text('SELECT snapshot,revision,contract_version FROM s1_position'))).one()
            self.assertEqual(await db.scalar(text('SELECT version FROM platform_schema_version')), 19)
        async def fail_after_file_tables(connection):
            await migrate._migrate_v23(connection)
            raise RuntimeError('synthetic migration failure')
        broken = (*migrate.MIGRATIONS[:22], fail_after_file_tables, *migrate.MIGRATIONS[23:])
        with patch.object(migrate, 'MIGRATIONS', broken), self.assertRaisesRegex(RuntimeError, 'synthetic migration failure'):
            await migrate.migrate(self.engine)
        async with self.engine.connect() as db:
            self.assertEqual(await db.scalar(text('SELECT version FROM platform_schema_version')), 19)
            self.assertIsNone(await db.scalar(text("SELECT to_regclass('telegram_bot_settings')")))
            self.assertEqual((await db.execute(text('SELECT snapshot,revision,contract_version FROM s1_position'))).one(), original)
        await migrate.migrate(self.engine)
        await migrate.migrate(self.engine)
        async with self.engine.connect() as db:
            await migrate.check_schema(db)
            self.assertEqual(await db.scalar(text('SELECT version FROM platform_schema_version')), 26)
            self.assertEqual(await db.scalar(text('SELECT instance_ref FROM platform_instance')), instance)
            self.assertEqual((await db.execute(text('SELECT snapshot,revision,contract_version FROM s1_position'))).one(), original)
            self.assertEqual(await db.scalar(text('SELECT revision FROM s1_source_mapping')), 7)
            self.assertEqual((await db.execute(text('SELECT document_id,active,revision FROM s1_position_document'))).one(), (1, True, 1))
            self.assertEqual(await db.scalar(text('SELECT source_version_id FROM s1_source_event')), version)
            self.assertEqual((await db.execute(text('SELECT source,source_basis FROM chats WHERE id=1'))).one(), (True, 'migration_from_offer'))
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM telegram_bot_settings')), 1)
            self.assertEqual(await db.scalar(text('SELECT state FROM telegram_delivery_control')), 'ready')
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM telegram_delivery_queue')), 0)
        with self.assertRaises(DBAPIError):
            async with self.engine.begin() as db:
                await db.execute(text("UPDATE terms SET data='{}' WHERE id=1"))

    async def test_fresh_schema_contains_both_contours_and_ordered_versions(self):
        self.assertEqual(migrate.VERSION, 26)
        self.assertEqual(len(migrate.MIGRATIONS), 26)
        await migrate.migrate(self.engine)
        async with self.engine.connect() as db:
            await migrate.check_schema(db)
            for relation in ('s1_position', 's1_position_document', 's1_source_order_history',
                             'telegram_bot_settings', 'telegram_bindings', 'telegram_previews',
                             'telegram_delivery_queue', 'telegram_delivery_migration_reviews'):
                with self.subTest(relation=relation):
                    self.assertIsNotNone(await db.scalar(text('SELECT to_regclass(:name)'), {'name': relation}))
            self.assertEqual(await db.scalar(text('SELECT version FROM platform_schema_version')), 26)
