import hashlib
import json
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'telegram-collector'))
from waha_ledger import Ledger
from local_analysis.store import Fault, LocalStore
from local_analysis.whatsapp_claims import WhatsAppClaimCoordinator
from local_analysis.whatsapp_source import WhatsAppSource, _canonical

class ClaimsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.base = Path(self.tmp.name)
        self.archive = self.base / 'archive'; (self.archive / '_события').mkdir(parents=True)
        (self.archive / '_waha_archive.json').write_text(json.dumps({'source':'whatsapp','namespace':str(uuid.UUID(int=1)),'session':'s','timezone':'Europe/Podgorica'}))
        self.source = WhatsAppSource(self.archive, uuid.UUID(int=1), 's')
        self.event = {'event':'message.any','session':'s','engine':'WEBJS','payload':{'id':'false_123@g.us_A1_999@lid','from':'123@g.us','fromMe':False,'timestamp':1795687200,'body':'Тест'}}
        self.add('a', self.event)
        self.v = self.source.versions()[0]
        self.store = LocalStore(self.base / 'state.sqlite', self.source)
        self.coordinator = WhatsAppClaimCoordinator(self.store, self.source, self.base / 'ledger.sqlite', Ledger)
        task = {'id':'task','chat_id':self.v['chat_id'],'revision':'r1','state':'draft','message_versions':[self.v['version_id']],'file_versions':[]}
        with self.store.transaction() as db:
            db.execute('INSERT INTO tasks VALUES (?,?,?,?,?)', ('task', task['chat_id'], 'r1', 'draft', self.store.encode(task)))
            db.execute('INSERT INTO membership VALUES (?,?,?,?)', ('task', self.v['message_id'], self.v['version_id'], self.v['source_hash']))

    def tearDown(self): self.tmp.cleanup()

    def add(self, name, event):
        raw=json.dumps(event).encode(); key=hashlib.sha256(_canonical.canonical(raw,webhook=True)).hexdigest()
        meta={'received_at':'2026-11-26T10:00:01+00:00','event':event['event'],'session':'s','chat_id':event['payload'].get('from','123@g.us'),'event_key':key,'source_hash_profile':'waha-event-v1','raw_bytes_sha256':hashlib.sha256(raw).hexdigest(),'raw_file':name+'.raw'}
        (self.archive/'_события'/f'{name}.raw').write_bytes(raw)
        (self.archive/'_события'/f'{name}.json').write_text(json.dumps(meta))

    def test_commit_postcheck_and_release(self):
        snap=self.coordinator.capture('task','r1')
        result,state=self.coordinator.apply('task','r1',snap,lambda db, task: 'ok')
        self.assertEqual((result,state),('ok','current'))
        self.assertEqual(self.coordinator.recheck('task'),'current')
        ledger=Ledger(self.base/'ledger.sqlite', self.archive, self.source.namespace,'s')
        try: self.assertEqual(ledger.claim_status(snap['components'][0]['members']), 'none')
        finally: ledger.close()

    def test_concurrent_claim_blocks_commit(self):
        snap=self.coordinator.capture('task','r1')
        component = snap['components'][0]
        ledger=Ledger(self.base/'ledger.sqlite', self.archive, self.source.namespace,'s')
        members=[tuple(member) for member in component['members']]
        token=ledger.claim(members[0], component['fingerprint'], 'other', members=members)
        try:
            with self.assertRaises(Fault) as exc: self.coordinator.apply('task','r1',snap,lambda db, task: self.fail('must not commit'))
            self.assertEqual(exc.exception.code, 'busy')
        finally:
            ledger.release(members[0], token); ledger.close()

    def test_expired_and_reclaimed_lease_never_commits(self):
        owner = self
        class Reclaimed(Ledger):
            def claim(self, key, fingerprint, actor, lease_seconds=900, members=None):
                token=super().claim(key,fingerprint,actor,lease_seconds,members)
                self.db.execute('UPDATE claims SET expires=0 WHERE token=?',(token,))
                other=Ledger(owner.base/'ledger.sqlite',owner.archive,owner.source.namespace,'s')
                try: other.claim(key,fingerprint,'other',members=members)
                finally: other.close()
                return token
        coordinator=WhatsAppClaimCoordinator(self.store,self.source,self.base/'ledger.sqlite',Reclaimed)
        snap=coordinator.capture('task','r1')
        with self.assertRaises(Fault) as exc:
            coordinator.apply('task','r1',snap,lambda db,task: self.fail('expired claim committed'))
        self.assertEqual(exc.exception.code,'snapshot_changed')

    def test_expiration_during_callback_rolls_back_local_write(self):
        class ClockJump(Ledger):
            def __init__(self,*args): super().__init__(*args); self.checks=0
            def now(self):
                import datetime
                self.checks += 1
                now=super().now()
                return now + datetime.timedelta(seconds=1800) if self.checks >= 3 else now
        coordinator=WhatsAppClaimCoordinator(self.store,self.source,self.base/'ledger.sqlite',ClockJump)
        snap=coordinator.capture('task','r1')
        def callback(db,task):
            db.execute("INSERT INTO events(task_id,kind,data) VALUES ('task','synthetic','{}')")
        with self.assertRaises(Fault): coordinator.apply('task','r1',snap,callback)
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM events WHERE kind='synthetic'").fetchone()[0],0)

    def test_unresolved_event_in_other_chat_does_not_block_capture(self):
        self.add('b',{'event':'message.edited','session':'s','payload':{'from':'456@g.us','editedMessageId':'ambiguous'}})
        snap=self.coordinator.capture('task','r1')
        self.assertEqual(len(snap['components']),1)

    def test_failed_release_is_durable_even_when_callback_fails(self):
        class FailedRelease(Ledger):
            def release(self, key, token): raise OSError('synthetic')
        coordinator=WhatsAppClaimCoordinator(self.store,self.source,self.base/'ledger.sqlite',FailedRelease)
        snap=coordinator.capture('task','r1')
        with self.assertRaises(RuntimeError):
            coordinator.apply('task','r1',snap,lambda db, task: (_ for _ in ()).throw(RuntimeError('synthetic')))
        with self.store.connect() as db:
            self.assertEqual(db.execute('SELECT state FROM claim_checks WHERE task_id=?',('task',)).fetchone()['state'], 'release_unknown')
        self.assertEqual(coordinator.recheck('task'), 'unknown')

    def test_whatsapp_snapshot_binds_source_and_current_context(self):
        from local_analysis.prepare_snapshot import build_snapshot, snapshot_hash
        from local_analysis.run_routes import empty_draft
        task_id='task'; position_id='00000000-0000-4000-8000-000000000010'
        decision_id='00000000-0000-4000-8000-000000000011'
        with self.store.transaction() as db:
            task=self.store.task(db,task_id)
            task.update(title='',instruction=None,instruction_scope={'kind':'selected_sources','source_version_ids':[self.v['version_id']],'position_ids':[]},
                        kind=None,source_rate=None,final_rate=None,markup_pp=None)
            self.store.save_task(db,task)
            draft=empty_draft(position_id,'r2',None)
            db.execute('INSERT INTO drafts VALUES (?,?,?)',(task_id,position_id,self.store.encode(draft)))
            decision={'decision_id':decision_id,'position_id':position_id,'supersedes':None,'subject':{'type':'source_link','outcome':'confirm','source_version_id':self.v['version_id'],'role':'primary'}}
            db.execute('INSERT INTO decisions VALUES (?,?,?,?,?)',(decision_id,task_id,position_id,'source',self.store.encode(decision)))
            link={'position_id':position_id,'decision':'confirm','source_version_id':self.v['version_id'],'attachment_version_id':None,'role':'primary','basis':'user','decision_id':decision_id}
            db.execute('INSERT INTO links VALUES (?,?,?)',(task_id,'link',self.store.encode(link)))
            db.execute('INSERT INTO mappings VALUES (?,?,?)',(task['chat_id'],self.store.encode({'target_chat_id':1,'revision':'r1'}),self.store.encode({'target_instance_ref':'instance','target_platform':'whatsapp'})))
        captured=self.coordinator.capture(task_id,'r1')
        self.coordinator.apply(task_id,'r1',captured,lambda db, task: None)
        target={'label':'Synthetic','origin':'https://fixture.invalid','instance_ref':'instance','mapping_revision':'r1','archive_chat_id':self.v['chat_id'],'target_chat_id':1}
        with self.store.connect() as db:
            snapshot=build_snapshot(db,self.store,self.store.task(db,task_id),[position_id],target)['snapshot']
        self.assertEqual(snapshot['source_identity']['session_id'],'s')
        self.assertEqual(snapshot_hash(snapshot),snapshot['hash'])
        snapshot['source_identity']['session_id']='other'
        self.assertNotEqual(snapshot_hash(snapshot),snapshot['hash'])

    def test_change_invalidates_captured_snapshot(self):
        snap=self.coordinator.capture('task','r1')
        self.add('b', dict(self.event, payload=dict(self.event['payload'],id='false_123@g.us_A2_999@lid',replyTo={'id':self.event['payload']['id']})))
        with self.assertRaises(Fault) as exc: self.coordinator.apply('task','r1',snap,lambda db, task: self.fail('must not commit'))
        self.assertEqual(exc.exception.code,'snapshot_changed')

if __name__ == '__main__': unittest.main()
