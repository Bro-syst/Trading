"""Synthetic load probe: a 20 MiB file and a concurrent short write."""
import asyncio
import base64
import hashlib
import json
import os
import time
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.engine import make_url

import platform_pg_agent_operations as operations
import platform_pg_wa_events as events
import platform_pg_wa_files as files
import platform_pg_wa_migration_draft as migration
import platform_pg_wa_operations as wa_ops
import platform_pg_write_gateway as gateway
from tests.test_pg_sources_v1 import SourcePostgresTests


class WALoadProbe(SourcePostgresTests):
    async def test_twenty_mib_stage_with_concurrent_mapping(self):
        fixtures = json.loads((Path(__file__).resolve().parent.parent / 'Проект-WhatsApp-контракта' / 'fixtures.json').read_text())
        request = next(item['value'] for item in fixtures if item['valid'] and item['definition'] == 'request_wa-source-event-register-v2')
        chat = await operations.execute(self.sessions, 'chat', {'name': 'WA', 'platform': 'whatsapp'}, 'createwa00000001')
        async with self.engine.begin() as db:
            await migration.apply_draft(db, expected_database=make_url(os.environ['PG_SLICE_TEST_URL']).database, source_root=self.root)
            instance = str(await db.scalar(text('SELECT instance_ref FROM platform_instance')))
            await db.execute(text('UPDATE platform_schema_version SET version=20'))
        obs = request['payload']['observation']; obs['archive_namespace'] = str(uuid4())
        source = {k: obs[k] for k in ('platform','archive_namespace','session_id','source_chat_id')}
        key = str(uuid4())
        mapping = {'schema_version': 2, 'instance_ref': instance, 'idempotency_key': key, 'source': source,
                   'chat_id': chat['chat_id'], 'expected_revision': None, 'reason': 'synthetic'}
        await wa_ops.execute_mapping(self.sessions, json.dumps({'command': 'wa-source-mapping-set-v2','payload': mapping}).encode(), key, actor_ref='test')
        content = b'x' * (20 * 1024 * 1024)
        manifest = {'file_id': str(uuid4()), 'version_id': str(uuid4()), 'filename': 'load.pdf',
                    'mime_type': 'application/pdf', 'size': len(content), 'sha256': hashlib.sha256(content).hexdigest()}
        event = request['payload']['event']; event['attachments'] = [manifest]
        event['raw_event']['payload'].update(hasMedia=True, media={'filename':'load.pdf','mimetype':'application/pdf'})
        event_key = str(uuid4())
        request['payload'].update(instance_ref=instance, idempotency_key=event_key, mapping={'chat_id': chat['chat_id'], 'revision': '1'})
        digest = events._event_hash(json.dumps(request, ensure_ascii=False).encode()); event['event_key'] = event['raw_sha256'] = digest
        registered = await wa_ops.execute_event(self.sessions, self.root, json.dumps(request, ensure_ascii=False).encode(), event_key)
        stage_key = str(uuid4())
        stage = {'command': 'wa-source-file-stage-v2', 'payload': {'schema_version': 2, 'instance_ref': instance,
            'idempotency_key': stage_key, 'event_id': registered['payload']['result']['event_id'], 'attachment': manifest,
            'data_base64': base64.b64encode(content).decode(), 'expected_observation_state_revision': '1', 'expected_attachment_revision': '1'}}
        raw = json.dumps(stage, separators=(',', ':')).encode()
        next_key = str(uuid4())
        next_map = {**mapping, 'idempotency_key': next_key, 'source': {**source, 'source_chat_id': 'second-synthetic'}}
        mapping_raw = json.dumps({'command':'wa-source-mapping-set-v2','payload':next_map}).encode()
        entered = asyncio.Event(); measurements = {}; original = files.stage
        original_acquire = gateway.acquire
        async def acquire_probe(session):
            name = asyncio.current_task().get_name()
            measurements[name + '_wait_start'] = time.monotonic()
            await original_acquire(session)
            measurements[name + '_acquired'] = time.monotonic()
        async def stage_probe(*args, **kwargs):
            measurements['start'] = time.monotonic(); entered.set()
            result = await original(*args, **kwargs)
            measurements['end'] = time.monotonic()
            return result
        with patch.object(files, 'stage', side_effect=stage_probe), patch.object(gateway, 'acquire', side_effect=acquire_probe):
            long = asyncio.create_task(wa_ops.execute_file(self.sessions, self.root, raw, stage_key), name='stage')
            long.add_done_callback(lambda _: measurements.update(stage_done=time.monotonic()))
            await asyncio.wait_for(entered.wait(), 30)
            start_wait = time.monotonic()
            short = asyncio.create_task(wa_ops.execute_mapping(self.sessions, mapping_raw, next_key, actor_ref='test'), name='short')
            staged, mapped = await asyncio.wait_for(asyncio.gather(long, short), 45)
            waited = time.monotonic() - start_wait
        self.assertEqual(staged['payload']['result']['size'], len(content))
        self.assertEqual(mapped['payload']['result']['mapping']['revision'], '1')
        print('synthetic 20MiB stage body_seconds=%.3f gateway_hold_seconds=%.3f short_gateway_wait_seconds=%.3f short_completion_seconds=%.3f' %
              (measurements['end'] - measurements['start'], measurements['stage_done'] - measurements['stage_acquired'],
               measurements['short_acquired'] - measurements['short_wait_start'], waited))
