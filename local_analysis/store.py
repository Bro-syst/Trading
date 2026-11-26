"""Transactional private state; no business data or collector originals are modified."""
import hashlib
import json
import os
import sqlite3
import uuid
from contextlib import contextmanager
from pathlib import Path

class Fault(Exception):
    def __init__(self, status, code, fields=None):
        self.status, self.code, self.fields = status, code, fields

class ClosingConnection(sqlite3.Connection):
    def __exit__(self, exc_type, exc, traceback):
        try: return super().__exit__(exc_type, exc, traceback)
        finally: self.close()

_NO_EXPECTED = object()

class LocalStore:
    def __init__(self, path, archive):
        requested = Path(path).expanduser()
        if requested.is_symlink(): raise ValueError('state must not be a symlink')
        self.path = requested.resolve()
        if self.path == archive.root or archive.root in self.path.parents: raise ValueError('state must be outside archive')
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not self.path.exists():
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600); os.close(fd)
        self.archive = archive
        with self.connect() as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY,chat_id TEXT NOT NULL,revision TEXT NOT NULL,state TEXT NOT NULL,data TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS membership(task_id TEXT NOT NULL,message_id TEXT NOT NULL,version_id TEXT NOT NULL,source_hash TEXT NOT NULL,PRIMARY KEY(task_id,version_id));
            CREATE INDEX IF NOT EXISTS membership_message ON membership(message_id);
            CREATE TABLE IF NOT EXISTS drafts(task_id TEXT NOT NULL,id TEXT NOT NULL,data TEXT NOT NULL,PRIMARY KEY(task_id,id));
            CREATE TABLE IF NOT EXISTS questions(task_id TEXT NOT NULL,id TEXT NOT NULL,data TEXT NOT NULL,PRIMARY KEY(task_id,id));
            CREATE TABLE IF NOT EXISTS question_checks(task_id TEXT NOT NULL,id TEXT NOT NULL,position_id TEXT NOT NULL,check_code TEXT NOT NULL,PRIMARY KEY(task_id,id),UNIQUE(task_id,position_id,check_code));
            CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY AUTOINCREMENT,task_id TEXT,kind TEXT NOT NULL,data TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS position_candidates(task_id TEXT NOT NULL,position_id TEXT NOT NULL,data TEXT NOT NULL,PRIMARY KEY(task_id,position_id));
            CREATE TABLE IF NOT EXISTS links(task_id TEXT NOT NULL,id TEXT NOT NULL,data TEXT NOT NULL,PRIMARY KEY(task_id,id));
            CREATE TABLE IF NOT EXISTS link_events(id INTEGER PRIMARY KEY AUTOINCREMENT,task_id TEXT NOT NULL,data TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS company_resolutions(task_id TEXT NOT NULL,position_id TEXT NOT NULL,instance_ref TEXT NOT NULL,identity TEXT NOT NULL,data TEXT NOT NULL,PRIMARY KEY(task_id,position_id));
            CREATE TABLE IF NOT EXISTS file_uses(task_id TEXT NOT NULL,position_id TEXT NOT NULL,file_version_id TEXT NOT NULL,human_review TEXT NOT NULL,attachment TEXT NOT NULL,PRIMARY KEY(task_id,position_id,file_version_id));
            CREATE TABLE IF NOT EXISTS previews(id TEXT PRIMARY KEY,task_id TEXT NOT NULL,revision TEXT NOT NULL,hash TEXT NOT NULL,data TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS decisions(id TEXT PRIMARY KEY,task_id TEXT NOT NULL,position_id TEXT NOT NULL,subject_key TEXT NOT NULL,data TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS decisions_subject ON decisions(task_id,position_id,subject_key);
            CREATE TABLE IF NOT EXISTS mappings(chat_id TEXT PRIMARY KEY,data TEXT NOT NULL,scope TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS mapping_events(id INTEGER PRIMARY KEY AUTOINCREMENT,data TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS claim_checks(task_id TEXT PRIMARY KEY,state TEXT NOT NULL,data TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS dialogue(id TEXT PRIMARY KEY,task_id TEXT NOT NULL,data TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY,task_id TEXT NOT NULL,data TEXT NOT NULL,context TEXT NOT NULL,snapshot TEXT NOT NULL,ocr_documents TEXT NOT NULL,applied_revision TEXT);
            CREATE TABLE IF NOT EXISTS marks(version_id TEXT PRIMARY KEY,viewed INTEGER NOT NULL DEFAULT 0,mark TEXT);
            CREATE TABLE IF NOT EXISTS source_order_events(id INTEGER PRIMARY KEY AUTOINCREMENT,chat_id TEXT NOT NULL,message_id TEXT NOT NULL,fingerprint TEXT NOT NULL,version_id TEXT NOT NULL,reason TEXT NOT NULL,at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS operations(key TEXT PRIMARY KEY,fingerprint TEXT NOT NULL,status INTEGER NOT NULL,response TEXT NOT NULL);
            ''')
            # Legacy local state lacks source integrity and is treated as stale;
            # do not synthesize hashes or question check bases during migration.
            if 'source_hash' not in {r['name'] for r in db.execute('PRAGMA table_info(membership)')}:
                db.execute("ALTER TABLE membership ADD COLUMN source_hash TEXT NOT NULL DEFAULT ''")
            old = db.execute("SELECT value FROM metadata WHERE key='archive'").fetchone()
            identity = json.dumps([str(archive.root),str(archive.namespace)])
            if old and old[0] != identity: raise ValueError('state belongs to another archive')
            binding = db.execute("SELECT value FROM metadata WHERE key='source_binding'").fetchone()
            platform = getattr(archive, 'source', 'telegram')
            if platform == 'whatsapp':
                expected = json.dumps(['whatsapp', archive.session])
                if binding and binding[0] != expected or old and not binding:
                    raise ValueError('state belongs to another source')
                db.execute("INSERT OR IGNORE INTO metadata VALUES ('source_binding',?)", (expected,))
            elif binding:
                raise ValueError('state belongs to another source')
            db.execute("INSERT OR IGNORE INTO metadata VALUES ('archive',?)", (identity,))
        archive.order_resolver = self.resolve_order

    def resolve_order(self, chat, message, fingerprint):
        with self.connect() as db:
            row = db.execute('SELECT fingerprint,version_id FROM source_order_events WHERE chat_id=? AND message_id=? ORDER BY id DESC LIMIT 1', (chat, message)).fetchone()
            return row['version_id'] if row and row['fingerprint'] == fingerprint else None

    def connect(self):
        db = sqlite3.connect(self.path, timeout=15, isolation_level=None, factory=ClosingConnection)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        return db

    @contextmanager
    def transaction(self):
        db = self.connect()
        try:
            db.execute('BEGIN IMMEDIATE')
            yield db
            db.commit()
        except BaseException:
            db.rollback(); raise
        finally: db.close()

    @staticmethod
    def revision(): return str(uuid.uuid4())
    @staticmethod
    def encode(value): return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)

    def mutate(self, key, method, path, body, action):
        if not key or len(key) > 200: raise Fault(400, 'invalid_input')
        digest = hashlib.sha256(self.encode({'method':method,'path':path,'query':[],'body':{'present':True,'value':body}}).encode()).hexdigest()
        with self.transaction() as db:
            row = db.execute('SELECT * FROM operations WHERE key=?', (key,)).fetchone()
            if row:
                if row['fingerprint'] != digest: raise Fault(409, 'idempotency_conflict')
                return row['status'], json.loads(row['response'])
            db.execute('SAVEPOINT operation')
            try:
                status, result = action(db)
                db.execute('RELEASE operation')
            except Fault as e:
                db.execute('ROLLBACK TO operation')
                db.execute('RELEASE operation')
                status, result = e.status, {'code':e.code,'request_id':str(uuid.uuid4()),'fields':e.fields}
            db.execute('INSERT INTO operations VALUES (?,?,?,?)', (key,digest,status,self.encode(result)))
            return status, result

    def task(self, db, task_id, expected=_NO_EXPECTED):
        row = db.execute('SELECT * FROM tasks WHERE id=?', (task_id,)).fetchone()
        if not row: raise Fault(404, 'not_found')
        obj = json.loads(row['data'])
        if expected is not _NO_EXPECTED:
            if not isinstance(expected,str) or not expected: raise Fault(422,'invalid_input')
            if obj['revision'] != expected: raise Fault(409,'stale_revision')
        return obj

    def save_task(self, db, task):
        db.execute('UPDATE tasks SET revision=?,state=?,data=? WHERE id=?', (task['revision'],task['state'],self.encode(task),task['id']))

    def validate_selection(self, db, chat, versions, files, exclude=None):
        if not versions or not all(isinstance(x,str) for x in versions+files) or len(set(versions)) != len(versions) or len(set(files)) != len(files) or len(files)>20: raise Fault(422,'invalid_input')
        try: index = self.archive.index()
        except Exception: raise Fault(503,'archive_unavailable')
        selected = []
        for vid in versions:
            v = index.get(vid)
            if not v or v['chat_id'] != chat: raise Fault(422,'invalid_input')
            if not v['current']: raise Fault(409,'snapshot_changed')
            selected.append(v)
        allowed = {v['file']['version_id'] for v in selected if v.get('file') and v['file']['received'] == 'saved'}
        if not set(files) <= allowed: raise Fault(422,'invalid_input')
        ids = [v['message_id'] for v in selected]
        conflicts = set()
        for mid in ids:
            for row in db.execute("SELECT t.id FROM membership m JOIN tasks t ON t.id=m.task_id WHERE m.message_id=? AND t.state NOT IN ('deferred','completed')",(mid,)):
                if row['id'] != exclude: conflicts.add(row['id'])
        if conflicts: raise Fault(409,'overlap',{'conflicting_task_ids':sorted(conflicts)})
        return selected
