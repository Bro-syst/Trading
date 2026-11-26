"""Short WhatsApp component claims and durable local postchecks.

No network call belongs inside the claim. A caller captures before a long task,
then revalidates under the claim before committing its local result.
"""
import base64
import hashlib
import hmac
import json
import secrets
from pathlib import Path
from .archive import ArchiveUnavailable
from .store import Fault


class WhatsAppClaimCoordinator:
    def __init__(self, store, source, ledger_path, ledger_factory):
        self.store, self.source = store, source
        self.ledger_path = Path(ledger_path).expanduser().resolve()
        if self.ledger_path == source.root or source.root in self.ledger_path.parents or self.ledger_path == store.path:
            raise ValueError('ledger must be separate from archive and local state')
        self.ledger_factory = ledger_factory
        self._preview_key = secrets.token_bytes(32)

    def _ledger(self):
        return self.ledger_factory(self.ledger_path, self.source.root, self.source.namespace, self.source.session)

    def preview(self, task_id, source_id, cursor=None, limit=50):
        if not self.ledger_path.is_file() or self.ledger_path.is_symlink(): raise Fault(503, 'archive_unavailable')
        with self.store.connect() as db:
            task = self.store.task(db, task_id)
            hashes = {r['version_id']:r['source_hash'] for r in db.execute('SELECT version_id,source_hash FROM membership WHERE task_id=?',(task_id,))}
        if source_id not in task['message_versions']: raise Fault(404, 'not_found')
        try:
            index = self.source.index(); selected = index.get(source_id)
            if not selected or not selected['current'] or selected['sha256'] != hashes.get(source_id): raise Fault(409, 'snapshot_changed')
            context = self.source.context(source_id)
            by_message = {v['message_id']:v for v in index.values() if v['current']}
            members = []
            for mid in context['message_ids']:
                v = by_message.get(mid)
                if not v: raise Fault(409, 'snapshot_changed')
                members.append({'chat_id':v['chat_id'],'message_id':mid,'source_version_id':v['id'],'selected':v['id'] in task['message_versions']})
            if self.source.context(source_id) != context: raise Fault(409, 'snapshot_changed')
            with self.store.connect() as db:
                if self.store.task(db,task_id)['revision'] != task['revision']: raise Fault(409, 'snapshot_changed')
        except Fault: raise
        except ArchiveUnavailable as exc: raise Fault(503, 'archive_unavailable') from exc
        except (ValueError, OSError) as exc: raise Fault(409, 'snapshot_changed') from exc
        offset=0
        if cursor:
            try:
                raw=base64.urlsafe_b64decode(cursor.encode()); payload, signature=raw[:-32],raw[-32:]
                if not hmac.compare_digest(signature,hmac.digest(self._preview_key,payload,'sha256')): raise ValueError()
                value=json.loads(payload)
                if value[:4] != [task_id, source_id, task['revision'], context['fingerprint']]: raise Fault(409, 'snapshot_changed')
                offset=value[4]
                if type(offset) is not int or not 0 < offset < len(members): raise ValueError()
            except Fault: raise
            except Exception as exc: raise Fault(422, 'invalid_input') from exc
        next_cursor = None
        if offset+limit < len(members):
            payload=json.dumps([task_id,source_id,task['revision'],context['fingerprint'],offset+limit],separators=(',',':')).encode()
            next_cursor=base64.urlsafe_b64encode(payload+hmac.digest(self._preview_key,payload,'sha256')).decode()
        return {'schema_version':2,'source':'whatsapp','task_id':task_id,'task_revision':task['revision'],
                'source_version_id':source_id,'component_fingerprint':context['fingerprint'],
                'members':members[offset:offset+limit], 'problems':context['problems'],'next_cursor':next_cursor}

    def _capture(self, db, task):
        try:
            versions = {v['version_id']: v for v in self.source.versions()}
            hashes = {r['version_id']: r['source_hash'] for r in db.execute('SELECT version_id,source_hash FROM membership WHERE task_id=?', (task['id'],))}
            components = {}
            for vid in task['message_versions']:
                v = versions.get(vid)
                if not v or not v['current'] or v['chat_id'] != task['chat_id'] or hashes.get(vid) != v['source_hash']:
                    raise Fault(409, 'snapshot_changed')
                context = self.source.context(vid)
                if context['problems']: raise Fault(422, 'blocked')
                members = tuple(tuple(member) for member in context['members'])
                if not members: raise Fault(422, 'blocked')
                entry = (members, context['fingerprint'])
                if members in components and components[members] != entry: raise Fault(409, 'snapshot_changed')
                components[members] = entry
            if not components: raise Fault(422, 'invalid_input')
            allowed = {a['file_version_id'] for vid in task['message_versions'] for a in versions[vid]['attachments'] if a['state'] == 'saved'}
            if not set(task['file_versions']) <= allowed: raise Fault(409, 'snapshot_changed')
            # Context is read independently for each selected source; repeat the
            # archive read before allowing it to become a committed snapshot.
            refreshed = {v['version_id']: v for v in self.source.versions()}
            if any(refreshed.get(vid) != versions[vid] for vid in task['message_versions']):
                raise Fault(409, 'snapshot_changed')
            for vid in task['message_versions']:
                context = self.source.context(vid)
                members = tuple(tuple(member) for member in context['members'])
                if context['problems'] or components.get(members) != (members, context['fingerprint']):
                    raise Fault(409, 'snapshot_changed')
            return sorted(components.values(), key=lambda c: c[0])
        except Fault: raise
        except ArchiveUnavailable as exc: raise Fault(503, 'archive_unavailable') from exc
        except (ValueError, OSError) as exc: raise Fault(409, 'snapshot_changed') from exc

    @staticmethod
    def _snapshot(task, components):
        return {'task_revision': task['revision'], 'components': [
            {'members': [list(member) for member in members], 'fingerprint': fingerprint}
            for members, fingerprint in components]}

    def capture(self, task_id, expected_revision):
        with self.store.connect() as db:
            task = self.store.task(db, task_id, expected_revision)
            return self._snapshot(task, self._capture(db, task))

    def recheck(self, task_id):
        with self.store.transaction() as db:
            task = self.store.task(db, task_id)
            row = db.execute('SELECT state,data FROM claim_checks WHERE task_id=?', (task_id,)).fetchone()
            if not row: return 'unverified'
            saved = json.loads(row['data'])
            if saved.get('source') != 'whatsapp': return 'unknown'
            if row['state'] == 'release_unknown':
                ledger = self._ledger()
                try:
                    states = [ledger.claim_status(component['members']) for component in saved['components']]
                finally: ledger.close()
                if any(state != 'none' for state in states): return 'unknown'
            try:
                current = self._snapshot(task, self._capture(db, task))
                state = 'current' if current == {key: saved[key] for key in ('task_revision', 'components')} else 'stale'
            except Fault as exc:
                state = 'stale' if exc.code == 'snapshot_changed' else 'unknown'
            db.execute('UPDATE claim_checks SET state=? WHERE task_id=?', (state, task_id))
            return state

    def apply(self, task_id, expected_revision, expected_snapshot, callback):
        with self.store.connect() as db:
            task = self.store.task(db, task_id, expected_revision)
            prior = db.execute('SELECT state FROM claim_checks WHERE task_id=?', (task_id,)).fetchone()
        if prior and prior['state'] in ('pending', 'unknown', 'release_unknown') and self.recheck(task_id) != 'current':
            raise Fault(409, 'snapshot_changed')
        with self.store.connect() as db:
            task = self.store.task(db, task_id, expected_revision)
            components = self._capture(db, task)
            if self._snapshot(task, components) != expected_snapshot: raise Fault(409, 'snapshot_changed')
        ledger = self._ledger()
        acquired, release_failed = [], False
        try:
            for members, fingerprint in components:
                try: token = ledger.claim(members[0], fingerprint, 'local-analysis', members=list(members))
                except ValueError as exc: raise Fault(423, 'busy') from exc
                acquired.append((members, token, fingerprint))
            # Serialize the lease check and local commit against other claimants.
            # The separate ledger lock remains held across the state transaction.
            ledger.db.execute('BEGIN IMMEDIATE')
            def verify_leases():
                now = ledger.now().timestamp()
                for members, token, fingerprint in acquired:
                    for member in members:
                        row = ledger.db.execute('SELECT token,fingerprint,expires FROM claims WHERE chat_id=? AND message_id=?', member).fetchone()
                        if not row or not secrets.compare_digest(row['token'],token) or row['fingerprint'] != fingerprint or row['expires'] <= now:
                            raise Fault(409, 'snapshot_changed')
            verify_leases()
            with self.store.transaction() as db:
                task = self.store.task(db, task_id, expected_revision)
                if self._capture(db, task) != components: raise Fault(409, 'snapshot_changed')
                result = callback(db, task)
                revised = self.store.task(db, task_id)
                if self._capture(db, revised) != components: raise Fault(409, 'snapshot_changed')
                verify_leases()
                saved = {**self._snapshot(revised, components), 'source': 'whatsapp'}
                db.execute("INSERT INTO claim_checks VALUES (?,?,?) ON CONFLICT(task_id) DO UPDATE SET state=excluded.state,data=excluded.data", (task_id, 'pending', self.store.encode(saved)))
            ledger.db.execute('COMMIT')
            postcheck = self.recheck(task_id)
        finally:
            if ledger.db.in_transaction: ledger.db.execute('ROLLBACK')
            for members, token, _ in reversed(acquired):
                key = members[0]
                try: ledger.release(key, token)
                except Exception: release_failed = True
            ledger.close()
            if release_failed:
                with self.store.transaction() as db:
                    saved = {**expected_snapshot, 'source': 'whatsapp'}
                    db.execute("INSERT INTO claim_checks VALUES (?,?,?) ON CONFLICT(task_id) DO UPDATE SET state=excluded.state,data=excluded.data", (task_id, 'release_unknown', self.store.encode(saved)))
        return result, 'unknown' if release_failed else postcheck


def ledger_factory(path, archive, namespace, session):
    """Open only the sibling WhatsApp ledger implementation."""
    import importlib.util
    module_path = Path(__file__).resolve().parent.parent / 'telegram-collector' / 'waha_ledger.py'
    spec = importlib.util.spec_from_file_location('_trading_waha_ledger', module_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.Ledger(path, archive, namespace, session)
