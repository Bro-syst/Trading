"""S1 card visibility when copying registered Telegram notification files."""
import asyncio
import hashlib
import threading
import unittest
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.engine import make_url

import platform_pg_documents as documents
import platform_pg_telegram_files as files
import platform_pg_telegram_roles as roles
import test_telegram_stage3_roles as previous
import test_telegram_stage6_preview as stage6


@unittest.skipUnless(previous.URL, 'requires an explicitly configured synthetic database')
class RegisteredS1(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        url = make_url(previous.URL)
        if url.host not in ('127.0.0.1', 'localhost', '::1') or not url.database or 'synthetic' not in url.database.lower():
            raise RuntimeError('requires a local synthetic database')
        await previous.StageThree.asyncSetUp(self)
        self.addAsyncCleanup(previous.StageThree.asyncTearDown, self)
        self.root, self.key, _ = await stage6.StageSix.setup_data(self)
        self.ns, self.position, self.observation, self.event, self.version, self.attachment = [str(uuid4()) for _ in range(6)]
        content = b'synthetic S1 document'
        for n in range(1, 5):
            (self.root / f'doc{n}.txt').write_bytes(content)
        async with self.sessions.begin() as db:
            await db.execute(text('UPDATE terms SET active=1 WHERE id=1'))
            await db.execute(text("INSERT INTO companies(id,name,inn_status) VALUES (2,'Other','missing')"))
            await db.execute(text("INSERT INTO invoices(id,company_id,message_id,data,created_at) VALUES (1,1,1,'{}','2020-01-01'),(2,1,1,'{}','2020-01-01')"))
            await db.execute(text("INSERT INTO invoice_offers(offer_id,invoice_id,reason) VALUES (1,1,'fixture')"))
            for n, company, invoice in ((1,1,1), (2,1,2), (3,1,1), (4,2,None)):
                await db.execute(text("INSERT INTO documents(id,message_id,company_id,name,path,sha256,status) VALUES (:id,1,:company,:name,:name,:sha,'unverified')"),
                                 {'id': n, 'company': company, 'name': f'doc{n}.txt', 'sha': hashlib.sha256(content).hexdigest()})
                if invoice:
                    await db.execute(text("INSERT INTO document_classification(document_id,classification,invoice_id) VALUES (:id,'invoice',:invoice)"), {'id': n, 'invoice': invoice})
            values = {'ns': self.ns, 'ob': self.observation, 'ev': self.event, 'ver': self.version, 'att': self.attachment, 'pos': self.position}
            await db.execute(text("INSERT INTO s1_source_observation(id,archive_namespace,telegram_chat_id,telegram_message_id) VALUES (CAST(:ob AS uuid),CAST(:ns AS uuid),'-55','1')"), values)
            await db.execute(text("""INSERT INTO s1_source_event(event_id,source_version_id,observation_id,message_id,archive_namespace,update_id,revision,current_state,original_request,original_result,registration_fingerprint)
                VALUES (CAST(:ev AS uuid),CAST(:ver AS uuid),CAST(:ob AS uuid),1,CAST(:ns AS uuid),'1',1,'yes','{}','{}','fixture')"""), values)
            await db.execute(text("INSERT INTO s1_source_attachment(attachment_version_id,attachment_id,source_version_id,name) VALUES (CAST(:att AS uuid),CAST(:ev AS uuid),CAST(:ver AS uuid),'file')"), values)
            await db.execute(text("""INSERT INTO s1_position(installation_namespace,position_id,creation_fingerprint,snapshot,creation_result,confirmation_request,offer_id,term_id,company_id,invoice_id,company_revision)
                VALUES (CAST(:ns AS uuid),CAST(:pos AS uuid),'fixture','{}','{}','{}',1,1,1,1,1)"""), values)
            for n, active in ((1, True), (2, True), (3, False), (4, True)):
                await db.execute(text("""INSERT INTO s1_position_document(installation_namespace,position_id,link_id,document_id,attachment_version_id,active)
                    VALUES (CAST(:ns AS uuid),CAST(:pos AS uuid),CAST(:link AS uuid),:doc,CAST(:att AS uuid),:active)"""),
                    {**values, 'link': str(uuid4()), 'doc': n, 'active': active})

    async def copy(self, document, scope='company', day='2020-01-01', term=1):
        body = {'document_id': document, 'term_id': term, 'offer_date': day, 'document_scope': scope}
        command = str(uuid4())
        async def action(db):
            return await files.save_registered(db, self.root, command, body)
        return await roles.execute(self.sessions, self.key, command, 'copy', body, action, success_status=201)

    async def test_card_and_copy_share_active_links_and_scopes(self):
        async with self.sessions() as db:
            offer = await documents.documents(db, self.root, 1, invoice_id=1, all_company=False, term_id=1)
            company = await documents.documents(db, self.root, 1, invoice_id=1, all_company=True, term_id=1)
        self.assertEqual([d['id'] for d in offer], [1])
        self.assertEqual([d['id'] for d in company], [1, 2])
        for doc, scope, expected in ((1,'offer',201), (2,'offer',404), (2,'company',201),
                                     (3,'offer',404), (3,'company',404), (4,'company',404)):
            with self.subTest(doc=doc, scope=scope):
                self.assertEqual((await self.copy(doc, scope))[0], expected)
        self.assertEqual((await self.copy(1, day='2020-01-02'))[0], 404)
        async with self.sessions.begin() as db:
            await db.execute(text("SET LOCAL trading.position_v3_write = 'on'"))
            await db.execute(text('UPDATE terms SET active=0 WHERE id=1'))
        self.assertEqual((await self.copy(1))[0], 404)

    async def test_link_deactivation_waits_for_snapshot_publication(self):
        entered, release = threading.Event(), threading.Event()
        pid_ready = asyncio.get_running_loop().create_future()
        original = files.incoming._file_data
        def blocked(*args, **kwargs):
            if kwargs.get('copy') is True:
                entered.set()
                if not release.wait(5): raise RuntimeError('test release timeout')
            return original(*args, **kwargs)
        async def deactivate():
            async with self.sessions.begin() as db:
                pid_ready.set_result(await db.scalar(text('SELECT pg_backend_pid()')))
                await db.execute(text('UPDATE s1_position_document SET active=FALSE WHERE document_id=1'))
        with patch.object(files.incoming, '_file_data', side_effect=blocked):
            first = asyncio.create_task(self.copy(1, 'offer'))
            second = None
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 5))
                second = asyncio.create_task(deactivate())
                pid = await asyncio.wait_for(pid_ready, 5)
                async def wait_for_lock():
                    async with self.sessions() as db:
                        while not await db.scalar(text("SELECT wait_event_type='Lock' FROM pg_stat_activity WHERE pid=:pid"), {'pid': pid}):
                            await asyncio.sleep(0.01)
                await asyncio.wait_for(wait_for_lock(), 5)
                self.assertFalse(second.done())
                release.set()
                self.assertEqual((await asyncio.wait_for(first, 5))[0], 201)
                await asyncio.wait_for(second, 5)
            finally:
                release.set()
                await asyncio.gather(first, *( [second] if second else []), return_exceptions=True)
        self.assertEqual((await self.copy(1, 'offer'))[0], 404)

    async def test_legacy_card_keeps_company_wide_visibility(self):
        async with self.sessions.begin() as db:
            await db.execute(text('DELETE FROM s1_position_document'))
            await db.execute(text('DELETE FROM s1_position'))
        async with self.sessions() as db:
            company = await documents.documents(db, self.root, 1, invoice_id=1, all_company=True, term_id=1)
        self.assertEqual([d['id'] for d in company], [1, 2, 3])
        self.assertEqual((await self.copy(3, 'offer'))[0], 201)
