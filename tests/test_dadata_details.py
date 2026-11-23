import asyncio
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from local_analysis.app import create_app
from platform_pg_company_queries import details, _read_details
from tests.local_analysis.test_http import call


IDENTIFIERS = {'inn': '7707083893', 'kpp': '773601001', 'ogrn': '1027700132195'}


class ProviderDetailsTest(unittest.TestCase):
    def test_branch_filter_and_full_data(self):
        request = {'kind': 'dadata_details_request', 'schema_version': 3,
                   'request_id': str(uuid4()), 'identifiers': IDENTIFIERS}
        records = [
            {'value': 'Пример', 'new_field': {'code': 'future'}, 'data': {**IDENTIFIERS, 'name': {'full_with_opf': 'Пример'},
                      'licenses': [{'number': 'Л-1'}], 'state': {'status': 'ACTIVE'}}},
            {'data': {**IDENTIFIERS, 'kpp': '123456789', 'name': {'full_with_opf': 'Филиал'}}},
        ]
        seen = []
        def provider(identifiers, token):
            seen.append((identifiers, token))
            return json.dumps({'suggestions': records}, ensure_ascii=False).encode()
        response = details(request, 'synthetic', read_provider=provider)
        self.assertEqual(seen, [(IDENTIFIERS, 'synthetic')])
        self.assertEqual(len(response['candidates']), 1)
        self.assertEqual(response['candidates'][0]['data']['licenses'][0]['number'], 'Л-1')
        self.assertEqual(response['candidates'][0]['data']['state']['status'], 'ACTIVE')
        self.assertEqual(response['candidates'][0]['provider_fields'], {'value':'Пример', 'new_field':{'code':'future'}})
        request['identifiers'] = {'inn': None, 'kpp': None, 'ogrn': IDENTIFIERS['ogrn']}
        response = details(request, 'synthetic', read_provider=provider)
        self.assertEqual(len(response['candidates']), 2)
        self.assertEqual(details(request, 'synthetic', read_provider=lambda *_: b'x' * 1_000_001)['error_code'], 'result_too_large')
        hundred = {'suggestions': [records[0]] * 100}
        self.assertTrue(details(request, 'synthetic', read_provider=lambda *_: json.dumps(hundred).encode())['possibly_truncated'])
        near_limit = {'suggestions': [{'data': {**IDENTIFIERS, 'name': {'full_with_opf':'A' * 512},
                                               'blob': 'x' * 999160}}]}
        encoded = json.dumps(near_limit).encode()
        self.assertLess(len(encoded), 1_000_000)
        self.assertEqual(details(request, 'synthetic', read_provider=lambda *_: encoded)['error_code'], 'result_too_large')
        self.assertEqual(details(request, '')['error_code'], 'authentication')

    def test_kpp_is_sent_to_provider(self):
        captured = []
        class Response:
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self, size): return b'{}'
        class Opener:
            def open(self, request, timeout):
                captured.append((json.loads(request.data), timeout, request.get_header('Authorization')))
                return Response()
        with patch('platform_pg_company_queries.build_opener', return_value=Opener()):
            _read_details(IDENTIFIERS, 'synthetic')
        self.assertEqual(captured[0], ({'query': IDENTIFIERS['inn'], 'count': 100, 'kpp': IDENTIFIERS['kpp']}, 8, 'Token synthetic'))


class LocalDetailsTest(unittest.TestCase):
    def test_scope_revisions_and_provider_identity(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            events = root / 'archive' / '_события'
            events.mkdir(parents=True)
            (events / '1.json').write_text(json.dumps({'update': {'update_id': 1, 'message': {
                'message_id': 3, 'date': 1700000000, 'chat': {'id': 2}, 'text': 'synthetic'}}}))
            instance = str(uuid4())
            mutation = [False]
            scope_mutation = [False]
            malformed = [False]
            multiple = [False]
            provider_failure = [False]
            truncated = [False]
            delayed = [False]
            started, release = threading.Event(), threading.Event()
            candidate_name = ['Synthetic']
            app_ref = []
            def hook(target, payload):
                self.assertEqual(target, instance)
                current_name = candidate_name[0]
                if delayed[0]:
                    delayed[0] = False
                    started.set()
                    if not release.wait(5):
                        raise TimeoutError('test did not release the older request')
                if mutation[0]:
                    with app_ref[0].state.store.transaction() as db:
                        row = db.execute('SELECT task_id,id,data FROM drafts').fetchone()
                        draft = json.loads(row['data'])
                        draft['revision'] = str(uuid4())
                        db.execute('UPDATE drafts SET data=? WHERE task_id=? AND id=?',
                                   (json.dumps(draft), row['task_id'], row['id']))
                if scope_mutation[0]:
                    with app_ref[0].state.store.transaction() as db:
                        db.execute('UPDATE mappings SET scope=?',
                                   (json.dumps({'target_instance_ref':instance, 'target_chat_id':2}),))
                raw = {**IDENTIFIERS, 'state': {'status': 'ACTIVE'}}
                if malformed[0]: raw['inn'] = '1234567890'
                if provider_failure[0]:
                    return {'kind': 'dadata_details_response', 'schema_version': 3,
                            'request_id': payload['request_id'], 'provider': 'dadata', 'state': 'unavailable',
                            'checked_at': '2026-11-22T10:00:00Z', 'error_code': 'network',
                            'possibly_truncated':False, 'candidates': []}
                candidates = [{'name': current_name, **IDENTIFIERS, 'data': raw, 'provider_fields': {'value':current_name}}]
                if multiple[0]:
                    branch = {**IDENTIFIERS, 'kpp':'123456789'}
                    candidates.append({'name':'Synthetic branch', **branch, 'data':{**branch, 'branch_type':'BRANCH'}, 'provider_fields':{}})
                return {'kind': 'dadata_details_response', 'schema_version': 3,
                        'request_id': payload['request_id'], 'provider': 'dadata', 'state': 'ok',
                        'checked_at': '2026-11-22T10:00:00Z', 'error_code': None, 'possibly_truncated':truncated[0],
                        'candidates': candidates}
            app = create_app(root / 'archive', root / 'state.db', namespace=str(uuid4()),
                             password='synthetic', origin='http://127.0.0.1:8769', company_details_hook=hook)
            app_ref.append(app)
            async def run():
                _, headers, session = await call(app, 'POST', '/local/v1/login', {'password':'synthetic'},
                                                 [('origin','http://127.0.0.1:8769')])
                auth = [('cookie',headers[b'set-cookie'].decode().split(';')[0]),
                        ('origin','http://127.0.0.1:8769'),('x-csrf-token',session['csrf_token'])]
                _,_,chats=await call(app,'GET','/local/v1/chats',headers=auth)
                chat=chats['items'][0]['id']
                _,_,messages=await call(app,'GET',f'/local/v1/chats/{chat}/messages',headers=auth)
                source=messages['items'][0]['source_version_id']
                body={'chat_id':chat,'title':None,'message_versions':[source],'file_versions':[],
                      'instruction_scope':{'kind':'selected_sources','source_version_ids':[source],'position_ids':[]},
                      'kind':None,'source_rate':None,'final_rate':None,'markup_pp':None,'instruction':None}
                _,_,created=await call(app,'POST','/local/v1/tasks',body,auth+[('idempotency-key','task')])
                task=created['task']
                _,_,created=await call(app,'POST',f"/local/v1/tasks/{task['id']}/drafts",
                                       {'expected_revision':task['revision'],'source_version_id':source,'reason':None},
                                       auth+[('idempotency-key','draft')])
                draft=created['draft']
                with app.state.store.transaction() as db:
                    db.execute('INSERT INTO mappings VALUES (?,?,?)',(chat,'{}',json.dumps({'target_instance_ref':instance})))
                path=f"/local/v1/tasks/{task['id']}/drafts/{draft['position_id']}/company-details"
                body={'expected_revision':draft['revision'],'identifiers':IDENTIFIERS}
                status,_,response=await call(app,'POST',path,body,auth)
                self.assertEqual(status,200)
                self.assertEqual(response['candidates'][0]['data']['state']['status'],'ACTIVE')
                status,_,saved=await call(app,'POST',path+'/saved',body,auth)
                self.assertEqual(status,200)
                self.assertEqual(saved['items'][0]['snapshot'],response)
                self.assertTrue(saved['items'][0]['stored_at'])
                partial = {'expected_revision':draft['revision'], 'identifiers':{
                    'inn':IDENTIFIERS['inn'],'kpp':None,'ogrn':IDENTIFIERS['ogrn']}}
                status,_,saved=await call(app,'POST',path+'/saved',partial,auth)
                self.assertEqual(status,200)
                self.assertEqual(saved['items'][0]['snapshot']['candidates'][0]['kpp'],IDENTIFIERS['kpp'])
                provider_failure[0]=True
                status,_,failure=await call(app,'POST',path,body,auth)
                self.assertEqual((status,failure['state']),(200,'unavailable'))
                provider_failure[0]=False
                status,_,saved=await call(app,'POST',path+'/saved',body,auth)
                self.assertEqual(saved['items'][0]['snapshot'],response)
                multiple[0]=True
                status,_,_=await call(app,'POST',path,partial,auth)
                self.assertEqual(status,200)
                status,_,saved=await call(app,'POST',path+'/saved',partial,auth)
                self.assertEqual({item['snapshot']['candidates'][0]['kpp'] for item in saved['items']},
                                 {IDENTIFIERS['kpp'],'123456789'})
                multiple[0]=False
                delayed[0]=True
                old_request=asyncio.create_task(call(app,'POST',path,body,auth))
                self.assertTrue(await asyncio.to_thread(started.wait, 5))
                candidate_name[0]='Latest'
                try:
                    status,_,_=await call(app,'POST',path,body,auth)
                    self.assertEqual(status,200)
                finally:
                    release.set()
                self.assertEqual((await old_request)[0],200)
                status,_,saved=await call(app,'POST',path+'/saved',body,auth)
                self.assertEqual(saved['items'][0]['snapshot']['candidates'][0]['name'],'Latest')
                truncated[0]=True
                candidate_name[0]='Incomplete'
                broad={'expected_revision':draft['revision'], 'identifiers':{
                    'inn':IDENTIFIERS['inn'], 'kpp':None, 'ogrn':None}}
                self.assertEqual((await call(app,'POST',path,broad,auth))[0],200)
                truncated[0]=False
                status,_,saved=await call(app,'POST',path+'/saved',broad,auth)
                principal = next(item for item in saved['items']
                                 if item['snapshot']['candidates'][0]['kpp']==IDENTIFIERS['kpp'])
                self.assertEqual(principal['snapshot']['candidates'][0]['name'],'Latest')
                self.assertFalse(principal['snapshot']['possibly_truncated'])
                from local_analysis.backup import _sqlite_copy
                backup_path = root / 'copy.db'
                _sqlite_copy(root / 'state.db', backup_path)
                restored = create_app(root / 'archive', backup_path, namespace=str(app.state.store.archive.namespace),
                                      password='synthetic', origin='http://127.0.0.1:8769')
                _, restored_headers, restored_session = await call(restored,'POST','/local/v1/login',
                    {'password':'synthetic'}, [('origin','http://127.0.0.1:8769')])
                restored_auth = [('cookie',restored_headers[b'set-cookie'].decode().split(';')[0]),
                                 ('origin','http://127.0.0.1:8769'),('x-csrf-token',restored_session['csrf_token'])]
                status,_,saved=await call(restored,'POST',path+'/saved',body,restored_auth)
                self.assertEqual((status,saved['items'][0]['snapshot']['candidates'][0]['name']),(200,'Latest'))
                with app.state.store.transaction() as db:
                    db.execute('UPDATE mappings SET scope=?', (json.dumps({'target_instance_ref':str(uuid4())}),))
                status,_,saved=await call(app,'POST',path+'/saved',body,auth)
                self.assertEqual((status,saved['items']),(200,[]))
                with app.state.store.transaction() as db:
                    db.execute('UPDATE mappings SET scope=?', (json.dumps({'target_instance_ref':instance}),))
                malformed[0]=True
                status,_,_=await call(app,'POST',path,body,auth)
                self.assertEqual(status,503)
                malformed[0]=False
                scope_mutation[0]=True
                status,_,_=await call(app,'POST',path,body,auth)
                self.assertEqual(status,409)
                scope_mutation[0]=False
                with app.state.store.transaction() as db:
                    db.execute('UPDATE mappings SET scope=?', (json.dumps({'target_instance_ref':instance}),))
                mutation[0]=True
                status,_,_=await call(app,'POST',path,body,auth)
                self.assertEqual(status,409)
            asyncio.run(run())


if __name__ == '__main__':
    unittest.main()
