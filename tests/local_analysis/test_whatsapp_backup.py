import json
import tempfile
import unittest
import uuid
from pathlib import Path
from local_analysis.backup import backup, restore, acknowledge
from local_analysis.store import LocalStore
from local_analysis.whatsapp_source import WhatsAppSource
from local_analysis.whatsapp_claims import ledger_factory

class BackupTest(unittest.TestCase):
    def test_detached_restore_preserves_binding_and_isolates_journal(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); archive=root/'archive'; (archive/'_события').mkdir(parents=True)
            namespace=str(uuid.uuid4()); session='s'
            (archive/'_waha_archive.json').write_text(json.dumps({'source':'whatsapp','namespace':namespace,'session':session,'timezone':'Europe/Podgorica'}))
            source=WhatsAppSource(archive,namespace,session); store=LocalStore(root/'state.sqlite',source)
            ledger=ledger_factory(root/'ledger.sqlite',archive,namespace,session); ledger.close()
            backup(archive,store.path,root/'ledger.sqlite',root/'backup')
            restore(root/'backup',root/'restored')
            restored=root/'restored'; source2=WhatsAppSource(restored/'archive',namespace,session)
            LocalStore(restored/'state.sqlite',source2)
            ledger2=ledger_factory(restored/'ledger.sqlite',restored/'archive',namespace,session); ledger2.close()
            self.assertEqual(acknowledge(restored/'state.sqlite')['reconciliation'],'acknowledged')
            # The archived copy still points at the original archive, never the restored path.
            ledger1=ledger_factory(root/'ledger.sqlite',archive,namespace,session); ledger1.close()

    def test_rejects_archive_marker_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); archive=root/'archive'; (archive/'_события').mkdir(parents=True)
            namespace=str(uuid.uuid4()); marker=archive/'_waha_archive.json'
            marker.write_text(json.dumps({'source':'whatsapp','namespace':namespace,'session':'s','timezone':'Europe/Podgorica'}))
            source=WhatsAppSource(archive,namespace,'s'); store=LocalStore(root/'state.sqlite',source)
            ledger=ledger_factory(root/'ledger.sqlite',archive,namespace,'s'); ledger.close()
            marker.write_text(json.dumps({'source':'whatsapp','namespace':str(uuid.uuid4()),'session':'s','timezone':'Europe/Podgorica'}))
            with self.assertRaises(ValueError): backup(archive,store.path,root/'ledger.sqlite',root/'backup')

    def test_rejects_journal_bound_to_another_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); archive=root/'archive'; (archive/'_события').mkdir(parents=True)
            namespace=str(uuid.uuid4()); session='s'
            (archive/'_waha_archive.json').write_text(json.dumps({'source':'whatsapp','namespace':namespace,'session':session,'timezone':'Europe/Podgorica'}))
            source=WhatsAppSource(archive,namespace,session); store=LocalStore(root/'state.sqlite',source)
            ledger=ledger_factory(root/'ledger.sqlite',archive,namespace,session); ledger.close()
            import sqlite3
            from contextlib import closing
            with closing(sqlite3.connect(root/'ledger.sqlite')) as db, db:
                db.execute("UPDATE archive_binding SET session='other'")
            with self.assertRaises(ValueError): backup(archive,store.path,root/'ledger.sqlite',root/'backup')

if __name__=='__main__': unittest.main()
