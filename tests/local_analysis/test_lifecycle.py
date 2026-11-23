import asyncio
import json
import tempfile
import unittest
import uuid
from pathlib import Path

from local_analysis.app import create_app
from local_analysis.run_routes import empty_draft
from test_http import call


class LifecycleTest(unittest.TestCase):
    def test_candidates_and_overlap(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            events = root/'archive'/'_события'
            events.mkdir(parents=True)
            for n in range(1, 4):
                msg = {'message_id':n,'date':1700000000+n,'chat':{'id':2},'text':str(n)}
                (events/f'{n}.json').write_text(json.dumps({'update':{'update_id':n,'message':msg}}))
            origin = 'http://127.0.0.1:8769'
            app = create_app(root/'archive', root/'state.db', namespace=uuid.uuid4(), password='x', origin=origin)
            store = app.state.store
            sources = sorted(app.state.archive.index().values(), key=lambda x:x['message']['message_id'])
            cid = sources[0]['chat_id']; ids = [v['id'] for v in sources]
            task_id, a, b, revision = [str(uuid.uuid4()) for _ in range(4)]
            task = {'id':task_id,'chat_id':cid,'revision':revision,'state':'needs_review','message_versions':ids,'file_versions':[],'run_id':None}
            da = empty_draft(a,str(uuid.uuid4()),'company'); da['status']='saved'
            db = empty_draft(b,str(uuid.uuid4()),'company')
            with store.transaction() as con:
                con.execute('INSERT INTO tasks VALUES (?,?,?,?,?)',(task_id,cid,revision,task['state'],store.encode(task)))
                for v in sources: con.execute('INSERT INTO membership VALUES (?,?,?,?)',(task_id,v['message_id'],v['id'],v['sha256']))
                for d in (da,db): con.execute('INSERT INTO drafts VALUES (?,?,?)',(task_id,d['position_id'],store.encode(d)))
                for pid, refs in ((a,ids[:2]),(b,ids[1:])):
                    con.execute('INSERT INTO position_candidates VALUES (?,?,?)',(task_id,pid,store.encode({'sources':refs,'files':{}})))
                for source in ids[:2]:
                    link={'position_id':a,'source_version_id':source,'attachment_version_id':None,'decision':'confirm'}
                    con.execute('INSERT INTO links VALUES (?,?,?)',(task_id,str(uuid.uuid4()),store.encode(link)))
            async def run():
                _, h, session = await call(app,'POST','/local/v1/login',{'password':'x'},[('origin',origin)])
                auth=[('cookie',h[b'set-cookie'].decode().split(';')[0]),('origin',origin),('x-csrf-token',session['csrf_token'])]
                async def mutate(path, body, key): return await call(app,'POST',path,body,auth+[('idempotency-key',key)])
                _,_,feed=await call(app,'GET',f'/local/v1/chats/{cid}/messages',headers=auth)
                states={m['source_version_id']:m['version_state'] for m in feed['items']}
                self.assertEqual(states[ids[0]]['disposition'],'processed')
                self.assertEqual(states[ids[1]]['work_state'],'in_progress')
                self.assertEqual(states[ids[2]]['work_state'],'in_progress')
                mark={'action':'mark_processed','messages':[{'message_id':sources[2]['message_id'],'expected_source_version_id':ids[2]}],'reason':None}
                self.assertEqual((await mutate(f'/local/v1/chats/{cid}/messages/disposition',mark,'mark'))[0],422)
                # An explicit rejection releases only that position/source pair.
                with store.transaction() as con:
                    rejected={'position_id':b,'source_version_id':ids[2],'attachment_version_id':None,'decision':'reject'}
                    con.execute('INSERT INTO links VALUES (?,?,?)',(task_id,str(uuid.uuid4()),store.encode(rejected)))
                _,_,feed=await call(app,'GET',f'/local/v1/chats/{cid}/messages',headers=auth)
                states={m['source_version_id']:m['version_state'] for m in feed['items']}
                self.assertEqual(states[ids[2]]['work_state'],'idle')
                self.assertEqual(states[ids[1]]['work_state'],'in_progress')

                path=f'/local/v1/tasks/{task_id}/disposition'
                body={'expected_revision':revision,'position_ids':[],'messages':[],'action':'defer','reason':None}
                first=await mutate(path,body,'defer'); self.assertEqual(first[0],200)
                self.assertEqual(first[2],(await mutate(path,body,'defer'))[2])
                self.assertEqual((await mutate(path,body,'stale'))[0],409)
                task2=str(uuid.uuid4()); rev2=str(uuid.uuid4())
                other={**task,'id':task2,'revision':rev2,'state':'draft'}
                with store.transaction() as con:
                    con.execute('INSERT INTO tasks VALUES (?,?,?,?,?)',(task2,cid,rev2,'draft',store.encode(other)))
                    con.execute('INSERT INTO membership VALUES (?,?,?,?)',(task2,sources[0]['message_id'],ids[0],sources[0]['sha256']))
                resume={**body,'expected_revision':first[2]['task_revision'],'action':'resume'}
                conflict=await mutate(path,resume,'resume'); self.assertEqual(conflict[0],409)
                self.assertEqual(conflict[2]['code'],'overlap')
                self.assertEqual(conflict[2]['fields']['conflicting_task_ids'],[task2])
                with store.transaction() as con:
                    con.execute('UPDATE tasks SET state=? WHERE id=?',('deferred',task2))
                resumed=await mutate(path,resume,'resume2'); self.assertEqual(resumed[0],200)
                edited={'update_id':4,'edited_message':{'message_id':1,'date':1700000001,
                        'edit_date':1700000005,'chat':{'id':2},'text':'редакция'}}
                (events/'4.json').write_text(json.dumps({'update':edited}))
                # Deferring stale work frees the source for the new revision.
                deferred=await mutate(path,{**body,'expected_revision':resumed[2]['task_revision']},'defer-stale-source')
                self.assertEqual(deferred[0],200)
                blocked=await mutate(f'/local/v1/tasks/{task_id}/drafts', {
                    'expected_revision':deferred[2]['task_revision'],'source_version_id':ids[0],'reason':None,
                },'draft-while-deferred')
                self.assertEqual((blocked[0],blocked[2]['code']),(422,'blocked'))
                stale=await mutate(path,{**resume,'expected_revision':deferred[2]['task_revision']},'resume-stale-source')
                self.assertEqual((stale[0],stale[2]['code']),(409,'snapshot_changed'))
            asyncio.run(run())
