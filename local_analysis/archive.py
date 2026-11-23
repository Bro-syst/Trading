"""Read immutable collector events. IDs are scoped to a fixed archive namespace."""
import datetime as dt
import hashlib
import json
import uuid
from pathlib import Path

KINDS = ('message', 'edited_message', 'channel_post', 'edited_channel_post')

class ArchiveUnavailable(Exception):
    pass

class Archive:
    def __init__(self, root, namespace, extra_roots=()):
        self.root = Path(root).expanduser().resolve()
        self.namespace = uuid.UUID(str(namespace))
        self.order_resolver = None
        # Further roots in the same layout (messages added by hand); the collector root stays untouched.
        self.extra_roots = [Path(r).expanduser().resolve() for r in extra_roots]

    def roots(self):
        return [self.root] + [r for r in self.extra_roots if (r / '_события').is_dir()]

    def ident(self, kind, value):
        return str(uuid.uuid5(self.namespace, f'{kind}:{value}'))

    def read(self):
        records = {}
        seen_updates = set()
        try:
            for root in self.roots():
                directory = root / '_события'
                if not directory.is_dir() or directory.is_symlink():
                    raise ArchiveUnavailable()
                for path in sorted(directory.glob('*.json')):
                    if path.is_symlink():
                        raise ArchiveUnavailable()
                    envelope = json.loads(path.read_text(encoding='utf-8'))
                    update = envelope['update']
                    kind = next((k for k in KINDS if isinstance(update.get(k), dict)), None)
                    if not kind:
                        continue
                    msg = update[kind]
                    chat, message, uid = msg['chat']['id'], msg['message_id'], update['update_id']
                    if any(not isinstance(x, int) or isinstance(x, bool) for x in (chat,message,uid)):
                        raise ValueError('invalid identity')
                    if uid in seen_updates: raise ValueError('duplicate update')
                    seen_updates.add(uid)
                    key = (chat, message)
                    raw = json.dumps(update, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
                    file_state = self.file_state(uid, msg, root)
                    version = {'file': file_state, 'id': self.ident('version', uid), 'update_id': uid, 'kind': kind,
                               'message': msg, 'received_at': envelope.get('received_at') or None,
                               'raw': raw, 'sha256': hashlib.sha256(raw.encode()).hexdigest()}
                    records.setdefault(key, []).append(version)
            for versions in records.values():
                def edit_time(version):
                    return version['message']['edit_date'] if edited_at(version) else 0

                versions.sort(key=lambda v: (v['kind'].startswith('edited_'), edit_time(v), v['update_id']))
                edits = [v for v in versions if v['kind'].startswith('edited_')]
                latest = versions[-1]
                candidates = (
                    [v for v in edits if edit_time(v) in (0, edit_time(latest))]
                    if edits else versions
                )
                def content(version):
                    file = version['file'] or {}
                    return version['message'], file.get('received'), file.get('sha256')

                ambiguous = any(content(v) != content(latest) for v in candidates)
                for version in versions:
                    version['order_ambiguous'] = ambiguous
                    version['order_candidate'] = version in candidates
            return records
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
            raise ArchiveUnavailable() from exc


    def file_state(self, uid, msg, root=None):
        
        media = next((msg.get(k) for k in ('document','photo','video','audio','voice','video_note','animation','sticker') if msg.get(k)), None)
        if not media:
            return None
        if isinstance(media, list): media = media[-1] if media else {}
        if not isinstance(media, dict): media = {}
        state_path = root / '_состояние' / 'файлы' / f'{uid}.json'
        state = {}
        if state_path.exists():
            if state_path.is_symlink(): raise ArchiveUnavailable()
            state = json.loads(state_path.read_text(encoding='utf-8'))
        received = {'saved':'saved', 'corrupt':'corrupt', 'unavailable':'missing', 'error':'missing'}.get(state.get('state'), 'pending')
        target = None
        if received == 'saved':
            name = state.get('path')
            if not isinstance(name, str): received = 'corrupt'
            else:
                relative = Path(name)
                candidate = root / relative
                target = candidate.resolve()
                parts_safe = not relative.is_absolute() and all(part not in ('..','.') for part in relative.parts)
                cursor = root
                for part in relative.parts:
                    cursor = cursor / part
                    if cursor.is_symlink(): parts_safe = False
                if root not in target.parents or not parts_safe or not target.is_file(): received = 'corrupt'
                else:
                    data = target.read_bytes() if target.stat().st_size <= 20 * 1024 * 1024 else b''
                    if not data or len(data) > 20 * 1024 * 1024 or hashlib.sha256(data).hexdigest() != state.get('sha256') or (isinstance(state.get('expected_size'), int) and len(data) != state['expected_size']): received = 'corrupt'
        sha = state.get('sha256') if received == 'saved' else None
        size = len(data) if received == 'saved' else state.get('expected_size')
        # A late file receives a distinct immutable content version.
        fid = self.ident('file', uid)
        vid = self.ident('file-version', f'{uid}:{sha or received}')
        return {'id':fid, 'version_id':vid, 'version':vid, 'name':state.get('original_name') or media.get('file_name') or 'attachment',
                'mime':media.get('mime_type'), 'size':size, 'sha256':sha,
                'received':received, 'analysis':'unread', 'uses':[], '_path':str(target) if received == 'saved' else None}

    def index(self):
        result = {}
        for (chat, message), versions in self.read().items():
            mid = self.ident('message', f'{chat}:{message}')
            cid = self.ident('chat', chat)
            descriptor = [[v['id'], v['sha256'], v['file']['version_id'] if v['file'] else None, v['order_candidate']] for v in versions]
            fingerprint = hashlib.sha256(json.dumps(descriptor, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()
            chosen = self.order_resolver(cid, mid, fingerprint) if versions[0]['order_ambiguous'] and self.order_resolver else None
            if chosen not in {v['id'] for v in versions if v['order_candidate']}: chosen = None
            for version in versions:
                ambiguous = version['order_ambiguous'] and chosen is None
                result[version['id']] = dict(version, chat_id=cid, message_id=mid,
                                             telegram_chat_id=str(chat), telegram_message_id=message,
                                             order_ambiguous=ambiguous, order_was_ambiguous=version['order_ambiguous'], order_fingerprint=fingerprint,
                                             current=(version['id'] == chosen if chosen else version is versions[-1] and not ambiguous))
        return result


def edited_at(version):
    """Telegram edit timestamps are optional and must be representable UTC instants."""
    if not version['kind'].startswith('edited_'):
        return None
    value = version['message'].get('edit_date')
    if type(value) is not int or value <= 0:
        return None
    try:
        return dt.datetime.fromtimestamp(value, dt.timezone.utc).isoformat()
    except (ValueError, OverflowError, OSError):
        return None


def source_edits(index, source_ids):
    """Describe subsequent or unordered edits of only the selected source messages."""
    groups = {}
    for version in index.values():
        groups.setdefault(version['message_id'], []).append(version)
    result = []
    for source_id in dict.fromkeys(source_ids):
        source = index.get(source_id)
        if not source or source['current']:
            continue
        versions = groups[source['message_id']]
        baseline = edited_at(source)
        later = [v for v in versions if v['id'] != source_id and v['kind'].startswith('edited_')
                 and (not source['kind'].startswith('edited_') or baseline is None
                      or edited_at(v) is None or edited_at(v) > baseline
                      or (edited_at(v) == baseline and source['order_was_ambiguous']))]
        if not later:
            continue
        current = next((v for v in versions if v['current']), None)
        result.append({'message_id': source['message_id'], 'source_version_id': source_id,
                       'current_source_version_id': current['id'] if current else None,
                       'edited_at': edited_at(current) if current else None,
                       'current_text': current['message'].get('text', current['message'].get('caption')) if current else None})
    return result
