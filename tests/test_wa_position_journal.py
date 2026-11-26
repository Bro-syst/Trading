"""v4 byte journal tests with a synthetic handler, not a v4 business implementation."""
import asyncio
import copy
import hashlib
import json
import os
from pathlib import Path
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.engine import make_url

import agent_api
import platform_pg_wa_migration_draft as migration
import platform_pg_wa_position_journal as journal
from tests.test_pg_sources_v1 import SourcePostgresTests


class PositionJournalTests(SourcePostgresTests):
    async def test_exact_replay_lookup_and_atomic_rollback(self):
        async with self.engine.begin() as db:
            await migration.apply_draft(db, expected_database=make_url(os.environ['PG_SLICE_TEST_URL']).database, source_root=self.root)
            instance = str(await db.scalar(text('SELECT instance_ref FROM platform_instance')))
            await db.execute(text('UPDATE platform_schema_version SET version=20'))
        fixtures = json.loads((Path(__file__).resolve().parent.parent / 'Проект-WhatsApp-контракта' / 'position-v4.fixtures.json').read_text())
        request = copy.deepcopy(next(item['value'] for item in fixtures if item['name'] == 'wa_position-text-save_v3'))
        result = copy.deepcopy(next(item['value'] for item in fixtures if item['name'] == 'wa_position-text-save_response_v3'))
        request['payload']['instance_ref'] = instance
        raw, key = json.dumps(request, ensure_ascii=False).encode(), str(uuid4())
        calls = []
        async def handler(db, root, payload, saved):
            calls.append(1)
            self.assertEqual(await db.scalar(text("SELECT current_setting('trading.wa_position_write', true)")), 'on')
            await db.execute(text("INSERT INTO history(entity,entity_id,action,data,at) VALUES ('company',1,'edit','synthetic','now')"))
            return result
        first, second = await asyncio.gather(journal.execute_with_handler(self.sessions, self.root, raw, key, handler),
                                              journal.execute_with_handler(self.sessions, self.root, raw, key, handler))
        self.assertEqual(first, second); self.assertEqual(len(calls), 1)
        with self.assertRaises(agent_api.Conflict):
            await journal.execute_with_handler(self.sessions, self.root, raw+b' ', key, handler)
        with self.assertRaises(ValueError):
            await journal.execute_with_handler(self.sessions, self.root, raw, uuid4().hex, handler)
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM s1_wa_history_provenance')), 1)
            lookup = await journal.operation_get(db, {'schema_version': 4, 'instance_ref': instance, 'idempotency_key': key})
            self.assertEqual(lookup['payload']['result']['result'], result)
            self.assertEqual(lookup['payload']['result']['operation_sha256'], hashlib.sha256(raw).hexdigest())
            self.assertEqual(lookup['payload']['result']['position_identity']['position_id'], request['payload']['position_id'])
            missing = await journal.operation_get(db, {'schema_version': 4, 'instance_ref': instance, 'idempotency_key': str(uuid4())})
            self.assertEqual(missing['payload']['result'], {'status': 'unknown'})
        async def failure(db, root, payload, saved):
            await db.execute(text("INSERT INTO history(entity,entity_id,action,data,at) VALUES ('company',1,'edit','rollback','now')"))
            raise ValueError('synthetic failure')
        with self.assertRaisesRegex(ValueError, 'synthetic failure'):
            await journal.execute_with_handler(self.sessions, self.root, raw, str(uuid4()), failure)
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM s1_wa_position_operation')), 1)
            self.assertEqual(await db.scalar(text('SELECT count(*) FROM s1_wa_history_provenance')), 1)
