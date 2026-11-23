"""Collector ledger claims for short local commits, never held across model calls.

The ledger and archive do not share a transaction with local state. A durable
pending marker makes the required postcheck recoverable after a crash.
"""
import importlib.util
import base64
import hashlib
import hmac
import secrets
import sqlite3
import json
import time
from pathlib import Path
from zoneinfo import ZoneInfo
from .archive import ArchiveUnavailable
from .store import Fault

_collector_path = Path(__file__).resolve().parent.parent / 'telegram-collector' / 'analysis.py'
_spec = importlib.util.spec_from_file_location('_trading_collector_analysis', _collector_path)
_collector = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_collector)


def archive_snapshot(archive, zone):
    """The collector's snapshot of every root; manual and collected messages never share a context."""
    records, warnings = {}, []
    for root in archive.roots():
        part, notes = _collector.snapshot(root, zone)
        if records.keys() & part.keys():
            raise ValueError('duplicate message key')
        records.update(part)
        warnings.extend(notes)
    return records, warnings

class ClaimCoordinator:
    def __init__(self, store, ledger_path, *, zone='Europe/Podgorica'):
        self.store=store
        self.archive=store.archive
        self.ledger_path=Path(ledger_path).expanduser().resolve()
        if self.archive.root in self.ledger_path.parents or self.ledger_path==self.store.path:
            raise ValueError('collector ledger must be separate from archive and local state')
        self.zone=ZoneInfo(zone)
        self._preview_key=secrets.token_bytes(32)

    def preview(self, task_id, source_id, cursor=None, limit=50):
        """Read a component without creating or claiming a collector ledger."""
        if not self.ledger_path.is_file() or self.ledger_path.is_symlink():
            raise Fault(503,'archive_unavailable')
        try:
            db = sqlite3.connect(self.ledger_path.as_uri() + '?mode=ro', uri=True)
            try:
                names={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if not {'claims','history'} <= names: raise ValueError('invalid ledger')
            finally: db.close()
        except (sqlite3.Error, OSError, ValueError) as exc:
            raise Fault(503,'archive_unavailable') from exc
        with self.store.connect() as db:
            task=self.store.task(db,task_id)
            source_hashes={row['version_id']:row['source_hash'] for row in db.execute('SELECT version_id,source_hash FROM membership WHERE task_id=?',(task_id,))}
        if source_id not in task['message_versions']: raise Fault(404,'not_found')
        try:
            index=self.archive.index()
            version=index.get(source_id)
            if not version or not version['current'] or source_hashes.get(source_id)!=version['sha256']: raise Fault(409,'snapshot_changed')
            records,warnings=archive_snapshot(self.archive,self.zone)
            if warnings: raise Fault(503,'archive_unavailable')
            key=(int(version['telegram_chat_id']),version['telegram_message_id'])
            record=records.get(key)
            if not record: raise Fault(409,'snapshot_changed')
            fingerprint=record['fingerprint']
            by_key={(int(v['telegram_chat_id']),v['telegram_message_id']):v for v in index.values() if v['current']}
            members=[]
            for member in record['context_members']:
                v=by_key.get(tuple(member))
                if not v or tuple(member) not in records: raise Fault(409,'snapshot_changed')
                members.append({'chat_id':v['chat_id'],'message_id':v['message_id'],'source_version_id':v['id'],'selected':v['id'] in task['message_versions']})
            problems=[]
            for problem in record['problems']:
                member=tuple(problem['message']); v=by_key.get(member)
                if not v: raise Fault(503,'archive_unavailable')
                kind=problem.get('type'); kind=kind if kind in ('missing_parent','unknown_parent','attachment') else 'other'
                parent=problem.get('parent') if kind=='missing_parent' else None
                update=problem.get('update_id') if kind=='attachment' else None
                problem_version=next((x['id'] for x in index.values() if x['update_id']==update),None) if update is not None else v['id']
                state=problem.get('state') if kind=='attachment' else None
                if state not in ('pending','missing','error','unavailable','corrupt','unsupported','unknown',None): state='unknown'
                problems.append({'type':kind,'member_chat_id':v['chat_id'],'member_message_id':v['message_id'],
                    'source_version_id':problem_version,'parent_telegram_chat_id':str(parent[0]) if parent else None,
                    'parent_telegram_message_id':str(parent[1]) if parent else None,
                    'attachment_update_id':str(update) if update is not None else None,'attachment_state':state})
            # A changed archive cannot be safely joined to the first read.
            reread,warnings=archive_snapshot(self.archive,self.zone)
            if warnings or not reread.get(key): raise Fault(503,'archive_unavailable')
            if reread[key]['fingerprint']!=fingerprint: raise Fault(409,'snapshot_changed')
            refreshed=self.archive.index()
            if any(not refreshed.get(v['id'], {}).get('current') for v in (by_key[tuple(member)] for member in record['context_members'])):
                raise Fault(409,'snapshot_changed')
            with self.store.connect() as db:
                if self.store.task(db,task_id)['revision']!=task['revision']: raise Fault(409,'snapshot_changed')
        except Fault: raise
        except Exception as exc: raise Fault(503,'archive_unavailable') from exc
        offset=0
        if cursor:
            try:
                raw=base64.urlsafe_b64decode(cursor.encode()); payload,signature=raw[:-32],raw[-32:]
                if not hmac.compare_digest(signature,hmac.digest(self._preview_key,payload,'sha256')): raise ValueError()
                obj=json.loads(payload)
                if obj[:3]!=[task_id,source_id,task['revision']] or obj[3]!=fingerprint: raise Fault(409,'snapshot_changed')
                offset=obj[4]
                if type(offset) is not int or not 0<offset<len(members): raise ValueError()
            except Fault: raise
            except Exception as exc: raise Fault(422,'invalid_input') from exc
        next_offset=offset+limit
        next_cursor=None
        if next_offset<len(members):
            payload=json.dumps([task_id,source_id,task['revision'],fingerprint,next_offset],separators=(',',':')).encode()
            next_cursor=base64.urlsafe_b64encode(payload+hmac.digest(self._preview_key,payload,'sha256')).decode()
        return {'schema_version':3,'task_id':task_id,'task_revision':task['revision'],'source_version_id':source_id,
                'component_fingerprint':fingerprint,'members':members[offset:next_offset], 'problems':problems,'next_cursor':next_cursor}

    def _composition(self, task):
        index=self.archive.index()
        try:
            records,warnings=archive_snapshot(self.archive,self.zone)
        except Exception as exc:
            raise Fault(503,'archive_unavailable') from exc
        if warnings: raise Fault(503,'archive_unavailable')
        components={}
        for vid in task['message_versions']:
            version=index.get(vid)
            if not version or not version['current']: raise Fault(409,'snapshot_changed')
            key=(int(version['telegram_chat_id']),version['telegram_message_id'])
            record=records.get(key)
            if not record: raise Fault(503,'archive_unavailable')
            if record['problems']: raise Fault(422,'blocked')
            members=tuple(tuple(x) for x in record['context_members'])
            current_keys={(int(v['telegram_chat_id']), v['telegram_message_id']) for v in index.values() if v['current']}
            if any(member not in current_keys for member in members): raise Fault(409,'snapshot_changed')
            component=(members,record['fingerprint'])
            if members in components and components[members]!=component: raise Fault(409,'snapshot_changed')
            components[members]=component
        if not components: raise Fault(422,'invalid_input')
        return sorted(components.values(),key=lambda c:c[0])

    def _capture(self, db, task):
        index=self.archive.index()
        source_hashes={r['version_id']:r['source_hash'] for r in db.execute('SELECT version_id,source_hash FROM membership WHERE task_id=?',(task['id'],))}
        for vid in task['message_versions']:
            v=index.get(vid)
            if not v or not v['current'] or source_hashes.get(vid)!=v['sha256']: raise Fault(409,'snapshot_changed')
        for fid in task['file_versions']:
            if not any(v['id'] in task['message_versions'] and v.get('file') and v['file']['version_id']==fid and v['file']['received']=='saved' for v in index.values()): raise Fault(409,'snapshot_changed')
        return self._composition(task)

    def recheck(self, task_id):
        """Resolve a previously committed pending postcheck; never starts work."""
        with self.store.transaction() as db:
            task=self.store.task(db,task_id)
            row=db.execute('SELECT state,data FROM claim_checks WHERE task_id=?',(task_id,)).fetchone()
            if not row: return 'unverified'
            saved=json.loads(row['data'])
            if row['state']=='release_unknown':
                ledger=_collector.Ledger(self.ledger_path)
                try:
                    active=any(ledger.db.execute('SELECT 1 FROM claims WHERE chat_id=? AND message_id=? AND expires>?',(*member,time.time())).fetchone() for component in saved['components'] for member in component['members'])
                finally: ledger.close()
                if active: return 'unknown'
            if task['revision']!=saved['task_revision']:
                state='stale'
            else:
                try:
                    current=self._capture(db,task)
                    expected=[(tuple(tuple(k) for k in c['members']),c['fingerprint']) for c in saved['components']]
                    state='current' if current==expected else 'stale'
                except (ArchiveUnavailable,Fault) as exc:
                    state='stale' if isinstance(exc,Fault) and exc.code=='snapshot_changed' else 'unknown'
            db.execute('UPDATE claim_checks SET state=? WHERE task_id=?',(state,task_id))
            return state

    def capture(self, task_id, expected_revision):
        """Capture immutable component identities before a long-running analysis."""
        with self.store.connect() as db:
            task=self.store.task(db,task_id,expected_revision)
            components=self._capture(db,task)
            return {'task_revision':task['revision'],'components':[{'members':[list(k) for k in members],'fingerprint':fp} for members,fp in components]}

    def apply(self, task_id, expected_revision, expected_snapshot, callback):
        """Run callback(db, task) after whole-component claims and CAS.

        Returns (callback_result, postcheck_state). callback must make only local
        changes inside the supplied transaction; it must not perform network I/O.
        """
        with self.store.connect() as db:
            task=self.store.task(db,task_id,expected_revision)
            prior=db.execute('SELECT state FROM claim_checks WHERE task_id=?',(task_id,)).fetchone()
        if prior and prior['state'] in ('pending','unknown','release_unknown') and self.recheck(task_id)!='current': raise Fault(409,'snapshot_changed')
        with self.store.connect() as db:
            task=self.store.task(db,task_id,expected_revision)
            components=self._capture(db,task)
            observed={'task_revision':task['revision'],'components':[{'members':[list(k) for k in members],'fingerprint':fp} for members,fp in components]}
            if observed!=expected_snapshot: raise Fault(409,'snapshot_changed')
        ledger=_collector.Ledger(self.ledger_path)
        acquired=[]
        release_failed=False
        try:
            for members,fingerprint in components:
                try: token=ledger.claim(members[0],fingerprint,'local-analysis',members=list(members))
                except ValueError as exc: raise Fault(423,'busy') from exc
                acquired.append((members[0],token))
            with self.store.transaction() as db:
                task=self.store.task(db,task_id,expected_revision)
                if self._capture(db,task)!=components: raise Fault(409,'snapshot_changed')
                result=callback(db,task)
                # Callback may advance task revision; capture its committed value.
                revised=self.store.task(db,task_id)
                if self._capture(db,revised)!=components: raise Fault(409,'snapshot_changed')
                data={'task_revision':revised['revision'],'zone':self.zone.key,'components':[{'members':[list(k) for k in members],'fingerprint':fp} for members,fp in components]}
                db.execute("INSERT INTO claim_checks VALUES (?,?,?) ON CONFLICT(task_id) DO UPDATE SET state=excluded.state,data=excluded.data",(task_id,'pending',self.store.encode(data)))
            postcheck=self.recheck(task_id)
        finally:
            for key,token in reversed(acquired):
                try: ledger.release(key,token)
                except Exception: release_failed=True
            ledger.close()
            if release_failed:
                with self.store.transaction() as db:
                    db.execute("UPDATE claim_checks SET state='release_unknown' WHERE task_id=?",(task_id,))
        return result, 'unknown' if release_failed else postcheck
