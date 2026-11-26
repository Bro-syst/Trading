"""Nonempty synthetic v19 migration comparison; never touches a user DB."""
import base64
import copy
import hashlib
import json
import os
from uuid import uuid4
from unittest.mock import patch

from sqlalchemy import text
from sqlalchemy.engine import make_url

import platform_pg_agent_operations as operations
import platform_pg_positions as positions
import platform_pg_sources_v1 as sources
import platform_pg_wa_migration_draft as migration
import platform_pg_migrate
import web_core
from tests.test_pg_sources_v1 import SourcePostgresTests, sample


class FullV19Migration(SourcePostgresTests):
    async def test_migrates_nonempty_legacy_position_and_preserves_replay(self):
        async def execute(command, data, key):
            return await operations.execute(self.sessions, command, data, key, source_root=self.root)
        chat = await execute('chat', {'name': 'Synthetic TG', 'platform': 'telegram'}, 'create00000000001')
        event = sample(); event['mapping']['chat_id'] = chat['chat_id']; obs = event['observation']
        bank = {'bik': '123456789', 'account': None, 'check': 'valid', 'decision': None}
        for digit in range(10):
            account = '407' + '0'*16 + str(digit)
            if web_core.bank_key_status({'bik': bank['bik'], 'account': account}) == 'valid': bank['account'] = account; break
        original = 'Пример ' + bank['bik'] + ' ' + bank['account']
        event['event']['text'] = original; event['event']['raw_event']['message']['caption'] = original
        event['event']['raw_sha256'] = hashlib.sha256(sources.canonical(event['event']['raw_event']).encode()).hexdigest()
        await execute('source-mapping-set', {'schema_version': 1, 'archive_namespace': obs['archive_namespace'],
            'telegram_chat_id': obs['telegram_chat_id'], 'chat_id': chat['chat_id'], 'expected_revision': None, 'reason': 'test'}, 'mapping000000001')
        registered = await execute('source-event-register', event, 'register00000001')
        attachment = event['event']['attachments'][0]['attachment_version_id']
        file_data = b'synthetic source document'; digest = hashlib.sha256(file_data).hexdigest()
        stage = await execute('source-file-stage', {'schema_version': 1, 'source_version_id': registered['source_version_id'],
            'attachment_version_id': attachment, 'name': 'test.pdf', 'size': len(file_data), 'sha256': digest,
            'data': base64.b64encode(file_data).decode()}, 'stage00000000001')
        published = await execute('source-file-publish', {'schema_version': 1, 'source_version_id': registered['source_version_id'],
            'attachment_version_id': attachment, 'blob_id': stage['blob_id'], 'expected_sha256': digest}, 'publish000000001')
        examples = json.loads((positions._SCHEMA_ROOT / 'серверный-api-v3.примеры.json').read_text())
        payload = copy.deepcopy(examples[0]['value']['payload'])
        payload['position_id'] = str(uuid4()); payload['target'] = {'chat_id': chat['chat_id'], 'mapping_revision': '1'}
        payload['source_links'] = [{'source_version_id': registered['source_version_id'], 'role': 'primary', 'basis': 'telegram',
                                    'decision_id': None, 'expected_revision': registered['revision']}]
        payload['card']['bank'] = bank; payload['card']['provenance'] = []; payload['decisions'] = []
        payload['client_text'] = {'text': 'Проверенный синтетический текст', 'expected_revision': None}
        payload['documents'] = [{'attachment_version_id': attachment, 'source_version_id': registered['source_version_id'],
            'attachment_revision': published['revision'], 'blob_id': stage['blob_id'], 'sha256': digest,
            'role': 'company', 'basis': 'telegram', 'decision_id': None}]
        payload['enrichment']['position_id'] = payload['position_id']
        async with self.sessions() as db:
            instance = await db.scalar(text('SELECT instance_ref FROM platform_instance'))
        payload['enrichment']['dadata_assessment'] = {'kind': 'dadata_assessment', 'assessment_id': str(uuid4()),
            'position_id': payload['position_id'], 'position_revision': payload['enrichment']['position_revision'],
            'target_instance_ref': str(instance), 'identity_snapshot': copy.deepcopy(payload['enrichment']['company']),
            'lookup_request_id': None, 'checked_at': None, 'status': 'not_checked', 'candidates': [],
            'selected_candidate_index': None, 'selection_reason': None, 'error_code': None}
        for field, value in (('company.name', 'Пример'), ('bank.bik', bank['bik']), ('bank.account', bank['account'])):
            start = original.index(value)
            payload['card']['provenance'].append({'assertion_id': str(uuid4()), 'field': field, 'value': value, 'item_id': None,
                'source': {'type': 'message', 'reference_id': registered['source_version_id'], 'quote': value, 'start': start,
                           'end': start + len(value), 'page': None, 'region': None, 'decision_id': None, 'scope': [], 'decided_at': None}})
        decision = str(uuid4()); payload['card']['terms']['conditions'] = 'Условие подтверждено'
        payload['decisions'] = [{'decision_id': decision, 'position_id': payload['position_id'], 'draft_revision': '7',
            'actor_ref': 'operator', 'decided_at': '2026-11-21T10:00:00+01:00', 'supersedes': None, 'reason': 'проверено',
            'subject': {'type': 'field', 'field': 'terms.conditions', 'item_id': None, 'outcome': 'set', 'value': 'Условие подтверждено'}}]
        payload['card']['provenance'].append({'assertion_id': str(uuid4()), 'field': 'terms.conditions', 'value': 'Условие подтверждено', 'item_id': None,
            'source': {'type': 'user', 'reference_id': decision, 'quote': None, 'start': None, 'end': None, 'page': None,
                       'region': None, 'decision_id': decision, 'scope': [payload['position_id']], 'decided_at': '2026-11-21T10:00:00+01:00'}})
        created = await execute('position-confirm', payload, 'confirm000000000')
        tables = ('messages', 'companies', 'offers', 'terms', 'documents', 'history', 'operations', 's1_position',
                  's1_position_history', 's1_position_document', 's1_source_mapping', 's1_source_mapping_history',
                  's1_source_attachment', 's1_source_blob', 's1_source_order_history')
        async def snapshot():
            async with self.sessions() as db:
                result = {table: (await db.scalars(text('SELECT to_jsonb(t)::text FROM ' + table + ' t ORDER BY to_jsonb(t)::text'))).all() for table in tables}
                result['event'] = (await db.scalars(text('''SELECT to_jsonb(t)::text FROM (SELECT event_id,source_version_id,observation_id,
                    message_id,archive_namespace,update_id,revision,current_state,sort_time,original_request,original_result,registration_fingerprint
                    FROM s1_source_event) t ORDER BY to_jsonb(t)::text'''))).all()
                result['observation'] = (await db.scalars(text('''SELECT to_jsonb(t)::text FROM (SELECT id,archive_namespace,telegram_chat_id,telegram_message_id
                    FROM s1_source_observation) t ORDER BY to_jsonb(t)::text'''))).all()
                return result
        before = await snapshot()
        files_before = {str(path.relative_to(self.root)): hashlib.sha256(path.read_bytes()).hexdigest() for path in self.root.rglob('*') if path.is_file()}
        async with self.engine.connect() as db:
            transaction = await db.begin()
            await db.execute(text("""UPDATE operations SET result=jsonb_set(result::jsonb,'{event_id}',to_jsonb(CAST(:id AS text)))::text
                WHERE key='agent:register00000001'"""), {'id': str(uuid4())})
            with self.assertRaisesRegex(ValueError, 'invalid operation evidence'):
                await migration.apply_draft(db, expected_database=make_url(os.environ['PG_SLICE_TEST_URL']).database, source_root=self.root)
            await transaction.rollback()
        async with self.engine.begin() as db:
            await migration.apply_draft(db, expected_database=make_url(os.environ['PG_SLICE_TEST_URL']).database, source_root=self.root)
        self.assertEqual(await snapshot(), before)
        self.assertEqual({str(path.relative_to(self.root)): hashlib.sha256(path.read_bytes()).hexdigest() for path in self.root.rglob('*') if path.is_file()}, files_before)
        self.assertEqual(await execute('source-event-register', event, 'register00000001'), registered)
        self.assertEqual(await execute('position-confirm', payload, 'confirm000000000'), created)
        async with self.sessions() as db:
            read = await sources.file_read(db, self.root, {'schema_version': 1, 'attachment_version_id': attachment})
            self.assertEqual(base64.b64decode(read['data']), file_data)
        # Synthetic transition only: the production migrator still does not
        # register v20, so this patch does not prove the real startup path.
        async with self.sessions.begin() as db:
            await db.execute(text('UPDATE platform_schema_version SET version=20'))
        with patch.object(platform_pg_migrate, 'VERSION', 20):
            self.assertEqual(await execute('source-event-register', event, 'register00000001'), registered)
            self.assertEqual(await execute('position-confirm', payload, 'confirm000000000'), created)
            edit = copy.deepcopy(event)
            old_message = edit['event']['raw_event']['message']
            old_message['caption'] = original + ' edit'; old_message['edit_date'] = 1795251700
            edit['event']['raw_event'] = {'update_id': 8, 'edited_message': old_message}
            edit['event'].update(update_id='8', kind='edit', text=original + ' edit',
                                 edited_at='2026-11-21T10:01:40+01:00', attachments=[])
            edit['event']['raw_sha256'] = hashlib.sha256(sources.canonical(edit['event']['raw_event']).encode()).hexdigest()
            updated = await execute('source-event-register', edit, 'register00000002')
            self.assertEqual(updated['revision'], '2')
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(text('SELECT state_revision FROM s1_source_observation')), 1)
