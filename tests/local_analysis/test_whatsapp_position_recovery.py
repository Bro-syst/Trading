import copy
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID
from local_analysis.store import LocalStore
from local_analysis.submission import StepJournal, DefiniteRejection
from local_analysis.whatsapp_position import PositionV4Recovery

ROOT=Path(__file__).resolve().parents[2]
SOURCE=json.loads((ROOT/'Проект-WhatsApp-контракта'/'fixtures.json').read_text())
POSITION=json.loads((ROOT/'Проект-WhatsApp-контракта'/'position-v4.fixtures.json').read_text())
def fixture(items, name, condition=lambda x:True):
    return copy.deepcopy(next(x['value'] for x in items if x['definition']==name and x['valid'] and condition(x['value'])))

class RecoveryTest(unittest.TestCase):
    def test_timeout_lookup_readback_and_exact_header_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive=SimpleNamespace(root=Path(tmp)/'archive',namespace='00000000-0000-4000-8000-000000000001')
            store=LocalStore(Path(tmp)/'state.sqlite',archive); journal=StepJournal(store)
            req=fixture(POSITION,'request_position-confirm-v3'); payload=req['payload']
            caps=fixture(SOURCE,'capabilities_response'); caps['instance_ref']=payload['instance_ref']
            lookup=fixture(POSITION,'response_wa-position-operation-get-v4',lambda x:x['payload']['result'].get('command')=='position-confirm' and x['payload']['result'].get('result',{}).get('outcome')=='created')
            result=lookup['payload']['result']['result']; conditions=payload['source_state_preconditions']
            show={'schema_version':4,'position':result['readback'],'revision':result['revision'],'creation_fingerprint':result['creation_fingerprint'],
                  'source_states':[{'source_version_id':c['source_version_id'],'observation_id':c['observation_id'],
                    'observation_state_revision':c['observation_state_revision'],'event_revision':c['event_revision'],
                    'current_state':'current','revocation_event_ids':[],'recheck_required':False} for c in conditions]}
            calls=[]; state={'show':show,'allow_sources':True,'wrong_instance':False}
            def transport(mode,body,key):
                envelope=json.loads(body); calls.append((mode,envelope['command'],body,key))
                if envelope['command']=='capabilities': return 200,json.dumps(caps).encode()
                if mode=='execute': raise OSError('synthetic commit before response loss')
                if envelope['command']=='wa-position-operation-get-v4':
                    value=copy.deepcopy(lookup); value['payload']['instance_ref']=payload['instance_ref']; value['payload']['idempotency_key']=step.key
                    value['payload']['result']['operation_sha256']=step.body_sha256
                    if state['wrong_instance']: value['payload']['instance_ref']='00000000-0000-4000-8000-000000000099'
                    return 200,json.dumps(value).encode()
                if envelope['command']=='position-show': return 200,json.dumps(state['show']).encode()
                raise AssertionError(envelope)
            target=SimpleNamespace(instance_ref=payload['instance_ref'],origin='https://fixture.invalid',_transport=transport)
            step=journal.prepare_position_v4('submission',payload['position_id'],'confirm',target,'position-confirm',payload)
            self.assertEqual(UUID(step.key).version,4); self.assertEqual(str(UUID(step.key)),step.key)
            self.assertEqual(json.loads(step.body),req); self.assertNotIn('idempotency_key',payload)
            recovery=PositionV4Recovery(journal,target,lambda x:state['allow_sources'])
            self.assertEqual(recovery.send(step.id).state,'unknown')
            state['wrong_instance']=True
            self.assertEqual(recovery.reconcile(step.id).state,'unknown')
            state['wrong_instance']=False
            state['allow_sources']=False
            self.assertEqual(recovery.reconcile(step.id).state,'unknown')
            state['allow_sources']=True
            # Even mutually consistent lookup/show cannot replace the approved card.
            good_lookup=copy.deepcopy(lookup)
            lookup['payload']['result']['result']['readback']['card']['company']['name']='Other'
            state['show']['position']['card']['company']['name']='Other'
            self.assertEqual(recovery.reconcile(step.id).state,'unknown')
            lookup=good_lookup
            state['show']['position']=copy.deepcopy(good_lookup['payload']['result']['result']['readback'])
            state['show']['source_states'][0]['current_state']='deleted'
            self.assertEqual(recovery.reconcile(step.id).state,'unknown')
            state['show']=show=copy.deepcopy(show); show['source_states'][0]['current_state']='current'
            self.assertEqual(recovery.reconcile(step.id).state,'confirmed')
            execute=[c for c in calls if c[1]=='position-confirm']
            self.assertEqual(len(execute),1); self.assertEqual(execute[0][2:],(step.body,step.key))
            self.assertFalse(any(c[1]=='operation-status' for c in calls))
            from local_analysis.backup import mark_server_restored, acknowledge
            mark_server_restored(Path(tmp)/'state.sqlite')
            with self.assertRaises(DefiniteRejection): recovery.reconcile(step.id)
            self.assertEqual(recovery.reconcile(step.id,allow_restore=True).state,'confirmed')
            with self.assertRaises(ValueError): acknowledge(Path(tmp)/'state.sqlite')  # No approved submission exists.
            with self.assertRaises(DefiniteRejection): journal.prepare_position_v4('submission',payload['position_id'],'confirm',target,'position-confirm',dict(payload,instance_ref='00000000-0000-4000-8000-000000000000'))

    def test_existing_requires_current_readback_and_matching_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive=SimpleNamespace(root=Path(tmp)/'archive',namespace='00000000-0000-4000-8000-000000000001')
            store=LocalStore(Path(tmp)/'state.sqlite',archive); journal=StepJournal(store)
            req=fixture(POSITION,'request_position-confirm-v3'); payload=req['payload']
            caps=fixture(SOURCE,'capabilities_response'); caps['instance_ref']=payload['instance_ref']
            lookup=fixture(POSITION,'response_wa-position-operation-get-v4',lambda x:x['payload']['result'].get('command')=='position-confirm' and x['payload']['result'].get('result',{}).get('outcome')=='existing')
            result=lookup['payload']['result']['result']; created=result['creation_result']; state={'bad_identity':True}
            show={'schema_version':4,'position':created['readback'],'revision':created['revision'],'creation_fingerprint':created['creation_fingerprint'],
                  'source_states':[{'source_version_id':c['source_version_id'],'observation_id':c['observation_id'],'observation_state_revision':c['observation_state_revision'],
                    'event_revision':c['event_revision'],'current_state':'current','revocation_event_ids':[],'recheck_required':False} for c in payload['source_state_preconditions']]}
            def transport(mode,body,key):
                envelope=json.loads(body)
                if envelope['command']=='capabilities': return 200,json.dumps(caps).encode()
                if mode=='execute': raise OSError('synthetic lost reply')
                if envelope['command']=='wa-position-operation-get-v4':
                    value=copy.deepcopy(lookup); value['payload']['instance_ref']=payload['instance_ref']; value['payload']['idempotency_key']=step.key
                    value['payload']['result']['operation_sha256']=step.body_sha256
                    if state['bad_identity']: value['payload']['result']['result']['current_position_show']['position_id']='33333333-3333-4333-8333-333333333333'
                    return 200,json.dumps(value).encode()
                if envelope['command']=='position-show': return 200,json.dumps(show).encode()
                raise AssertionError(envelope)
            target=SimpleNamespace(instance_ref=payload['instance_ref'],origin='https://fixture.invalid',_transport=transport)
            step=journal.prepare_position_v4('submission',payload['position_id'],'confirm',target,'position-confirm',payload)
            recovery=PositionV4Recovery(journal,target,lambda _:True)
            self.assertEqual(recovery.send(step.id).state,'unknown')
            self.assertEqual(recovery.reconcile(step.id).state,'unknown')
            state['bad_identity']=False
            self.assertEqual(recovery.reconcile(step.id).state,'confirmed')

    def test_missing_v4_lookup_capability_blocks_dispatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive=SimpleNamespace(root=Path(tmp)/'archive',namespace='00000000-0000-4000-8000-000000000001')
            store=LocalStore(Path(tmp)/'state.sqlite',archive); journal=StepJournal(store)
            req=fixture(POSITION,'request_position-confirm-v3'); payload=req['payload']
            caps=fixture(SOURCE,'capabilities_response'); caps['instance_ref']=payload['instance_ref']
            caps['commands']=[x for x in caps['commands'] if x['command']!='wa-position-operation-get-v4']; calls=[]
            def transport(mode,body,key): calls.append(mode); return 200,json.dumps(caps).encode()
            target=SimpleNamespace(instance_ref=payload['instance_ref'],origin='https://fixture.invalid',_transport=transport)
            step=journal.prepare_position_v4('submission',payload['position_id'],'confirm',target,'position-confirm',payload)
            with self.assertRaises(DefiniteRejection): PositionV4Recovery(journal,target,lambda _:True).send(step.id)
            self.assertNotIn('execute',calls); self.assertEqual(journal.load(step.id).state,'prepared')

    def test_restored_prepared_position_stays_unknown_and_blocked(self):
        from local_analysis.backup import mark_server_restored, acknowledge
        with tempfile.TemporaryDirectory() as tmp:
            archive=SimpleNamespace(root=Path(tmp)/'archive',namespace='00000000-0000-4000-8000-000000000001')
            state=Path(tmp)/'state.sqlite'; store=LocalStore(state,archive); journal=StepJournal(store)
            req=fixture(POSITION,'request_position-confirm-v3'); payload=req['payload']
            target=SimpleNamespace(instance_ref=payload['instance_ref'],origin='https://fixture.invalid',_transport=lambda *args:None)
            step=journal.prepare_position_v4('submission',payload['position_id'],'confirm',target,'position-confirm',payload)
            mark_server_restored(state)
            self.assertEqual(journal.load(step.id).state,'unknown')
            with self.assertRaises(ValueError): acknowledge(state)
            with self.assertRaises(DefiniteRejection): PositionV4Recovery(journal,target,lambda _:True).reconcile(step.id)

    def test_other_v4_commands_require_independent_postcondition(self):
        for command in ('position-update','position-links-update','position-text-save'):
            with self.subTest(command=command), tempfile.TemporaryDirectory() as tmp:
                archive=SimpleNamespace(root=Path(tmp)/'archive',namespace='00000000-0000-4000-8000-000000000001')
                store=LocalStore(Path(tmp)/'state.sqlite',archive); journal=StepJournal(store)
                req=fixture(POSITION,'request_'+command+'-v3'); payload=req['payload']
                lookup=fixture(POSITION,'response_wa-position-operation-get-v4',lambda x:x['payload']['result'].get('command')==command)
                result=lookup['payload']['result']['result']; result['readback']['summary']['revision']=result['revision']
                payload['position_id']=result['readback']['summary']['position_id']
                cap=fixture(SOURCE,'capabilities_response'); cap['instance_ref']=payload['instance_ref']
                source_template=fixture(POSITION,'request_position-confirm-v3')['payload']['source_state_preconditions'][0]
                payload['source_state_preconditions']=[]
                for link in result['readback']['source_links']:
                    condition=copy.deepcopy(source_template); condition['source_version_id']=link['link']['source_version_id']; condition['attachments']=[]
                    payload['source_state_preconditions'].append(condition)
                show={'schema_version':4,'position':result['readback'],'revision':result['revision'],'creation_fingerprint':'a'*64,
                      'source_states':[{'source_version_id':c['source_version_id'],'observation_id':c['observation_id'],
                        'observation_state_revision':c['observation_state_revision'],'event_revision':c['event_revision'],
                        'current_state':'current','revocation_event_ids':[],'recheck_required':False} for c in payload['source_state_preconditions']]}
                status={'allow':False}
                def transport(mode,body,key):
                    envelope=json.loads(body)
                    if envelope['command']=='capabilities': return 200,json.dumps(cap).encode()
                    if mode=='execute': raise OSError('lost response')
                    if envelope['command']=='wa-position-operation-get-v4':
                        value=copy.deepcopy(lookup); value['payload']['instance_ref']=payload['instance_ref']; value['payload']['idempotency_key']=step.key
                        value['payload']['result']['operation_sha256']=step.body_sha256
                        value['payload']['result']['position_identity']={'installation_namespace':payload['installation_namespace'],'position_id':payload['position_id']}
                        return 200,json.dumps(value).encode()
                    if envelope['command']=='position-show': return 200,json.dumps(show).encode()
                    raise AssertionError(envelope)
                target=SimpleNamespace(instance_ref=payload['instance_ref'],origin='https://fixture.invalid',_transport=transport)
                step=journal.prepare_position_v4('submission',payload['position_id'],command,target,command,payload)
                recovery=PositionV4Recovery(journal,target,lambda _:True,lambda req,result:status['allow'])
                self.assertEqual(recovery.send(step.id).state,'unknown')
                self.assertEqual(recovery.reconcile(step.id).state,'unknown')
                status['allow']=True
                self.assertEqual(recovery.reconcile(step.id).state,'confirmed')

    def test_explicit_retry_unknown_uses_same_key_and_exact_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive=SimpleNamespace(root=Path(tmp)/'archive',namespace='00000000-0000-4000-8000-000000000001')
            store=LocalStore(Path(tmp)/'state.sqlite',archive); journal=StepJournal(store)
            req=fixture(POSITION,'request_position-confirm-v3'); payload=req['payload']
            caps=fixture(SOURCE,'capabilities_response'); caps['instance_ref']=payload['instance_ref']
            lookup=fixture(POSITION,'response_wa-position-operation-get-v4',lambda x:x['payload']['result'].get('command')=='position-confirm' and x['payload']['result'].get('result',{}).get('outcome')=='created')
            result=lookup['payload']['result']['result']; calls=[]; status={'committed':False}
            def transport(mode,body,key):
                envelope=json.loads(body)
                if envelope['command']=='capabilities': return 200,json.dumps(caps).encode()
                if mode=='execute':
                    calls.append((body,key))
                    if len(calls)==1: raise OSError('synthetic pre-commit failure')
                    status['committed']=True; return 200,json.dumps(result).encode()
                if envelope['command']=='wa-position-operation-get-v4':
                    response=copy.deepcopy(lookup); response['payload']['instance_ref']=payload['instance_ref']; response['payload']['idempotency_key']=step.key
                    if status['committed']: response['payload']['result']['operation_sha256']=step.body_sha256
                    else: response['payload']['result']={'status':'unknown'}
                    return 200,json.dumps(response).encode()
                if envelope['command']=='position-show':
                    show={'schema_version':4,'position':result['readback'],'revision':result['revision'],'creation_fingerprint':result['creation_fingerprint'],
                          'source_states':[{'source_version_id':c['source_version_id'],'observation_id':c['observation_id'],
                             'observation_state_revision':c['observation_state_revision'],'event_revision':c['event_revision'],
                             'current_state':'current','revocation_event_ids':[],'recheck_required':False} for c in payload['source_state_preconditions']]}
                    return 200,json.dumps(show).encode()
                raise AssertionError(envelope)
            target=SimpleNamespace(instance_ref=payload['instance_ref'],origin='https://fixture.invalid',_transport=transport)
            step=journal.prepare_position_v4('submission',payload['position_id'],'confirm',target,'position-confirm',payload)
            recovery=PositionV4Recovery(journal,target,lambda _:True)
            self.assertEqual(recovery.send(step.id).state,'unknown')
            self.assertEqual(recovery.retry_unknown(step.id).state,'unknown')
            self.assertEqual(calls,[(step.body,step.key),(step.body,step.key)])
            self.assertEqual(recovery.reconcile(step.id).state,'confirmed')
            with store.connect() as db:
                self.assertGreaterEqual(db.execute('SELECT count(*) FROM position_v4_evidence').fetchone()[0],3)

if __name__=='__main__': unittest.main()
