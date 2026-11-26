"""Addressed, bounded WAHA media retrieval after durable group filtering.

This module does not start downloads automatically. WEBJS compatibility and
WAHA-side storage isolation require a separate real-server test.
"""
import hashlib
import fcntl
import json
import os
from pathlib import Path
import re
import tempfile
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from waha_projection import _read
from waha_binding import read_binding, root_path
from waha_webhook import group_chat, _sync_dir

LIMIT = 20 * 1024 * 1024


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _origin(url):
    p = urlsplit(url)
    if p.scheme not in ('http', 'https') or p.hostname not in ('127.0.0.1', '::1') or p.username or p.password:
        raise ValueError('WAHA origin must be a literal loopback address')
    if p.path not in ('', '/') or p.query or p.fragment:
        raise ValueError('WAHA origin cannot have a path or query')
    return p.scheme, p.hostname, p.port or (443 if p.scheme == 'https' else 80)


def _media_url(url, origin):
    if not isinstance(url, str): return False
    try:
        p = urlsplit(url)
        actual = (p.scheme, p.hostname, p.port or (443 if p.scheme == 'https' else 80))
        decoded = unquote(p.path)
        return (actual == origin and not p.username and not p.password and not p.query and not p.fragment
                and p.path.startswith('/api/files/') and decoded.startswith('/api/files/')
                and '\\' not in decoded and '\x00' not in decoded
                and all(part not in ('.', '..', '') for part in decoded.split('/')[1:])
                and '%' not in decoded)
    except (ValueError, UnicodeError):
        return False


def _safe_directory(root, *parts):
    current = Path(root)
    if current.is_symlink(): raise ValueError('unsafe archive')
    for part in parts:
        current = current / part
        if current.is_symlink(): raise ValueError('unsafe directory')
        current.mkdir(mode=0o700, exist_ok=True)
        if not current.is_dir(): raise ValueError('unsafe directory')
    return current


def _status(directory, state):
    fd, temp = tempfile.mkstemp(dir=directory, prefix='.state-')
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'wb') as output:
            output.write(json.dumps(state, ensure_ascii=False, separators=(',', ':')).encode())
            output.flush(); os.fsync(output.fileno())
        os.replace(temp, directory / 'status.json')
        _sync_dir(directory)
    finally:
        if os.path.exists(temp): os.unlink(temp)
    return state


def record_unverified_edit(root, event_hash):
    # Addressing the current message cannot establish that its current media
    # belongs to this specific edit. Keep this uncertainty visible.
    read_binding(root)
    if not re.fullmatch('[0-9a-f]{64}', event_hash): raise ValueError('invalid event hash')
    directory = _safe_directory(root_path(root), '_состояние', 'файлы', event_hash)
    state = directory / 'status.json'
    if state.is_symlink(): raise ValueError('unsafe state')
    if state.exists(): return json.loads(state.read_bytes())
    return _status(directory, {'state': 'unsupported', 'reason': 'edit_version_unverified'})


class Downloader:
    def __init__(self, root, origin, api_key, opener=None, timeout=15):
        self.root = root_path(root)
        read_binding(self.root)
        self.origin = _origin(origin)
        self.base = origin.rstrip('/')
        if not api_key: raise ValueError('API key required')
        self.key = api_key
        self.opener = opener or build_opener(ProxyHandler({}), NoRedirect())
        self.timeout = timeout

    def _open(self, url):
        return self.opener.open(Request(url, headers={'X-Api-Key': self.key}), timeout=self.timeout)

    def fetch(self, event_file, *, retry=False):
        events = self.root / '_события'
        path = Path(event_file)
        if path.parent.resolve() != events.resolve() or path.is_symlink() or path.suffix != '.json':
            raise ValueError('event must be a committed archive event')
        meta, event = _read(path)
        payload = event.get('payload') or {}
        chat, session, message = meta.get('chat_id'), meta.get('session'), payload.get('id')
        if (event.get('event') != 'message.any' or payload.get('hasMedia') is not True
                or not isinstance(message, str) or not message or not isinstance(session, str)
                or group_chat(payload, 'message.any') != chat):
            raise ValueError('event cannot be addressed safely')
        event_hash = meta['event_key']
        if not re.fullmatch('[0-9a-f]{64}', event_hash): raise ValueError('invalid event hash')
        directory = _safe_directory(self.root, '_состояние', 'файлы', event_hash)
        lock_path = directory / '.download.lock'
        if lock_path.is_symlink(): raise ValueError('unsafe download lock')
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise RuntimeError('media download already active') from exc
            return self._fetch_locked(directory, session, chat, message, retry)
        finally:
            os.close(fd)

    def _fetch_locked(self, directory, session, chat, message, retry):
        state_path = directory / 'status.json'
        if state_path.is_symlink(): raise ValueError('unsafe state')
        previous = json.loads(state_path.read_bytes()) if state_path.exists() else {}
        final = directory / 'content'
        if final.is_symlink(): raise ValueError('unsafe file')
        if final.exists():
            size = final.stat().st_size
            if not 0 < size <= LIMIT:
                return _status(directory, {'state': 'corrupt', 'reason': 'existing_file_mismatch'})
            with final.open('rb') as stream:
                digest = hashlib.file_digest(stream, 'sha256').hexdigest()
            if digest == previous.get('sha256') and size == previous.get('size'):
                if previous.get('state') == 'saved':
                    return previous
                if previous.get('state') == 'pending' and previous.get('publication_pending') is True:
                    return _status(directory, {k: v for k, v in {**previous, 'state': 'saved'}.items() if k != 'publication_pending'})
            return _status(directory, {'state': 'corrupt', 'reason': 'existing_file_mismatch'})
        if retry and previous.get('state') in ('error', 'unavailable', 'unsupported'):
            # Explicit operator action starts a fresh bounded retry cycle.
            previous = _status(directory, {'state': 'pending', 'attempts': 0, 'reason': 'manual_retry'})
        attempts = previous.get('attempts', 0)
        if type(attempts) is not int or attempts < 0:
            return _status(directory, {'state': 'error', 'reason': 'invalid_retry_state', 'attempts': 3})
        if attempts >= 3:
            if previous.get('state') == 'pending':
                return _status(directory, {'state': 'error', 'reason': 'retry_limit_after_interruption', 'attempts': attempts})
            return previous
        attempts += 1
        _status(directory, {'state': 'pending', 'attempts': attempts})
        endpoint = '/api/' + quote(session, safe='') + '/chats/' + quote(chat, safe='') + '/messages/' + quote(message, safe='') + '?downloadMedia=true'
        temp = None
        try:
            with self._open(self.base + endpoint) as response:
                raw = response.read(900001)
                if len(raw) > 900000: raise ValueError('api_response_too_large')
            info = json.loads(raw)
            if not isinstance(info, dict) or info.get('id') != message or group_chat(info, 'message.any') != chat:
                raise ValueError('identity_mismatch')
            media = info.get('media')
            url = media.get('url') if isinstance(media, dict) else None
            if not url:
                return _status(directory, {'state': 'unavailable', 'reason': 'missing_media_url', 'attempts': attempts})
            if not _media_url(url, self.origin):
                return _status(directory, {'state': 'unsupported', 'reason': 'unsupported_media_url', 'attempts': attempts})
            fd, temp = tempfile.mkstemp(dir=directory, prefix='.download-')
            digest = hashlib.sha256(); size = 0
            with os.fdopen(fd, 'wb') as output, self._open(url) as response:
                while True:
                    chunk = response.read(min(65536, LIMIT + 1 - size))
                    if not chunk: break
                    size += len(chunk)
                    if size > LIMIT:
                        return _status(directory, {'state': 'unavailable', 'reason': 'too_large', 'attempts': attempts})
                    output.write(chunk); digest.update(chunk)
                if not size:
                    return _status(directory, {'state': 'unavailable', 'reason': 'empty_file', 'attempts': attempts})
                expected = media.get('filesize')
                if type(expected) is int and expected >= 0 and expected != size:
                    return _status(directory, {'state': 'error', 'reason': 'size_mismatch', 'attempts': attempts})
                output.flush(); os.fsync(output.fileno())
            prepared = {'state': 'pending', 'publication_pending': True, 'size': size,
                        'sha256': digest.hexdigest(), 'mime': media.get('mimetype'),
                        'original_name': media.get('filename'), 'attempts': attempts}
            _status(directory, prepared)
            os.link(temp, final); _sync_dir(directory)
            return _status(directory, {k: v for k, v in {**prepared, 'state': 'saved'}.items() if k != 'publication_pending'})
        except HTTPError as e:
            return _status(directory, {'state': 'unavailable' if e.code in (404, 410) else 'error',
                                       'reason': 'not_found' if e.code in (404, 410) else 'http_error', 'attempts': attempts})
        except (OSError, URLError, ValueError, TypeError, json.JSONDecodeError):
            if final.exists():
                raise  # Preserve the durable publication evidence for recovery.
            return _status(directory, {'state': 'error', 'reason': 'download_error', 'attempts': attempts})
        finally:
            if temp and os.path.exists(temp): os.unlink(temp)


def main():
    import argparse
    parser = argparse.ArgumentParser(description='Retry one committed WAHA media event')
    parser.add_argument('--archive', required=True)
    parser.add_argument('--origin', required=True)
    parser.add_argument('--event', required=True, help='committed metadata JSON in archive/_события')
    args = parser.parse_args()
    state = Downloader(args.archive, args.origin, os.environ.get('WAHA_API_KEY')).fetch(args.event, retry=True)
    # Do not print names, identifiers or URLs.
    print(json.dumps({'state': state.get('state'), 'reason': state.get('reason')}, ensure_ascii=False))


if __name__ == '__main__': main()
