"""Isolated WhatsApp analysis journal with opaque string source keys."""
import os
import importlib.util
from pathlib import Path
import sqlite3

_binding_spec = importlib.util.spec_from_file_location('_waha_archive_binding', Path(__file__).with_name('waha_binding.py'))
_binding_module = importlib.util.module_from_spec(_binding_spec)
_binding_spec.loader.exec_module(_binding_module)
read_binding = _binding_module.read_binding

_spec = importlib.util.spec_from_file_location('_waha_telegram_analysis', Path(__file__).with_name('analysis.py'))
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)
TelegramLedger = _module.Ledger


class Ledger(TelegramLedger):
    def __init__(self, path, archive, namespace, session):
        root = Path(archive).expanduser().resolve()
        self.path = Path(path).expanduser().resolve()
        if self.path == root or root in self.path.parents:
            raise ValueError('journal must be outside archive')
        if not namespace or not session:
            raise ValueError('namespace and session required')
        binding = read_binding(root, session=session)
        if binding['namespace'] != str(namespace):
            raise ValueError('journal namespace does not match archive')
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if not self.path.exists():
            try:
                fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                pass
            else:
                os.close(fd)
        self.db = sqlite3.connect(str(self.path), timeout=15, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        try:
            tables = {r[0] for r in self.db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
            if tables and 'archive_binding' not in tables:
                raise ValueError('refusing an existing unbound database')
            self.db.executescript('''
            CREATE TABLE IF NOT EXISTS archive_binding (singleton INTEGER PRIMARY KEY CHECK(singleton=1),
              archive TEXT NOT NULL, namespace TEXT NOT NULL, session TEXT NOT NULL, source TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS decisions (
              chat_id TEXT NOT NULL, message_id TEXT NOT NULL, status TEXT NOT NULL,
              fingerprint TEXT NOT NULL, note TEXT NOT NULL, actor TEXT NOT NULL, at TEXT NOT NULL,
              PRIMARY KEY(chat_id,message_id));
            CREATE TABLE IF NOT EXISTS claims (
              chat_id TEXT NOT NULL, message_id TEXT NOT NULL, token TEXT NOT NULL,
              owner TEXT NOT NULL, fingerprint TEXT NOT NULL, expires REAL NOT NULL,
              PRIMARY KEY(chat_id,message_id));
            CREATE TABLE IF NOT EXISTS history (
              id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id TEXT NOT NULL, message_id TEXT NOT NULL,
              action TEXT NOT NULL, fingerprint TEXT NOT NULL, note TEXT NOT NULL, actor TEXT NOT NULL, at TEXT NOT NULL);
            ''')
            self.db.execute('BEGIN IMMEDIATE')
            row = self.db.execute('SELECT archive,namespace,session,source FROM archive_binding WHERE singleton=1').fetchone()
            binding = (str(root), str(namespace), session, 'whatsapp')
            if row is None:
                # Never adopt an existing, unbound journal containing data.
                for table in ('claims', 'decisions', 'history'):
                    if self.db.execute(f'SELECT 1 FROM {table} LIMIT 1').fetchone():
                        raise ValueError('unbound journal is not empty')
                self.db.execute('INSERT INTO archive_binding VALUES (1,?,?,?,?)', binding)
            elif tuple(row) != binding:
                raise ValueError('journal belongs to another archive')
            self.db.execute('COMMIT')
        except Exception:
            if self.db.in_transaction: self.db.execute('ROLLBACK')
            self.db.close()
            raise

    def claim(self, key, fingerprint, owner, lease_seconds=900, members=None):
        keys = members if members is not None else [key]
        if any(len(k) != 2 or any(not isinstance(v, str) or not v for v in k) for k in keys) or key not in keys:
            raise ValueError('expected nonempty opaque string keys')
        return super().claim(key, fingerprint, owner, lease_seconds, keys)

    def claim_status(self, members):
        if not members:
            raise ValueError('empty component')
        try:
            self.db.execute('BEGIN')
            now = self.now().timestamp()
            active = any(self.db.execute('SELECT 1 FROM claims WHERE chat_id=? AND message_id=? AND expires>?',
                                         (*member, now)).fetchone() for member in members)
            self.db.execute('COMMIT')
            return 'active' if active else 'none'
        except sqlite3.Error:
            if self.db.in_transaction:
                self.db.execute('ROLLBACK')
            return 'unknown'
