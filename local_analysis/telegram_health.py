"""Opt-in, read-only Telegram webhook observations; never expose remote text."""
import datetime as dt
import hashlib
import http.client
import json
import os
import re
import threading
import time

_MAX_BYTES = 16384
_TIMEOUT = 3
_CACHE_SECONDS = 30
_TOKEN = re.compile(r'[0-9]{1,20}:[A-Za-z0-9_-]{1,200}\Z')


class TelegramHealth:
    def __init__(self):
        self.lock = threading.Lock()
        self.cached = None
        self.cache_key = None
        self.cached_at = 0
        self.worker = None

    def read(self):
        token = os.environ.get('TELEGRAM_HEALTH_BOT_TOKEN', '')
        if not token:
            return self._result('not_configured')
        if not _TOKEN.fullmatch(token):
            return self._result('unknown', observed=True)
        key = hashlib.sha256(token.encode()).digest()
        with self.lock:
            if self.cached is not None and key == self.cache_key and time.monotonic() - self.cached_at < _CACHE_SECONDS:
                return self.cached.copy()
            # Never queue another worker while DNS or the remote socket is stuck.
            if self.worker is None:
                self.worker = threading.Thread(target=self._run, args=(token, key), daemon=True)
                self.worker.start()
        return self._result('unknown')

    def _run(self, token, key):
        started = time.monotonic()
        try:
            result = self._probe(token)
            # A socket timeout is per operation, so reject late DNS/slow-read results as stale.
            if time.monotonic() - started > _TIMEOUT:
                result = self._result('unknown', observed=True)
        except Exception:
            result = self._result('unknown', observed=True)
        with self.lock:
            self.cached, self.cache_key, self.cached_at = result, key, time.monotonic()
            self.worker = None

    @staticmethod
    def _result(state, *, observed=False, pending=None, last_error_at=None):
        return {'schema_version': 3, 'state': state, 'observed_at': dt.datetime.now(dt.timezone.utc).isoformat() if observed else None,
                'pending_update_count': pending, 'last_error_at': last_error_at}

    def _probe(self, token):
        connection = None
        try:
            connection = http.client.HTTPSConnection('api.telegram.org', timeout=_TIMEOUT)
            connection.request('GET', '/bot' + token + '/getWebhookInfo', headers={'Accept': 'application/json'})
            response = connection.getresponse()
            if response.status != 200:
                return self._result('unknown', observed=True)
            raw = response.read(_MAX_BYTES + 1)
            if len(raw) > _MAX_BYTES:
                return self._result('unknown', observed=True)
            data = json.loads(raw)
            info = data['result']
            if data.get('ok') is not True or not isinstance(info, dict) or not isinstance(info.get('url'), str):
                return self._result('unknown', observed=True)
            count = info.get('pending_update_count')
            if type(count) is not int or not 0 <= count <= 2147483647:
                return self._result('unknown', observed=True)
            last = info.get('last_error_date')
            if last is not None:
                if type(last) is not int or not 0 <= last <= 253402300799:
                    return self._result('unknown', observed=True)
                last = dt.datetime.fromtimestamp(last, dt.timezone.utc).isoformat()
            state = 'webhook_not_set' if not info['url'] else 'queued' if count else 'past_error' if last else 'empty_queue'
            return self._result(state, observed=True, pending=count, last_error_at=last)
        except Exception:
            return self._result('unknown', observed=True)
        finally:
            if connection is not None:
                try:
                    connection.close()
                except Exception:
                    pass
