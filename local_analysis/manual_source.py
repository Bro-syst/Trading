"""Manual intake (WhatsApp and similar): events in the collector's own format, in a separate directory.

The collector archive stays read-only. Messages added by hand are stored as the same
Telegram-shaped update envelopes and saved files, in a directory next to the local state,
so that the archive reader, the context snapshot and the server registration treat them
like any other message. Nothing is ever rewritten: a mistake is hidden, not deleted.

Identifier ranges are disjoint from Telegram's: update ids start at 10**15 and chat ids
are below -8*10**15, so a manual message can never collide with a collected one.
"""
import datetime as dt
import hashlib
import json
import os
import re
import threading
import uuid
from pathlib import Path

MAX_FILE = 20 * 1024 * 1024
MAX_TEXT = 20000
UPDATE_BASE = 10 ** 15
CHAT_BASE = -8 * 10 ** 15
TITLE_PREFIX = 'WhatsApp · '
FORMATS = ((b'%PDF-', 'application/pdf', '.pdf'),
           (b'\x89PNG\r\n\x1a\n', 'image/png', '.png'),
           (b'\xff\xd8\xff', 'image/jpeg', '.jpg'))
PREFIX_PATTERN = re.compile(r'^whatsapp\s*·\s*', re.IGNORECASE)
UPLOAD_ID = re.compile(r'[0-9a-f]{32}')
STALE_UPLOAD_SECONDS = 24 * 3600


class ManualError(Exception):
    """A rejected input; `code` is shown to the operator, `status` is the HTTP status."""
    def __init__(self, code, status=422):
        super().__init__(code)
        self.code, self.status = code, status


def _write(path, data, *, exclusive=False):
    """Write through a temporary name that the readers never look at, then publish at once."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = path.with_name('.tmp-' + uuid.uuid4().hex)
    fd = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(fd, 'wb') as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if exclusive:
            os.link(temporary, path)
            os.unlink(temporary)
        else:
            os.replace(temporary, path)
    except BaseException:
        try: os.unlink(temporary)
        except OSError: pass
        raise


def clean_name(value, suffix):
    """A flat, printable file name that keeps the extension matching the real content."""
    name = os.path.basename(str(value or '').replace('\\', '/'))
    name = ''.join(ch for ch in name if ch.isprintable() and ch not in '<>:"|?*\0').strip(' .')
    stem, dot, extension = name.rpartition('.')
    if dot and stem and extension.lower() in ('pdf', 'png', 'jpg', 'jpeg'):
        name = stem
    return (name[:100].strip(' .') or 'файл') + suffix


def sniff(data):
    for signature, media, suffix in FORMATS:
        if data.startswith(signature):
            return media, suffix
    return None, None


class ManualSource:
    def __init__(self, root):
        self.root = Path(root).expanduser().absolute()
        self._lock = threading.Lock()

    # -- reading -------------------------------------------------------------------------
    def _events(self):
        directory = self.root / '_события'
        if not directory.is_dir():
            return
        for path in sorted(directory.glob('*.json')):
            try:
                envelope = json.loads(path.read_text(encoding='utf-8'))
                update = envelope['update']
                message = update['message']
                yield update['update_id'], message
            except (OSError, ValueError, KeyError, TypeError):
                continue

    def chats(self):
        """Manual chats, newest activity first: {'telegram_chat_id', 'title', 'name'}."""
        found = {}
        for _, message in self._events():
            chat = message.get('chat') or {}
            if isinstance(chat.get('id'), int) and isinstance(message.get('date'), int):
                title = chat.get('title') or ''
                entry = found.setdefault(chat['id'], {'telegram_chat_id': str(chat['id']), 'title': title,
                                                      'name': title.removeprefix(TITLE_PREFIX), 'last': 0})
                entry['last'] = max(entry['last'], message['date'])
        return sorted(found.values(), key=lambda item: (-item['last'], item['title']))

    # -- staging -------------------------------------------------------------------------
    def stage(self, name, data):
        """Check one file and keep it until the message that uses it is created."""
        if not data:
            raise ManualError('empty_input')
        if len(data) > MAX_FILE:
            raise ManualError('file_too_large', 413)
        media, suffix = sniff(data)
        if not media:
            raise ManualError('file_type_unsupported')
        upload_id = uuid.uuid4().hex
        meta = {'name': clean_name(name, suffix), 'mime': media, 'size': len(data),
                'sha256': hashlib.sha256(data).hexdigest()}
        directory = self.root / '_загрузки'
        self._purge(directory)
        _write(directory / upload_id, data)
        _write(directory / (upload_id + '.meta'), json.dumps(meta, ensure_ascii=False).encode('utf-8'))
        return dict(meta, upload_id=upload_id)

    @staticmethod
    def _purge(directory):
        if not directory.is_dir():
            return
        limit = dt.datetime.now().timestamp() - STALE_UPLOAD_SECONDS
        for path in directory.iterdir():
            try:
                if path.is_file() and path.stat().st_mtime < limit:
                    path.unlink()
            except OSError:
                pass

    def _staged(self, upload_id):
        if not isinstance(upload_id, str) or not UPLOAD_ID.fullmatch(upload_id):
            raise ManualError('invalid_input')
        directory = self.root / '_загрузки'
        try:
            meta = json.loads((directory / (upload_id + '.meta')).read_text(encoding='utf-8'))
            data = (directory / upload_id).read_bytes()
        except (OSError, ValueError):
            raise ManualError('not_found', 404)
        if hashlib.sha256(data).hexdigest() != meta['sha256'] or len(data) != meta['size']:
            raise ManualError('not_found', 404)
        return meta, data

    # -- creating messages ---------------------------------------------------------------
    def add(self, *, chat, text, author, uploads, now=None):
        """Create the messages of one submission and return what was written.

        `chat` is {'id': <telegram_chat_id string of a manual chat>} or {'name': <new or existing name>}.
        Files form an album, in the order given; the text becomes the caption of the first file.
        Without files the text is one message.
        """
        text = (text or '').strip() or None
        author = (author or '').strip() or None
        if text and len(text) > MAX_TEXT or author and len(author) > 80:
            raise ManualError('invalid_input')
        if not text and not uploads:
            raise ManualError('empty_input')
        if len(uploads) > 20 or len(set(uploads)) != len(uploads):
            raise ManualError('invalid_input')
        staged = [self._staged(upload_id) for upload_id in uploads]
        moment = (now or dt.datetime.now(dt.timezone.utc)).replace(microsecond=0)
        with self._lock:
            known = {item['telegram_chat_id']: item for item in self.chats()}
            chat_id, title = self._resolve_chat(chat, known)
            update_id, message_id = self._counters(chat_id)
            album = uuid.uuid4().hex if len(staged) > 1 else None
            # The caption belongs to the first file only, like a Telegram album.
            parts = [(text if index == 0 else None, meta, data) for index, (meta, data) in enumerate(staged)] \
                or [(text, None, None)]
            created = []
            for body, meta, data in parts:
                update_id += 1
                message_id += 1
                created.append(self._write_message(chat_id, title, update_id, message_id, moment, body, author,
                                                   meta, data, album))
        for upload_id in uploads:
            for suffix in ('', '.meta'):
                try: (self.root / '_загрузки' / (upload_id + suffix)).unlink()
                except OSError: pass
        return {'telegram_chat_id': str(chat_id), 'title': title, 'messages': created}

    def _resolve_chat(self, chat, known):
        if not isinstance(chat, dict):
            raise ManualError('invalid_input')
        if chat.get('id') is not None:
            item = known.get(chat['id']) if isinstance(chat['id'], str) else None
            if not item:
                raise ManualError('not_found', 404)
            return int(item['telegram_chat_id']), item['title']
        name = ' '.join(str(chat.get('name') or '').split())
        if not name or len(name) > 80:
            raise ManualError('invalid_input')
        title = TITLE_PREFIX + (PREFIX_PATTERN.sub('', name).strip() or name)
        for item in known.values():
            if item['title'].casefold() == title.casefold():
                return int(item['telegram_chat_id']), item['title']
        used = [int(key) for key in known]
        return (min(used) - 1 if used else CHAT_BASE), title

    def _counters(self, chat_id):
        update_id, message_id = UPDATE_BASE, 0
        for uid, message in self._events():
            if isinstance(uid, int):
                update_id = max(update_id, uid)
            if (message.get('chat') or {}).get('id') == chat_id and isinstance(message.get('message_id'), int):
                message_id = max(message_id, message['message_id'])
        return update_id, message_id

    def _write_message(self, chat_id, title, update_id, message_id, moment, text, author, meta, data, album):
        message = {'message_id': message_id, 'date': int(moment.timestamp()),
                   'chat': {'id': chat_id, 'type': 'private', 'title': title},
                   'from': {'is_bot': False, 'first_name': author or 'WhatsApp'}}
        if album:
            message['media_group_id'] = album
        if meta:
            relative = (Path(moment.date().isoformat()) / f'чат-{chat_id}' / f'сообщение-{message_id}'
                        / 'вложения' / meta['name'])
            _write(self.root / relative, data)
            message['document'] = {'file_id': f'manual-{update_id}', 'file_unique_id': f'manual-{update_id}',
                                   'file_name': meta['name'], 'mime_type': meta['mime'], 'file_size': meta['size']}
            state = {'state': 'saved', 'path': relative.as_posix(), 'sha256': meta['sha256'],
                     'expected_size': meta['size'], 'original_name': meta['name']}
            _write(self.root / '_состояние' / 'файлы' / f'{update_id}.json',
                   json.dumps(state, ensure_ascii=False).encode('utf-8'))
            if text:
                message['caption'] = text
        elif text:
            message['text'] = text
        envelope = {'received_at': moment.isoformat().replace('+00:00', 'Z'), 'source': 'manual',
                    'update': {'update_id': update_id, 'message': message}}
        # The event is published last: a reader never sees a message without its saved file.
        _write(self.root / '_события' / f'{update_id:020d}.json',
               json.dumps(envelope, ensure_ascii=False, indent=1).encode('utf-8'), exclusive=True)
        return {'telegram_message_id': message_id, 'update_id': update_id}
