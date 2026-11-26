"""Synthetic source and attachment CAS checks, independent of v4 mutation handlers."""
import base64
import copy
import hashlib
import json
import os
from pathlib import Path
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.engine import make_url

import agent_api
import platform_pg_agent_operations as operations
import platform_pg_wa_events as events
import platform_pg_wa_migration_draft as migration
import platform_pg_wa_operations as wa_ops
import platform_pg_wa_position_preconditions as preconditions
import platform_pg_write_gateway as gateway
from tests.test_pg_sources_v1 import SourcePostgresTests


class PositionPreconditions(SourcePostgresTests):
    async def test_exact_source_file_set_mapping_and_revisions(self):
        fixtures = json.loads((Path(__file__).resolve().parent.parent / 'Проект-WhatsApp-контракта' / 'fixtures.json').read_text())
        request = copy.deepcopy(next(item['value'] for item in fixtures if item['valid'] and item['definition'] == 'request_wa-source-event-register-v2'))
        chat = await operations.execute(self.sessions, 'chat', {'name':'WA', 'platform':'whatsapp'}, 'createwa00000001')
        async with self.engine.begin() as db:
            await migration.apply_draft(db, expected_database=make_url(os.environ['PG_SLICE_TEST_URL']).database, source_root=self.root)
            instance = str(await db.scalar(text('SELECT instance_ref FROM platform_instance')))
            await db.execute(text('UPDATE platform_schema_version SET version=20'))
        obs = request['payload']['observation']; obs['archive_namespace'] = str(uuid4())
        source = {k: obs[k] for k in ('platform','archive_namespace','session_id','source_chat_id')}
        key = str(uuid4()); mapping = {'schema_version':2,'instance_ref':instance,'idempotency_key':key,'source':source,
            'chat_id':chat['chat_id'],'expected_revision':None,'reason':'test'}
        await wa_ops.execute_mapping(self.sessions, json.dumps({'command':'wa-source-mapping-set-v2','payload':mapping}).encode(), key, actor_ref='test')
        data = b'synthetic file'; sha = hashlib.sha256(data).hexdigest()
        manifest = {'file_id':str(uuid4()),'version_id':str(uuid4()),'filename':'test.pdf','mime_type':'application/pdf','size':len(data),'sha256':sha}
        event = request['payload']['event']; event['attachments'] = [manifest]
        event['raw_event']['payload'].update(hasMedia=True,media={'filename':'test.pdf','mimetype':'application/pdf'})
        key = str(uuid4()); request['payload'].update(instance_ref=instance,idempotency_key=key,mapping={'chat_id':chat['chat_id'],'revision':'1'})
        digest = events._event_hash(json.dumps(request,ensure_ascii=False).encode());event['event_key']=event['raw_sha256']=digest
        registered = await wa_ops.execute_event(self.sessions,self.root,json.dumps(request,ensure_ascii=False).encode(),key)
        identity = registered['payload']['result']; key = str(uuid4())
        stage = {'command':'wa-source-file-stage-v2','payload':{'schema_version':2,'instance_ref':instance,'idempotency_key':key,
            'event_id':identity['event_id'],'attachment':manifest,'data_base64':base64.b64encode(data).decode(),
            'expected_observation_state_revision':'1','expected_attachment_revision':'1'}}
        staged = await wa_ops.execute_file(self.sessions,self.root,json.dumps(stage).encode(),key)
        key = str(uuid4()); publish = {'command':'wa-source-file-publish-v2','payload':{'schema_version':2,'instance_ref':instance,
            'idempotency_key':key,'event_id':identity['event_id'],'version_id':manifest['version_id'],'blob_id':staged['payload']['result']['blob_id'],
            'expected_sha256':sha,'expected_observation_state_revision':'2','expected_attachment_revision':'2'}}
        await wa_ops.execute_file(self.sessions,self.root,json.dumps(publish).encode(),key)
        link = {'source_version_id':identity['source_version_id'],'role':'primary','basis':'whatsapp','decision_id':None,'expected_revision':'1'}
        document = {'attachment_version_id':manifest['version_id'],'source_version_id':identity['source_version_id'],
            'attachment_revision':'3','blob_id':staged['payload']['result']['blob_id'],'sha256':sha,
            'role':'company','basis':'whatsapp','decision_id':None}
        condition = {'source_version_id':identity['source_version_id'],'observation_id':identity['observation_id'],
            'observation_state_revision':'3','event_revision':'1','mapping':{'key':source,'chat_id':chat['chat_id'],'revision':'1'},
            'attachments':[{'attachment_version_id':manifest['version_id'],'attachment_revision':'3','blob_id':staged['payload']['result']['blob_id'],'sha256':sha}]}
        async with self.sessions.begin() as db:
            await gateway.acquire(db)
            self.assertEqual(len(await preconditions.check_sources(db,self.root,[condition],[link],[document],chat['chat_id'])),1)
            for invalid in ({**condition,'observation_state_revision':'2'}, {**condition,'attachments':[]},
                            {**condition,'event_revision':'2'}, {**condition,'mapping':{**condition['mapping'],'revision':'2'}}):
                with self.assertRaises((ValueError,agent_api.Conflict)):
                    await preconditions.check_sources(db,self.root,[invalid],[link],[document],chat['chat_id'])
            with self.assertRaises(ValueError):
                await preconditions.check_sources(db,self.root,[condition,condition],[link],[document],chat['chat_id'])
            path = await db.scalar(text('SELECT path FROM s1_source_blob'))
            (self.root/path).write_bytes(b'corrupt')
            with self.assertRaises(agent_api.Conflict):
                await preconditions.check_sources(db,self.root,[condition],[link],[document],chat['chat_id'])
            (self.root/path).write_bytes(data)
            company = await db.scalar(text("INSERT INTO companies(name,inn_status) VALUES ('old','missing') RETURNING id"))
            source_message = await db.scalar(text("SELECT message_id FROM s1_source_event WHERE platform='whatsapp'"))
            position_ids = []
            card = {'kind': 'company', 'company': {'existing_id': company, 'name': 'old', 'inn': None, 'inn_status': 'missing'},
                    'invoice': None}
            snapshot = {'chat_id': chat['chat_id'], 'card': card, 'source_links': [{'link': link}], 'documents': [{'link': document}]}
            await db.execute(text("SELECT set_config('trading.wa_position_write','on',true)"))
            for _ in range(2):
                offer = await db.scalar(text('INSERT INTO offers(company_id,message_id) VALUES (:company,:message) RETURNING id'),
                                        {'company': company, 'message': source_message})
                term = await db.scalar(text("INSERT INTO terms(offer_id,data) VALUES (:offer,'{}') RETURNING id"), {'offer': offer})
                ns, position = uuid4(), uuid4(); position_ids.append((ns,position))
                await db.execute(text('''INSERT INTO s1_position(installation_namespace,position_id,creation_fingerprint,snapshot,creation_result,
                    confirmation_request,offer_id,term_id,company_id,company_revision,contract_version)
                    VALUES (:ns,:position,'fingerprint',:snapshot,'{}','{}',:offer,:term,:company,1,4)'''),
                    {'ns':ns,'position':position,'snapshot':json.dumps(snapshot),'offer':offer,'term':term,'company':company})
            target = (await db.execute(text('SELECT * FROM s1_position WHERE installation_namespace=:ns AND position_id=:id'),
                                       {'ns':position_ids[0][0],'id':position_ids[0][1]})).mappings().one()
            affected = {'installation_namespace':str(position_ids[1][0]),'position_id':str(position_ids[1][1]),
                        'expected_revision':'1','source_state_preconditions':[condition]}
            update = {'changes':{'company':{'name':'new'}}, 'enrichment':{'company':{'name':'new','inn':None,'kpp':None,'ogrn':None}},
                      'affected_position_preconditions':[affected]}
            await preconditions.check_affected(db,self.root,'position-update',update,target,snapshot)
            with self.assertRaises(agent_api.Conflict):
                await preconditions.check_affected(db,self.root,'position-update',{**update,'affected_position_preconditions':[]},target,snapshot)
            with self.assertRaises(agent_api.Conflict):
                await preconditions.check_affected(db,self.root,'position-update',{**update,'affected_position_preconditions':[{**affected,'expected_revision':'2'}]},target,snapshot)
            with self.assertRaises(agent_api.Conflict):
                await preconditions.check_affected(db,self.root,'position-update',{**update,'affected_position_preconditions':[affected,affected]},target,snapshot)
            invoice_fields = {'number':'old','date':None,'due_date':None,'amount':None,'currency':None,
                              'subject':None,'vat':None,'description':None}
            invoice = await db.scalar(text('INSERT INTO invoices(company_id,message_id,data,created_at) VALUES (:company,:message,:data,\'now\') RETURNING id'),
                                      {'company':company,'message':source_message,'data':json.dumps(invoice_fields)})
            await db.execute(text('UPDATE s1_position SET invoice_id=:invoice WHERE company_id=:company'),
                             {'invoice':invoice,'company':company})
            target = (await db.execute(text('SELECT * FROM s1_position WHERE installation_namespace=:ns AND position_id=:id'),
                                       {'ns':position_ids[0][0],'id':position_ids[0][1]})).mappings().one()
            invoice_snapshot = copy.deepcopy(snapshot)
            invoice_snapshot['card']['kind'] = 'invoice'
            invoice_snapshot['card']['invoice'] = {**invoice_fields,'existing_id':invoice}
            invoice_update = {'changes':{'invoice':{'number':'new'}},
                'enrichment':{'company':{'name':'old','inn':None,'kpp':None,'ogrn':None}},
                'affected_position_preconditions':[affected]}
            await preconditions.check_affected(db,self.root,'position-update',invoice_update,target,invoice_snapshot)
            with self.assertRaises(agent_api.Conflict):
                await preconditions.check_affected(db,self.root,'position-update',{**invoice_update,'affected_position_preconditions':[]},target,invoice_snapshot)
            await db.execute(text('INSERT INTO offers(company_id,message_id) VALUES (:company,:message)'), {'company':company,'message':source_message})
            with self.assertRaises(agent_api.Conflict):
                await preconditions.check_affected(db,self.root,'position-update',update,target,snapshot)
            await db.execute(text("SELECT set_config('trading.wa_position_write','off',true)"))
            await db.execute(text("INSERT INTO history(entity,entity_id,action,data,at) VALUES ('chat',:id,'platform','{\"platform\":\"telegram\"}','now')"), {'id':chat['chat_id']})
            with self.assertRaises(agent_api.Conflict):
                await preconditions.check_sources(db,self.root,[condition],[link],[document],chat['chat_id'])
