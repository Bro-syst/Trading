"""Actual process death after remote commit, with durable synthetic server."""
import json
import os
from pathlib import Path
from contextlib import closing
import sqlite3
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest

from local_analysis.store import LocalStore
from local_analysis.submission import AgentTarget, StepJournal, canonical


class ProcessRecovery(unittest.TestCase):
    def test_killed_after_remote_commit_reconciles_without_duplicate(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            server = root / "server.sqlite"
            with closing(sqlite3.connect(server)) as db, db:
                db.execute("CREATE TABLE operations (key TEXT PRIMARY KEY, body BLOB, result TEXT)")
            archive = SimpleNamespace(root=root / "archive", namespace="synthetic")
            store = LocalStore(root / "local.sqlite", archive)

            def transport(mode, body, key):
                data = json.loads(body)
                if data["command"] == "capabilities":
                    return 200, canonical({"schema_version": 3, "instance_ref": "target",
                                           "commands": [{"command": "position-confirm", "versions": [3]}]})
                with closing(sqlite3.connect(server)) as db, db:
                    row = db.execute("SELECT body,result FROM operations WHERE key=?", (data["payload"]["idempotency_key"],)).fetchone()
                if row is None:
                    return 200, canonical({"found": False})
                import hashlib
                return 200, canonical({"found": True, "payload_hash": hashlib.sha256(row[0]).hexdigest(),
                                       "result": json.loads(row[1])})

            target = AgentTarget("https://test.invalid", "target", "a" * 48, transport=transport)
            journal = StepJournal(store)
            step = journal.prepare("submission", "position", "position", target, "position-confirm", {"schema_version": 3})
            script = r"""
import json, os, sqlite3, sys
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from local_analysis.store import LocalStore
from local_analysis.submission import AgentTarget, StepJournal, canonical
root = Path(sys.argv[1])
store = LocalStore(root / 'local.sqlite', SimpleNamespace(root=root / 'archive', namespace='synthetic'))
def transport(mode, body, key):
    if mode == 'query':
        return 200, canonical({'schema_version': 3, 'instance_ref': 'target',
                               'commands': [{'command':'position-confirm','versions':[3]}]})
    with closing(sqlite3.connect(root / 'server.sqlite')) as db, db:
        db.execute('INSERT INTO operations VALUES (?,?,?)', (key,body,json.dumps({'saved':True})))
    os._exit(73)
target = AgentTarget('https://test.invalid', 'target', 'a' * 48, transport=transport)
StepJournal(store).send(sys.argv[2], target, lambda value: True)
"""
            process = subprocess.run([sys.executable, "-c", script, str(root), step.id], check=False)
            self.assertEqual(process.returncode, 73)
            self.assertEqual(journal.load(step.id).state, "sending")
            journal.interrupted()
            self.assertEqual(journal.load(step.id).state, "unknown")
            self.assertEqual(journal.reconcile(step.id, target, lambda value: value == {"saved": True}).state, "confirmed")
            with closing(sqlite3.connect(server)) as db, db:
                self.assertEqual(db.execute("SELECT count(*) FROM operations").fetchone()[0], 1)
