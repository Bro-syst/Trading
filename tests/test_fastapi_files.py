"""File service checks on a disposable v3 database and registered files."""
from contextlib import closing
import base64
import os
import unittest
from unittest.mock import patch

import file_service
import test_invoice_independent as fixture
import trading
import web_core as core


class FileServiceChecks(unittest.TestCase):
    setUp = fixture.InvoiceIndependent.setUp
    cli = fixture.InvoiceIndependent.cli
    snapshot = fixture.InvoiceIndependent.snapshot
    message = fixture.InvoiceIndependent.message
    company_offer = fixture.InvoiceIndependent.company_offer
    invoice = fixture.InvoiceIndependent.invoice

    def test_registered_download_and_integrity(self):
        with closing(core.connect(self.root)) as db:
            name, content = file_service.download(db, self.root, self.old_doc['document_id'])
            self.assertEqual(name, 'old-card.pdf')
            self.assertEqual(content, b'TEST old company document')
            record = trading.row(db, 'documents', self.old_doc['document_id'])
            trading.safe(self.root, record['path']).write_bytes(b'changed')
            with self.assertRaises(ValueError):
                file_service.download(db, self.root, self.old_doc['document_id'])

    def test_upload_select_download_revoke(self):
        with closing(core.connect(self.root)) as db, patch.dict(os.environ, {'PUBLIC_BASE_URL':'https://public.example'}):
            item = next(x for x in core.search(db, self.root, {'date':fixture.DAY})['items']
                        if x['term_id'] == self.old_tid)
            db.execute('BEGIN IMMEDIATE')
            uploaded = file_service.upload(db, self.root, self.old_tid, {
                'date':fixture.DAY, 'version':item['version'],
                'files':[{'name':'test.pdf', 'data':base64.b64encode(b'pdf data').decode()}],
            }, [])
            db.commit()
            document_id = uploaded['documents'][0]['document_id']
            self.assertEqual(file_service.download(db, self.root, document_id)[1], b'pdf data')
            db.execute('BEGIN IMMEDIATE')
            selected = file_service.share(db, self.root, self.old_tid, document_id, {'selected':True})
            db.commit()
            token = selected['url'].rsplit('/',1)[1]
            self.assertEqual(file_service.public_download(db, self.root, token)[1], b'pdf data')
            db.execute('BEGIN IMMEDIATE')
            file_service.share(db, self.root, self.old_tid, document_id, {'selected':False})
            db.commit()
            with self.assertRaises(ValueError):
                file_service.public_download(db, self.root, token)

    def test_http_adapters_file_parity(self):
        import asyncio
        import http.client
        import importlib.util
        import json
        import shutil
        import threading
        import time
        import web
        from fastapi_search import create_app

        second = self.root.parent / 'files-asgi'
        shutil.copytree(self.root, second)
        server = web.ThreadingHTTPServer(('127.0.0.1', 0), web.Handler)
        server.root = self.root
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        token = 'file-parity-session'
        web.SESSIONS[token] = {'expires': time.time()+60, 'csrf':'csrf'}
        self.addCleanup(web.SESSIONS.pop, token, None)
        app = create_app(second, server.server_port, dict(web.SESSIONS))
        host = f'127.0.0.1:{server.server_port}'

        async def asgi(method, path, payload):
            body = json.dumps(payload).encode() if payload is not None else b''
            headers = [(b'host',host.encode()), (b'cookie',('session='+token).encode())]
            if payload is not None:
                headers += [(b'origin',('http://'+host).encode()), (b'x-csrf-token',b'csrf'),
                            (b'content-type',b'application/json'), (b'content-length',str(len(body)).encode())]
            messages = []
            async def receive(): return {'type':'http.request','body':body,'more_body':False}
            async def send(message): messages.append(message)
            await app({'type':'http','method':method,'path':path,'scheme':'http',
                       'query_string':b'','headers':headers}, receive, send)
            return messages[0]['status'], dict(messages[0]['headers']), messages[1]['body']

        def legacy(method, path, payload):
            body = json.dumps(payload).encode() if payload is not None else None
            headers = {'Host':host, 'Cookie':'session='+token}
            if body is not None:
                headers.update({'Origin':'http://'+host, 'X-CSRF-Token':'csrf',
                                'Content-Type':'application/json'})
            conn = http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=5)
            try:
                conn.request(method,path,body,headers)
                response=conn.getresponse()
                return response.status, {k.lower().encode():v.encode() for k,v in response.getheaders()}, response.read()
            finally:
                conn.close()

        def compare(method,path,payload=None):
            left=legacy(method,path,payload)
            right=asyncio.run(asgi(method,path,payload))
            self.assertEqual((left[0],left[2]),(right[0],right[2]))
            for key in (b'content-type',b'content-disposition',b'cache-control',b'x-content-type-options',b'content-security-policy'):
                self.assertEqual(left[1].get(key),right[1].get(key))
            return left

        with closing(core.connect(self.root)) as db:
            item = next(x for x in core.search(db,self.root,{'date':fixture.DAY})['items'] if x['term_id']==self.old_tid)
        payload={'date':fixture.DAY,'version':item['version'],
                 'files':[{'name':'test.pdf','data':base64.b64encode(b'pdf data').decode()}]}
        # Upload result includes generated filenames and hashes. Compare structural fields
        # and verify the stored bytes independently on both fixtures.
        path=f'/api/terms/{self.old_tid}/documents'
        left=legacy('POST',path,payload); right=asyncio.run(asgi('POST',path,payload))
        self.assertEqual((left[0],right[0]),(200,200))
        lid=json.loads(left[2])['documents'][0]['document_id']
        rid=json.loads(right[2])['documents'][0]['document_id']
        self.assertEqual(lid,rid)
        compare('GET',f'/api/documents/{lid}')
        did=self.old_doc['document_id']
        with patch.dict(os.environ, {'PUBLIC_BASE_URL':'https://public.example'}):
            endpoint=f'/api/terms/{self.old_tid}/documents/{did}/share'
            left=legacy('POST',endpoint,{'selected':True}); right=asyncio.run(asgi('POST',endpoint,{'selected':True}))
            self.assertEqual((left[0],right[0]),(200,200))
            left_token=json.loads(left[2])['url'].rsplit('/',1)[1]
            right_token=json.loads(right[2])['url'].rsplit('/',1)[1]
            a=legacy('GET','/public/documents/'+left_token,None)
            b=asyncio.run(asgi('GET','/public/documents/'+right_token,None))
            self.assertEqual((a[0],a[2]),(b[0],b[2]))
            for key in (b'content-type',b'content-disposition',b'cache-control',b'x-content-type-options',b'content-security-policy'):
                self.assertEqual(a[1].get(key),b[1].get(key))
            compare('POST',endpoint,{'selected':False})
            self.assertEqual(legacy('GET','/public/documents/'+left_token,None)[0],404)
            self.assertEqual(asyncio.run(asgi('GET','/public/documents/'+right_token,None))[0],404)
        for root in (self.root,second):
            with closing(core.connect(root)) as db:
                record=trading.row(db,'documents',did)
                trading.safe(root,record['path']).write_bytes(b'changed')
        compare('GET',f'/api/documents/{did}')
