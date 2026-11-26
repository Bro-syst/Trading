"""Isolated WAHA intake; no payload or secret is written to ordinary logs."""
import datetime
import fcntl
import hashlib
import hmac
import json
import os
from pathlib import Path
import tempfile
import threading
import uuid

from waha_canonical import MAX_BODY, Rejected, canonical
from waha_binding import MARKER, read_binding, validate_root

MESSAGE_EVENTS = {'message.any', 'message.edited', 'message.revoked'}


def group_chat(payload, event):
    """Accept only an unambiguous explicit group address, never parse action IDs.

    Explicit addresses which conflict are rejected, including a private address in
    the direction field. Participant identifiers are intentionally not chat IDs.
    """
    addresses = []
    objects = [payload]
    for key in ('before', 'after'):
        if isinstance(payload.get(key), dict):
            objects.append(payload[key])
    for obj in objects:
        for key in ('from', 'to', 'chatId'):
            value = obj.get(key)
            if value is not None:
                if not isinstance(value, str) or not value:
                    return None
                addresses.append(value)
    groups = set(addresses)
    if len(groups) != 1 or not next(iter(groups)).endswith('@g.us'):
        return None
    group = next(iter(groups))
    if event == 'message.any':
        direction = payload.get('fromMe')
        if direction is False and payload.get('from') != group:
            return None
        if direction is True and group not in (payload.get('from'), payload.get('to')):
            return None
        if type(direction) is not bool:
            return None
    return group


def _sync_dir(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _replace(directory, name, contents):
    fd, temporary = tempfile.mkstemp(dir=directory, prefix='.state-')
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'wb') as stream:
            stream.write(contents)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, directory / name)
        _sync_dir(directory)
    finally:
        if os.path.exists(temporary): os.unlink(temporary)


def _publish(directory, name, contents, prefix='.incoming-'):
    fd, temporary = tempfile.mkstemp(dir=directory, prefix=prefix)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'wb') as stream:
            stream.write(contents)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, directory / name)
        _sync_dir(directory)
    finally:
        os.unlink(temporary)


class Intake:
    def __init__(self, archive, session, allowed_chats, secret, timezone='Europe/Podgorica'):
        if not session or not allowed_chats or not secret:
            raise ValueError('session, allowed chats and webhook secret required')
        if any(not isinstance(c, str) or not c.endswith('@g.us') for c in allowed_chats):
            raise ValueError('allowed chats must be explicit group IDs')
        self.archive = validate_root(archive)
        self.session = session
        self.allowed_chats = frozenset(allowed_chats)
        self.secret = secret.encode() if isinstance(secret, str) else secret
        self.archive.mkdir(mode=0o700, parents=True, exist_ok=True)
        marker = self.archive / MARKER
        def bootstrap_entry(path):
            return (not path.is_symlink() and path.is_file() and
                    (path.name == '.writer.lock' or path.name.startswith('.binding-')))
        if not marker.exists() and any(not bootstrap_entry(p) for p in self.archive.iterdir()):
            raise ValueError('refusing non-empty archive without identity marker')
        if (self.archive / '.writer.lock').is_symlink():
            raise ValueError('unsafe writer lock')
        self.lock = open(self.archive / '.writer.lock', 'a+b')
        try:
            fcntl.flock(self.lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.lock.close()
            raise RuntimeError('archive already has an active writer')
        try:
            if not marker.exists():
                # Recheck after taking the writer lock; no other archive data may be adopted.
                if any(not bootstrap_entry(p) for p in self.archive.iterdir()):
                    raise ValueError('refusing non-empty archive without identity marker')
                binding = {'source': 'whatsapp', 'namespace': str(uuid.uuid4()), 'session': session, 'timezone': timezone}
                from zoneinfo import ZoneInfo
                ZoneInfo(timezone)
                _publish(self.archive, MARKER, json.dumps(binding, ensure_ascii=False).encode(), prefix='.binding-')
            self.binding = read_binding(self.archive, session, timezone)
            self.events = self.archive / '_события'
            self.state = self.archive / '_состояние'
            if self.events.is_symlink() or self.state.is_symlink():
                raise ValueError('unsafe archive directory')
            self.events.mkdir(mode=0o700, exist_ok=True)
            self.state.mkdir(mode=0o700, exist_ok=True)
            self.mutex = threading.Lock()
            counter_path = self.state / 'приём.json'
            if counter_path.is_symlink():
                raise ValueError('unsafe counter file')
            self.counters = json.loads(counter_path.read_bytes()).get('counts', {}) if counter_path.exists() else {}
            if not isinstance(self.counters, dict) or any(not isinstance(k, str) or type(v) is not int or v < 0 for k, v in self.counters.items()):
                raise ValueError('invalid counters')
        except Exception:
            self.lock.close()
            raise

    def close(self):
        self.lock.close()

    def _count(self, reason):
        with self.mutex:
            self.counters[reason] = self.counters.get(reason, 0) + 1
            record = {'counts': self.counters, 'last_code': reason,
                      'updated_at': datetime.datetime.now(datetime.timezone.utc).isoformat()}
            try:
                _replace(self.state, 'приём.json', json.dumps(record).encode())
            except OSError:
                return False
            return True

    def receive(self, raw, signature, algorithm):
        if len(raw) > MAX_BODY:
            self._count('oversize')
            return 413
        if algorithm != 'sha512' or not isinstance(signature, str):
            self._count('authentication')
            return 401
        digest = hmac.new(self.secret, raw, hashlib.sha512).hexdigest()
        if not signature.isascii() or not hmac.compare_digest(digest, signature):
            self._count('authentication')
            return 401
        try:
            canonical_bytes = canonical(raw, webhook=True)
            data = json.loads(raw)
        except (Rejected, ValueError, RecursionError):
            self._count('invalid_json')
            return 400
        if data.get('session') != self.session:
            self._count('session')
            return 403
        event = data.get('event')
        if event == 'session.status':
            # Only the status value is allowed into service state; never raw payload.
            payload = data.get('payload')
            status = payload.get('status') if isinstance(payload, dict) else None
            if not isinstance(status, str) or status not in {'STOPPED', 'STARTING', 'SCAN_QR_CODE', 'WORKING', 'FAILED'}:
                status = 'unknown'
            record = {'status': status, 'received_at': datetime.datetime.now(datetime.timezone.utc).isoformat()}
            try:
                _publish(self.state, uuid.uuid4().hex + '.json', json.dumps(record).encode())
            except OSError:
                return 503
            return 204
        if not isinstance(event, str) or event not in MESSAGE_EVENTS:
            return 204 if self._count('unsupported') else 503
        payload = data.get('payload')
        chat = group_chat(payload, event) if isinstance(payload, dict) else None
        if chat not in self.allowed_chats:
            return 204 if self._count('filtered') else 503
        delivery = uuid.uuid4().hex
        metadata = {
            'received_at': datetime.datetime.now(datetime.timezone.utc).isoformat(),
            'event': event, 'session': self.session, 'chat_id': chat,
            'event_key': hashlib.sha256(canonical_bytes).hexdigest(),
            'source_hash_profile': 'waha-event-v1',
            'raw_bytes_sha256': hashlib.sha256(raw).hexdigest(),
            'raw_file': delivery + '.raw', 'hmac_verified': True,
        }
        try:
            # Marker published last. A crash may leave an unreferenced raw file;
            # it is retained as evidence but is never mistaken for a delivery.
            _publish(self.events, delivery + '.raw', raw)
            _publish(self.events, delivery + '.json', json.dumps(metadata, ensure_ascii=False, separators=(',', ':')).encode())
        except OSError:
            self._count('storage_error')
            return 503
        return 204 if self._count('received') else 503
