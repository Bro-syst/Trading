import os
import sys
import types
import unittest
from unittest.mock import patch
from local_analysis import __main__ as launch

class LaunchTest(unittest.TestCase):
    def test_explicit_config_injects_hook_without_network(self):
        args=['local_analysis','--archive','/tmp/synthetic-archive','--state','/tmp/synthetic-state.db','--namespace','11111111-1111-4111-8111-111111111111','--enable-analysis','--ledger','/tmp/synthetic-ledger.db']
        env={'LOCAL_ANALYSIS_PASSWORD':'synthetic-password','OPENROUTER_API_KEY':'synthetic-key'}
        with patch.dict(os.environ,env),patch.object(sys,'argv',args),patch.dict(sys.modules,{'jsonschema':types.ModuleType('jsonschema')}),patch.object(launch,'create_app',return_value=object()) as factory,patch.object(launch.uvicorn,'run') as run:
            launch.main()
            self.assertTrue(callable(factory.call_args.kwargs['analysis_hook']))
            self.assertEqual(factory.call_args.kwargs['ledger_path'],'/tmp/synthetic-ledger.db')
            self.assertEqual(run.call_args.kwargs['host'],'127.0.0.1')
            self.assertFalse(run.call_args.kwargs['access_log'])
    def test_unconfigured_model_does_not_create_hook(self):
        args=['local_analysis','--archive','/tmp/a','--state','/tmp/b','--namespace','11111111-1111-4111-8111-111111111111']
        with patch.dict(os.environ,{'LOCAL_ANALYSIS_PASSWORD':'synthetic-password'}),patch.object(sys,'argv',args),patch.object(launch,'create_app',return_value=object()) as factory,patch.object(launch.uvicorn,'run'):
            launch.main();self.assertIsNone(factory.call_args.kwargs['analysis_hook'])

    @unittest.skipUnless(__import__('importlib').util.find_spec('jsonschema'), 'jsonschema not installed')
    def test_cli_full_injected_provider_without_network(self):
        import asyncio
        import json
        import tempfile
        import uuid
        from pathlib import Path
        from test_http import call
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);events=root/'archive'/'_события';events.mkdir(parents=True)
            (events/'1.json').write_text(json.dumps({'update':{'update_id':1,'message':{'message_id':3,'date':1700000000,'chat':{'id':2},'text':'synthetic'}}}))
            argv=['local_analysis','--archive',str(root/'archive'),'--state',str(root/'state.db'),'--namespace',str(uuid.uuid4()),'--enable-analysis','--ledger',str(root/'ledger.db')]
            env={'LOCAL_ANALYSIS_PASSWORD':'synthetic-password','OPENROUTER_API_KEY':'synthetic-key'}; holder=[];calls=[]
            def transport(body,key,timeout):
                calls.append(True); payload=json.loads(body); selected=json.loads(payload['messages'][1]['content'][0]['text'])['selected_context'];src=selected['message_versions'][0]['source_version_id']
                answer={'schema_version':3,'task_id':selected['task_id'],'task_revision':selected['task_revision'],'reply':'synthetic','positions':[{'position_id':None,'draft_ref':'a','kind':'company','fields':[],'source_ids':[src],'file_ids':[]}],'questions':[]}
                return 200,[json.dumps({'choices':[{'finish_reason':'stop','message':{'content':json.dumps(answer)}}]}).encode()]
            with patch.dict(os.environ,env),patch.object(sys,'argv',argv),patch.object(launch.uvicorn,'run',side_effect=lambda app,**kw:holder.append(app)),patch('local_analysis.analysis._transport',side_effect=transport):
                launch.main(); app=holder[0]
                async def run():
                    _,headers,session=await call(app,'POST','/local/v1/login',{'password':'synthetic-password'},[('origin','http://127.0.0.1:8769')]);cookie=headers[b'set-cookie'].decode().split(';')[0];auth=[('cookie',cookie),('origin','http://127.0.0.1:8769'),('x-csrf-token',session['csrf_token'])]
                    _,_,chats=await call(app,'GET','/local/v1/chats',headers=auth);cid=chats['items'][0]['id'];_,_,messages=await call(app,'GET',f'/local/v1/chats/{cid}/messages',headers=auth);source=messages['items'][0]['source_version_id']
                    body={'chat_id':cid,'title':None,'message_versions':[source],'file_versions':[],'instruction_scope':{'kind':'selected_sources','source_version_ids':[source],'position_ids':[]},'kind':None,'source_rate':None,'final_rate':None,'markup_pp':None,'instruction':None}
                    _,_,created=await call(app,'POST','/local/v1/tasks',body,auth+[('idempotency-key','c')]);task=created['task'];path=f"/local/v1/tasks/{task['id']}/analysis"
                    _,_,started=await call(app,'POST',path,{'expected_revision':task['revision']},auth+[('idempotency-key','r')])
                    for _ in range(200):
                        _,_,state=await call(app,'GET',path+'/'+started['run_id'],headers=auth)
                        if state['state'] in ('completed','failed'):break
                        await asyncio.sleep(.01)
                    self.assertEqual((state['state'],state['application']),('completed','applied'))
                asyncio.run(run());self.assertEqual(len(calls),1)
