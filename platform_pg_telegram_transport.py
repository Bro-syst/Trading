"""Bot API transport; test override accepts loopback only and never logs tokens."""
import asyncio
import json
import os
import re
import secrets
import urllib.error
import urllib.request
from urllib.parse import urlsplit

import platform_pg_telegram_archive as archive


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


class BotAPI:
    def __init__(self):
        base = os.environ.get('TRADING_TELEGRAM_FAKE_API_BASE')
        if base:
            parsed = urlsplit(base)
            if (os.environ.get('TRADING_TELEGRAM_CLOSED_TEST') != '1' or parsed.scheme != 'http'
                    or parsed.hostname != '127.0.0.1' or parsed.port is None or parsed.username is not None
                    or parsed.password is not None or parsed.path not in ('', '/') or parsed.query or parsed.fragment):
                raise ValueError('invalid fake endpoint')
            self.base = base.rstrip('/')
        else:
            self.base = 'https://api.telegram.org'
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())

    def _request(self, token, method, body, content_type):
        if (not isinstance(token, str) or not re.fullmatch(r'[A-Za-z0-9_:-]{1,256}', token)
                or method not in ('getChat', 'sendMessage', 'sendDocument')):
            raise ValueError('invalid request')
        request = urllib.request.Request(self.base + '/bot' + token + '/' + method, data=body,
                                         headers={'Content-Type': content_type}, method='POST')
        try:
            with self.opener.open(request, timeout=15) as response:
                status, raw = response.status, response.read(65537)
        except urllib.error.HTTPError as exc:
            status, raw = exc.code, exc.read(65537)
        if len(raw) > 65536:
            return {'trusted': False}
        try:
            parsed = archive._decode(raw)
        except (ValueError, UnicodeError, TypeError):
            return {'trusted': False}
        if not isinstance(parsed, dict):
            return {'trusted': False}
        if parsed.get('ok') is True and status != 200:
            return {'trusted': False}
        if parsed.get('ok') is False and parsed.get('error_code') != status:
            return {'trusted': False}
        return {'trusted': True, 'body': parsed}

    async def check(self, token, chat_id):
        body = json.dumps({'chat_id': chat_id}, separators=(',', ':')).encode('utf-8')
        result = await asyncio.to_thread(self._request, token, 'getChat', body, 'application/json')
        value = result.get('body', {}) if result.get('trusted') else {}
        chat = value.get('result')
        return (value.get('ok') is True and isinstance(chat, dict) and type(chat.get('id')) is int
                and str(chat['id']) == chat_id and chat.get('type') in ('private', 'group', 'supergroup'))

    async def send(self, token, chat_id, part, attachment):
        if part['kind'] == 'text':
            body = json.dumps({'chat_id': chat_id, 'text': part['text']}, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
            return await asyncio.to_thread(self._request, token, 'sendMessage', body, 'application/json')
        if part['kind'] not in ('file', 'file_caption') or not isinstance(attachment, bytes) or not part.get('file'):
            raise ValueError('invalid part')
        boundary = 'trading-' + secrets.token_hex(16)
        lines = []
        def field(name, value):
            lines.append(('--' + boundary + '\r\nContent-Disposition: form-data; name="' + name + '"\r\n\r\n').encode())
            lines.append(value.encode('utf-8') + b'\r\n')
        field('chat_id', chat_id)
        if part['kind'] == 'file_caption':
            field('caption', part['text'])
        name = part['file']['name'].replace('\\', '_').replace('"', '_')
        mime = part['file']['mime_type'] or 'application/octet-stream'
        lines.append(('--' + boundary + '\r\nContent-Disposition: form-data; name="document"; filename="' + name + '"\r\n'
                      + 'Content-Type: ' + mime + '\r\n\r\n').encode('utf-8'))
        lines.append(attachment + b'\r\n')
        lines.append(('--' + boundary + '--\r\n').encode())
        return await asyncio.to_thread(self._request, token, 'sendDocument', b''.join(lines), 'multipart/form-data; boundary=' + boundary)
