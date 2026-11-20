"""Client preparation keeps credentials in headers and files out of path fields."""
import argparse
import base64
import json
import io
import hashlib
import os
from unittest.mock import patch
import tempfile
import unittest
from pathlib import Path
import agent_client as c


class AgentClientTest(unittest.TestCase):
    def test_request_and_retry_key(self):
        env={'AGENT_API_URL':'https://example.org','AGENT_API_KEY':'x'*43}
        req=c.prepare(argparse.Namespace(mode='execute',operation_id='0123456789abcdef',attach=[]),{'command':'ingest','payload':{'text':'example'}},env)
        self.assertEqual(req.full_url,'https://example.org/agent/v1/execute')
        self.assertEqual(req.get_header('Authorization'),'Bearer '+env['AGENT_API_KEY'])
        self.assertEqual(req.get_header('Idempotency-key'),'0123456789abcdef')
        self.assertNotIn(env['AGENT_API_KEY'],req.full_url)
        with self.assertRaises(ValueError): c.prepare(argparse.Namespace(mode='execute',operation_id=None,attach=[]),{'command':'ingest','payload':{}},env)
        with self.assertRaises(ValueError): c.prepare(argparse.Namespace(mode='execute',operation_id='0123456789abcdef',attach=[],output='/tmp/not-used'),{'command':'ingest','payload':{}},env)
        with self.assertRaises(ValueError): c.prepare(argparse.Namespace(mode='query',operation_id=None,attach=[],output=None),{'command':'document-read','payload':{'document_id':1}},env)
        with self.assertRaises(ValueError): c.endpoint('http://example.org')
        with self.assertRaises(ValueError): c.endpoint('https://example.org/path')
        for bad in ('https://example.org?', 'https://example.org#', 'https://example.org:0'):
            with self.assertRaises(ValueError): c.endpoint(bad)

    def test_cloudflare_credentials_are_optional_and_paired(self):
        args=argparse.Namespace(mode='query',operation_id=None,attach=[])
        body={'command':'sources','payload':{'date':'2026-11-17'}}
        env={'AGENT_API_URL':'https://example.org','AGENT_API_KEY':'x'*43}
        self.assertIsNone(c.prepare(args,body,env).get_header('Cf-access-client-id'))
        with self.assertRaises(ValueError): c.prepare(args,body,{**env,'CF_ACCESS_CLIENT_ID':'abc.access'})
        req=c.prepare(args,body,{**env,'CF_ACCESS_CLIENT_ID':'abc.access','CF_ACCESS_CLIENT_SECRET':'secret'})
        self.assertEqual(req.get_header('Cf-access-client-id'),'abc.access')
        self.assertEqual(req.get_header('Cf-access-client-secret'),'secret')
        self.assertNotIn('secret',req.full_url)
        self.assertNotIn('secret',json.dumps(c.redact({'error':'secret'},['secret'])))

    def test_redaction_in_nested_server_responses(self):
        secret='x'*43
        self.assertNotIn(secret, json.dumps(c.redact({'error':['prefix '+secret]},secret)))

    def test_main_reads_utf8_input_file(self):
        class Response(io.BytesIO):
            def __enter__(self): return self
            def __exit__(self, *args): self.close()
        class Opener:
            def open(self, req, timeout):
                self.payload=json.loads(req.data)
                return Response(b'{"ok":true}')
        with tempfile.TemporaryDirectory() as d:
            f=Path(d)/'запрос.json'
            f.write_text(json.dumps({'command':'sources','payload':{'date':'2026-11-17','name':'источник'}},ensure_ascii=False),encoding='utf-8')
            opener=Opener()
            with patch.dict(os.environ,{'AGENT_API_URL':'https://example.org','AGENT_API_KEY':'x'*43}), patch('sys.argv',['agent_client.py','query','--input-file',str(f)]), patch('sys.stdout',new_callable=io.StringIO), patch.object(c,'build_opener',return_value=opener):
                self.assertEqual(c.main(),0)
            self.assertEqual(opener.payload['payload']['name'],'источник')

    def test_download_validates_and_never_overwrites(self):
        class Response(io.BytesIO):
            def __enter__(self): return self
            def __exit__(self, *args): self.close()
        class Opener:
            def __init__(self, result): self.result=result
            def open(self, req, timeout): return Response(json.dumps(self.result).encode())
        content=b'fictional document'
        result={'name':'sample.txt','data':base64.b64encode(content).decode(),'sha256':hashlib.sha256(content).hexdigest()}
        env={'AGENT_API_URL':'https://example.org','AGENT_API_KEY':'x'*43}
        with tempfile.TemporaryDirectory() as d:
            target=Path(d)/'download.txt'
            def run(response):
                with patch.dict(os.environ,env), patch('sys.argv',['agent_client.py','query','--output',str(target)]), patch('sys.stdin',io.StringIO('{"command":"document-read","payload":{"document_id":1}}')), patch('sys.stdout',new_callable=io.StringIO), patch.object(c,'build_opener',return_value=Opener(response)):
                    return c.main()
            self.assertEqual(run({**result,'sha256':'0'*64}),1)
            self.assertFalse(target.exists())
            self.assertEqual(run({**result,'data':'invalid!'}),1)
            self.assertFalse(target.exists())
            self.assertEqual(run(result),0)
            self.assertEqual(target.read_bytes(),content)
            self.assertEqual(target.stat().st_mode & 0o777,0o600)
            self.assertEqual(run(result),1)
            self.assertEqual(target.read_bytes(),content)

    def test_files_are_encoded_not_server_paths(self):
        env={'AGENT_API_URL':'https://example.org','AGENT_API_KEY':'x'*43}
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'example.txt'; path.write_bytes(b'example file')
            req=c.prepare(argparse.Namespace(mode='execute',operation_id='0123456789abcdef',attach=[str(path)]),{'command':'document-upload','payload':{'term_id':1}},env)
            payload=json.loads(req.data)['payload']
            self.assertNotIn(str(path),req.data.decode())
            self.assertEqual(base64.b64decode(payload['files'][0]['data']),b'example file')
            self.assertEqual(payload['files'][0]['name'],'example.txt')
            source=c.prepare(argparse.Namespace(mode='execute',operation_id='0123456789abcdef',attach=[str(path)]),{'command':'ingest-attachment','payload':{'message_id':1}},env)
            self.assertEqual(base64.b64decode(json.loads(source.data)['payload']['data']),b'example file')
            with self.assertRaises(ValueError): c.prepare(argparse.Namespace(mode='query',operation_id=None,attach=[str(path)]),{'command':'document-upload','payload':{}},env)

if __name__=='__main__': unittest.main()
