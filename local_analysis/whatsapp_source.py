"""Read-only projection of an isolated WAHA archive.

Original deliveries remain in the collector archive. Unresolved edits and revokes
are reported separately and are never attached to a guessed message.
"""
import base64
import datetime as dt
import hashlib
import importlib.util
import io
import re
import json
import os
import uuid
from pathlib import Path

from .archive import ArchiveUnavailable
from .source_adapter import _time

_spec = importlib.util.spec_from_file_location('waha_canonical', Path(__file__).resolve().parent.parent / 'telegram-collector' / 'waha_canonical.py')
_canonical = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_canonical)
_binding_spec = importlib.util.spec_from_file_location('_waha_binding_local', Path(__file__).resolve().parent.parent / 'telegram-collector' / 'waha_binding.py')
_binding = importlib.util.module_from_spec(_binding_spec)
_binding_spec.loader.exec_module(_binding)


def _b64(value):
    return base64.urlsafe_b64encode(value.encode('utf-8')).decode('ascii').rstrip('=')


class WhatsAppSource:
    source = 'whatsapp'
    def __init__(self, root, namespace, session):
        self.root = _binding.validate_root(root)
        self.namespace = uuid.UUID(str(namespace))
        if not isinstance(session, str) or not session:
            raise ValueError('session required')
        self.session = session
        self._check_binding()

    def _check_binding(self):
        binding = _binding.read_binding(self.root, session=self.session)
        if binding['namespace'] != str(self.namespace):
            raise ValueError('archive namespace mismatch')

    def ident(self, value):
        return str(uuid.uuid5(self.namespace, value))

    def _deliveries(self):
        try: self._check_binding()
        except (ValueError, OSError) as exc: raise ArchiveUnavailable() from exc
        directory = self.root / '_события'
        if directory.is_symlink() or not directory.is_dir():
            raise ArchiveUnavailable()
        result, issues = [], []
        try:
            markers=sorted(directory.glob('*.json'))
        except OSError as exc:
            raise ArchiveUnavailable() from exc
        for marker in markers:
            try:
                if marker.is_symlink() or not marker.is_file() or marker.stat().st_size > 65536:
                    raise ValueError('unsafe marker')
                meta=json.loads(marker.read_text(encoding='utf-8'),object_pairs_hook=_canonical.unique_pairs)
                raw_name=meta['raw_file']
                if raw_name != marker.stem + '.raw': raise ValueError('invalid delivery path')
                received=meta['received_at']
                if not isinstance(received,str): raise ValueError('invalid receipt time')
                parsed=dt.datetime.fromisoformat(received.replace('Z','+00:00'))
                if parsed.utcoffset() is None: raise ValueError('invalid receipt time')
                if not isinstance(meta['chat_id'],str) or not meta['chat_id'].endswith('@g.us'):
                    raise ValueError('invalid chat')
                raw_path=directory / raw_name
                if raw_path.is_symlink() or not raw_path.is_file() or raw_path.stat().st_size > _canonical.MAX_BODY:
                    raise ValueError('invalid raw')
                raw=raw_path.read_bytes()
                event_key=hashlib.sha256(_canonical.canonical(raw,webhook=True)).hexdigest()
                if event_key != meta['event_key'] or hashlib.sha256(raw).hexdigest() != meta['raw_bytes_sha256'] or meta['source_hash_profile'] != 'waha-event-v1':
                    raise ValueError('delivery hash mismatch')
                event=json.loads(raw,object_pairs_hook=_canonical.unique_pairs)
                if event.get('session') != self.session or meta['session'] != self.session or event.get('event') != meta['event'] or meta['event'] not in ('message.any','message.edited','message.revoked'):
                    raise ValueError('delivery identity mismatch')
                result.append((meta,event,raw))
            except (OSError,ValueError,KeyError,TypeError,UnicodeError,RecursionError):
                # The corrupt delivery cannot be safely scoped to any chat.
                # Keep its neighbours visible; no trusted identity is invented.
                issues.append({'code':'archive_event_unreadable','event_key':None,'source_chat_id':None})
        return result,issues

    def _media_bytes(self, event_key, filename, limit):
        # Resolve each archive component with no-follow semantics and hold its
        # directory descriptor while opening the next component.
        fds = []
        try:
            flags = os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_NOFOLLOW', 0)
            current = os.open(self.root, flags); fds.append(current)
            for part in ('_состояние', 'файлы', event_key):
                current = os.open(part, flags, dir_fd=current); fds.append(current)
            fd = os.open(filename, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0), dir_fd=current); fds.append(fd)
            stat = os.fstat(fd)
            if not 0 < stat.st_size <= limit: raise ValueError('invalid file size')
            chunks, remaining = [], limit + 1
            while remaining:
                chunk = os.read(fd, min(65536, remaining))
                if not chunk: break
                chunks.append(chunk); remaining -= len(chunk)
            data = b''.join(chunks)
            if len(data) != stat.st_size or len(data) > limit: raise ValueError('invalid file size')
            return data
        finally:
            for fd in reversed(fds): os.close(fd)

    def _attachment(self, version_id, event_key, media):
        fid = self.ident(f'file:wa:{version_id}:0')
        state, reason, size, digest = 'pending', None, None, None
        name = media.get('filename') if isinstance(media.get('filename'), str) else None
        mime = media.get('mimetype') if isinstance(media.get('mimetype'), str) else None
        expected = media.get('filesize') if type(media.get('filesize')) is int and media['filesize'] >= 0 else None
        directory = self.root / '_состояние' / 'файлы' / event_key
        status_path = directory / 'status.json'
        try:
            if any(path.is_symlink() for path in (self.root / '_состояние', self.root / '_состояние' / 'файлы', directory, status_path)):
                raise ValueError('unsafe state')
            if status_path.exists():
                status = json.loads(self._media_bytes(event_key, 'status.json', 65536).decode('utf-8'), object_pairs_hook=_canonical.unique_pairs)
                state = status.get('state')
                if state not in ('pending', 'saved', 'error', 'unavailable', 'corrupt', 'unsupported'):
                    raise ValueError('invalid state')
                reason = status.get('reason') if isinstance(status.get('reason'), str) and re.fullmatch(r'[a-z0-9_]{1,64}', status['reason']) else None
                name = status.get('original_name') if isinstance(status.get('original_name'), str) else name
                mime = status.get('mime') if isinstance(status.get('mime'), str) else mime
                if state == 'saved':
                    content = directory / 'content'
                    if content.is_symlink() or not content.is_file() or not 0 < content.stat().st_size <= 20 * 1024 * 1024:
                        raise ValueError('invalid file')
                    data = self._media_bytes(event_key, 'content', 20 * 1024 * 1024)
                    digest = hashlib.sha256(data).hexdigest()
                    size = len(data)
                    if size != status.get('size') or digest != status.get('sha256') or (expected is not None and size != expected):
                        raise ValueError('file integrity')
        except (OSError, ValueError, TypeError, UnicodeError):
            state, reason, size, digest = 'corrupt', 'integrity_mismatch', None, None
        return {'file_id': fid, 'file_version_id': self.ident(f'file-version:wa:{fid}:{digest or state}'),
                'name': name, 'mime': mime, 'expected_size': expected, 'size': size, 'sha256': digest,
                'state': state, 'reason_code': reason}

    def _projection(self):
        deliveries, delivery_problems = self._deliveries()
        # Freeze first delivery by recorded reception then marker name/order. Identical
        # canonical bodies are one projected event but every delivery is retained.
        deliveries.sort(key=lambda item: (item[0]['received_at'], item[0]['raw_file']))
        unique = {}
        for item in deliveries:
            unique.setdefault(item[0]['event_key'], item)
        versions, problems, uncertain_chats, actions = [], list(delivery_problems), set(), []
        session_key = _b64(self.session)
        for key, (meta, event, raw) in unique.items():
            payload = event.get('payload')
            if not isinstance(payload, dict):
                problems.append({'code': 'invalid_payload', 'event_key': key, 'source_chat_id': meta.get('chat_id')})
                uncertain_chats.add(meta.get('chat_id'))
                continue
            if event['event'] != 'message.any':
                actions.append((key, meta, event))
                continue
            chat, mid = meta.get('chat_id'), payload.get('id')
            # Cross-check the intake's group identity instead of trusting the marker.
            group_ids = {payload.get(k) for k in ('from', 'to', 'chatId') if isinstance(payload.get(k), str) and payload[k].endswith('@g.us')}
            if not isinstance(chat, str) or group_ids != {chat} or not isinstance(mid, str) or not mid:
                problems.append({'code': 'unresolved_identity', 'event_key': key, 'source_chat_id': meta.get('chat_id')})
                uncertain_chats.add(meta.get('chat_id'))
                continue
            cid = self.ident(f'chat:wa:{session_key}:{_b64(chat)}')
            message_id = self.ident(f'message:wa:{session_key}:{_b64(chat)}:{_b64(mid)}')
            vid = self.ident(f'version:wa:{message_id}:{key}')
            author = payload.get('participant')
            direction = 'outgoing' if payload.get('fromMe') is True else 'incoming' if payload.get('fromMe') is False else 'unknown'
            text = payload.get('body') if isinstance(payload.get('body'), str) else None
            relations = []
            reply = payload.get('replyTo')
            if reply is not None:
                target = reply.get('id') if isinstance(reply, dict) else None
                target = target if isinstance(target, str) and target else None
                relations.append({'type': 'reply', 'state': 'missing' if target else 'unknown', 'source_chat_id': chat if target else None,
                                  'source_message_id': target, 'target_message_id': None, 'source_group_id': None})
            attachments = []
            if payload.get('hasMedia') is True:
                media = payload.get('media') if isinstance(payload.get('media'), dict) else {}
                attachments.append(self._attachment(vid, key, media))
            sent_at = _time(payload.get('timestamp'))
            versions.append({'schema_version': 1, 'source': 'whatsapp', 'archive_namespace': str(self.namespace),
                'chat_id': cid, 'message_id': message_id, 'version_id': vid, 'source_chat_id': chat,
                'source_message_id': mid, 'source_event_id': None, 'session_id': self.session,
                'chat_name': None, 'author_id': author if isinstance(author, str) else None, 'author_name': None,
                'direction': direction, 'sent_at': sent_at, 'edited_at': None,
                'received_at': meta['received_at'], 'text': text, 'kind': 'message', 'source_hash': key,
                'source_hash_profile': 'waha-event-v1', 'raw_ref': meta['raw_file'], 'raw_bytes_sha256': meta['raw_bytes_sha256'],
                'current': bool(sent_at), 'order_ambiguous': not bool(sent_at), 'relations': relations, 'attachments': attachments,
                'problems': [] if sent_at else ['sent_at_unknown']})
        # Only a complete explicit ID in both action and before is a proven
        # target. Short action IDs are not parsed or matched by suffix.
        for key, meta, event in actions:
            payload = event['payload']; before = payload.get('before')
            action_id = payload.get('editedMessageId' if event['event'] == 'message.edited' else 'revokedMessageId')
            chat = meta.get('chat_id')
            before_id = before.get('id') if isinstance(before, dict) else None
            before_chat = before.get('from') if isinstance(before, dict) else None
            targets = [v for v in versions if v['source_chat_id'] == chat and v['source_message_id'] == before_id and v['kind'] == 'message']
            if not (isinstance(before_id, str) and before_id and action_id == before_id and before_chat == chat and len(targets) == 1):
                problems.append({'code':'unresolved_event','event_key':key,'source_chat_id':chat})
                uncertain_chats.add(chat)
                continue
            original = targets[0]
            kind = 'edit' if event['event'] == 'message.edited' else 'revoke'
            text = payload.get('body') if kind == 'edit' and isinstance(payload.get('body'), str) else None
            versions.append({**original, 'version_id': self.ident(f"version:wa:{original['message_id']}:{key}"),
                'source_event_id': None, 'received_at':meta['received_at'], 'text':text, 'kind':kind,
                'edited_at':_time(payload.get('timestamp')) if kind == 'edit' else None,
                'source_hash':key, 'raw_ref':meta['raw_file'], 'raw_bytes_sha256':meta['raw_bytes_sha256'],
                'current':False, 'order_ambiguous':True, 'relations':[], 'attachments':[],
                'problems':['source_order_ambiguous']})
            original['current'] = False
            original['order_ambiguous'] = True
        # Different message events with the same identity have no known ordering.
        counts = {}
        for version in versions:
            counts[version['message_id']] = counts.get(version['message_id'], 0) + 1
        for version in versions:
            if counts[version['message_id']] > 1 or version['source_chat_id'] in uncertain_chats or delivery_problems:
                version['current'] = False
                version['order_ambiguous'] = True
            if delivery_problems and 'archive_event_unreadable' not in version['problems']:
                version['problems'].append('archive_event_unreadable')
        by_source = {(v['source_chat_id'], v['source_message_id']): v['message_id'] for v in versions}
        for version in versions:
            for relation in version['relations']:
                target = by_source.get((relation['source_chat_id'], relation['source_message_id']))
                if target:
                    relation['target_message_id'], relation['state'] = target, 'resolved'
        return versions, problems, unique

    def versions(self):
        return self._projection()[0]

    def index(self):
        """Index for shared task selection; platform identity stays explicit."""
        result = {}
        for version in self.versions():
            attachments = version['attachments']
            file = None
            if attachments:
                a = attachments[0]
                file = {'id': a['file_id'], 'version_id': a['file_version_id'], 'version': a['file_version_id'],
                        'name': a['name'], 'mime': a['mime'], 'size': a['size'], 'sha256': a['sha256'],
                        'received': a['state'], 'analysis': 'unread', 'uses': []}
            result[version['version_id']] = {**version, 'id': version['version_id'], 'sha256': version['source_hash'], 'file': file}
        return result

    def problems(self):
        return self._projection()[1]

    def read_original(self, version_id, expected_source_hash, expected_profile):
        versions, _, deliveries = self._projection()
        version = next((v for v in versions if v['version_id'] == version_id), None)
        if not version or not version['current'] or version['source_hash'] != expected_source_hash or expected_profile != 'waha-event-v1':
            raise ValueError('snapshot_changed')
        meta, event, raw = deliveries[expected_source_hash]
        if not any(v['version_id'] == version_id and v['current'] and v['source_hash'] == expected_source_hash for v in self.versions()):
            raise ValueError('snapshot_changed')
        return {'raw_event': event, 'raw_bytes': raw, 'raw_bytes_sha256': meta['raw_bytes_sha256'], 'raw_ref': meta['raw_file']}

    def context(self, version_id):
        """Return a connected component of explicitly known reply relations.

        Missing parents and unverifiable files are problems, not evidence of a
        complete context. IDs remain WAHA strings for the separate ledger.
        """
        versions, archive_problems, _ = self._projection()
        by_message = {v['message_id']: v for v in versions if v['current']}
        selected = next((v for v in versions if v['version_id'] == version_id), None)
        if not selected or not selected['current']:
            raise ValueError('snapshot_changed')
        adjacency = {mid: set() for mid in by_message}
        for v in by_message.values():
            for relation in v['relations']:
                target = relation['target_message_id']
                if relation['state'] == 'resolved' and target in by_message:
                    adjacency[v['message_id']].add(target)
                    adjacency[target].add(v['message_id'])
        pending, members = [selected['message_id']], set()
        while pending:
            current = pending.pop()
            if current in members: continue
            members.add(current)
            pending.extend(adjacency[current] - members)
        ordered = sorted((by_message[mid] for mid in members), key=lambda v: (v['source_chat_id'], v['source_message_id']))
        problems = []
        for v in ordered:
            for relation in v['relations']:
                if relation['state'] != 'resolved' or relation['target_message_id'] not in by_message:
                    problems.append({'code': 'unresolved_relation', 'message_id': v['message_id']})
            for attachment in v['attachments']:
                if attachment['state'] != 'saved':
                    problems.append({'code': 'attachment_' + attachment['state'], 'message_id': v['message_id']})
        # Problems not reliably attributable to a particular message must never
        # disappear from the component's safety decision.
        chats = {v['source_chat_id'] for v in ordered}
        problems.extend(p for p in archive_problems if p.get('source_chat_id') is None or p['source_chat_id'] in chats)
        descriptor = [{'chat': v['source_chat_id'], 'message': v['source_message_id'], 'version': v['version_id'],
                       'hash': v['source_hash'], 'relations': v['relations'], 'attachments': v['attachments']} for v in ordered]
        digest = hashlib.sha256(json.dumps(descriptor, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        return {'members': [[v['source_chat_id'], v['source_message_id']] for v in ordered],
                'message_ids': [v['message_id'] for v in ordered], 'fingerprint': digest,
                'problems': problems, 'coverage': 'unknown'}

    def open_file(self, file_version_id, expected_sha256):
        if not isinstance(expected_sha256, str) or not re.fullmatch(r'[0-9a-f]{64}', expected_sha256):
            raise ValueError('snapshot_changed')
        versions = self.versions()
        selected = next(((v, a) for v in versions for a in v['attachments'] if a['file_version_id'] == file_version_id), None)
        if not selected or not selected[0]['current'] or selected[1]['state'] != 'saved' or selected[1]['sha256'] != expected_sha256:
            raise ValueError('snapshot_changed')
        version, attachment = selected
        path = self.root / '_состояние' / 'файлы' / version['source_hash'] / 'content'
        # Read from the file descriptor and verify bytes, then repeat the full
        # projection check. Callers must revalidate again after long operations.
        data = self._media_bytes(version['source_hash'], 'content', 20 * 1024 * 1024)
        if len(data) != attachment['size'] or hashlib.sha256(data).hexdigest() != expected_sha256:
            raise ValueError('snapshot_changed')
        reread = self.versions()
        if not any(v['version_id'] == version['version_id'] and v['current'] and any(a == attachment for a in v['attachments']) for v in reread):
            raise ValueError('snapshot_changed')
        return io.BytesIO(data)
