import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from local_analysis.backup import mark_server_restored, acknowledge, restore_status
from local_analysis.store import LocalStore
from local_analysis.submission import StepJournal
from local_analysis.whatsapp_restore import reconcile_position
from local_analysis.whatsapp_source import WhatsAppSource, _canonical
from local_analysis.whatsapp_wire import WhatsAppWire
from test_whatsapp_wire import fixture as source_fixture
from test_whatsapp_position_recovery import fixture as position_fixture, POSITION

class RestoreEndToEnd(unittest.TestCase):
    def test_restores_source_then_position_without_remote_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'archive'; (root/'_события').mkdir(parents=True)
            registration=copy.deepcopy(source_fixture('request_wa-source-event-register-v2')['payload'])
            for key in ('schema_version','instance_ref','idempotency_key'): registration.pop(key)
            registration['event']['sent_at']='2026-11-26T10:00:00+00:00'
            observation=registration['observation']; namespace=observation['archive_namespace']; session=observation['session_id']
            (root/'_waha_archive.json').write_text(json.dumps({'source':'whatsapp','namespace':namespace,'session':session,'timezone':'Europe/Podgorica'}))
            raw=json.dumps(registration['event']['raw_event'],ensure_ascii=False).encode()
            meta={'received_at':registration['event']['received_at'],'event':'message.any','session':session,'chat_id':observation['source_chat_id'],
                  'event_key':hashlib.sha256(_canonical.canonical(raw,webhook=True)).hexdigest(),'source_hash_profile':'waha-event-v1',
                  'raw_bytes_sha256':hashlib.sha256(raw).hexdigest(),'raw_file':'a.raw'}
            (root/'_события'/'a.raw').write_bytes(raw); (root/'_события'/'a.json').write_text(json.dumps(meta))
            source=WhatsAppSource(root,namespace,session); store=LocalStore(Path(tmp)/'state.sqlite',source)
            caps=source_fixture('capabilities_response'); source_result=source_fixture('response_wa-source-event-register-v2')['payload']['result']
            source_get=copy.deepcopy(source_fixture('response_wa-source-event-get-v2')); source_get['payload']['result']['event']=registration['event']
            observation_get=source_fixture('response_wa-source-observation-get-v2')
            source_lookup=source_fixture('response_wa-source-operation-get-v2')
            # Pick a committed source operation fixture rather than the unknown fixture.
            from test_whatsapp_wire import FIX
            source_lookup=copy.deepcopy(next(x['value'] for x in FIX if x['valid'] and x['definition']=='response_wa-source-operation-get-v2' and x['value']['payload']['result'].get('status')=='committed' and x['value']['payload']['result'].get('command')=='wa-source-event-register-v2'))
            position_request=position_fixture(POSITION,'request_position-confirm-v3')['payload']
            position_lookup=position_fixture(POSITION,'response_wa-position-operation-get-v4',lambda x:x['payload']['result'].get('command')=='position-confirm' and x['payload']['result'].get('result',{}).get('outcome')=='created')
            result=position_lookup['payload']['result']['result']; server_id=source_result['source_version_id']
            position_request['source_links'][0]['source_version_id']=server_id
            position_request['card']['provenance'][0]['source']['reference_id']=server_id
            result['readback']['source_links'][0]['link']['source_version_id']=server_id
            result['readback']['card']['provenance'][0]['source']['reference_id']=server_id
            result['readback']['summary']['primary_source_version_id']=server_id
            calls=[]
            def transport(mode,body,key):
                q=json.loads(body); calls.append((mode,q['command']))
                if q['command']=='capabilities': return 200,json.dumps(caps).encode()
                if mode=='execute': raise OSError('synthetic lost response')
                if q['command']=='wa-source-operation-get-v2':
                    value=copy.deepcopy(source_lookup); value['payload']['idempotency_key']=source_step['key']; value['payload']['result']['operation_sha256']=source_step['sha256']
                    return 200,json.dumps(value).encode()
                if q['command']=='wa-source-event-get-v2': return 200,json.dumps(source_get).encode()
                if q['command']=='wa-source-observation-get-v2': return 200,json.dumps(observation_get).encode()
                if q['command']=='wa-position-operation-get-v4':
                    value=copy.deepcopy(position_lookup); value['payload']['instance_ref']=caps['instance_ref']; value['payload']['idempotency_key']=position_step.key
                    value['payload']['result']['operation_sha256']=position_step.body_sha256
                    return 200,json.dumps(value).encode()
                if q['command']=='position-show':
                    c=position_request['source_state_preconditions'][0]
                    state={'source_version_id':c['source_version_id'],'observation_id':c['observation_id'],'observation_state_revision':c['observation_state_revision'],
                           'event_revision':c['event_revision'],'current_state':'current','revocation_event_ids':[],'recheck_required':False}
                    show={'schema_version':4,'position':result['readback'],'creation_fingerprint':result['creation_fingerprint'],'revision':result['revision'],'source_states':[state]}
                    return 200,json.dumps(show).encode()
                raise AssertionError(q)
            target=SimpleNamespace(instance_ref=caps['instance_ref'],origin='https://fixture.invalid',_transport=transport)
            wire=WhatsAppWire(store,target); source_step=wire.prepare('source','wa-source-event-register-v2',registration)
            self.assertEqual(wire.send('source')['state'],'unknown'); self.assertEqual(wire.reconcile('source')['state'],'operation_confirmed')
            local=source.versions()[0]['version_id']; condition=wire.current_source_precondition('source',local,source)
            position_request['source_state_preconditions']=[condition]
            # Bind the position step to the actual preserved user-approved snapshot.
            from local_analysis.prepare_snapshot import snapshot_hash
            from local_analysis.whatsapp_position import position_candidate
            local_card=copy.deepcopy(position_request['card'])
            local_card['company']['kpp']=position_request['enrichment']['company']['kpp']; local_card['company']['ogrn']=position_request['enrichment']['company']['ogrn']
            for assertion in local_card['provenance']:
                origin=assertion['source']; origin.pop('reference_id'); origin['local_source_version_id']=local; origin['local_attachment_version_id']=None
            scope={'kind':'selected_sources','source_version_ids':[local],'position_ids':[]}
            pos={'position_id':position_request['position_id'],'draft_revision':'r1','card':local_card,'client_text':None,
                 'sources':[{'local_source_version_id':local,'source_fingerprint':source.context(local)['fingerprint'],
                             'role':'primary','basis':'whatsapp','decision_id':None}], 'files':[], 'instruction_scope':scope,
                 'decisions':position_request['decisions'],'enrichment':position_request['enrichment']}
            chat=source.versions()[0]['chat_id']
            task_input={'title':'','instruction':None,'instruction_scope':scope,'kind':None,'source_rate':None,'final_rate':None,
                        'markup_pp':None,'chat_id':chat,'message_versions':[local],'file_versions':[]}
            snapshot={'id':position_request['confirmation']['snapshot_id'],'hash':'','task_revision':'r1',
                'target':{'instance_ref':target.instance_ref,'target_chat_id':1,'mapping_revision':'r1','archive_chat_id':chat,
                          'origin':target.origin,'label':'Synthetic'}, 'positions':[pos], 'task_input':task_input,
                'source_identity':{'platform':'whatsapp','archive_namespace':namespace,'session_id':session,'source_chat_id':observation['source_chat_id']}}
            snapshot['hash']=snapshot_hash(snapshot)
            position_request['installation_namespace']=namespace
            position_request['confirmation']['snapshot_hash']=snapshot['hash']; position_request['confirmation']['actor_ref']='local-operator'
            position_request['source_links'][0]['expected_revision']=condition['event_revision']
            result['readback']['source_links'][0]['link']['expected_revision']=condition['event_revision']
            position_lookup['payload']['result']['position_identity']['installation_namespace']=namespace
            self.assertEqual(position_candidate(snapshot,position_request['position_id'],namespace,position_request['confirmation']['confirmed_at'],target.instance_ref,{local:condition})['payload'],position_request)
            journal=StepJournal(store); position_step=journal.prepare_position_v4('submission',position_request['position_id'],'confirm',target,'position-confirm',position_request)
            with store.transaction() as db:
                db.execute('CREATE TABLE approved_snapshots(id TEXT PRIMARY KEY,task_id TEXT NOT NULL,data TEXT NOT NULL)')
                db.execute('CREATE TABLE submissions(id TEXT PRIMARY KEY,snapshot_id TEXT NOT NULL,state TEXT NOT NULL,plan TEXT NOT NULL,result TEXT NOT NULL,approval_key TEXT)')
                db.execute('INSERT INTO approved_snapshots VALUES (?,?,?)',(snapshot['id'],'task',store.encode({'snapshot':snapshot,'blocking':[],'warnings':[]})))
                db.execute('INSERT INTO submissions VALUES (?,?,?,?,?,?)',('submission',snapshot['id'],'unknown',store.encode([{'template':{'position_id':position_request['position_id'],'confirmation':position_request['confirmation']}}]),store.encode([{'position_id':position_request['position_id'],'state':'unknown'}]),'user-approval-key'))
            mark_server_restored(Path(tmp)/'state.sqlite')
            self.assertEqual(len(restore_status(Path(tmp)/'state.sqlite')['sources']),1)
            prior=sum(mode=='execute' for mode,_ in calls)
            self.assertEqual(reconcile_position(store,source,target,position_step.id)['status'],'verified')
            self.assertEqual(sum(mode=='execute' for mode,_ in calls),prior)
            with self.assertRaises(ValueError): acknowledge(Path(tmp)/'state.sqlite')  # Submission-level reconciliation remains required.

if __name__=='__main__': unittest.main()
