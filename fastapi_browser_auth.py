"""Browser session routes shared by the SQLite and PostgreSQL cabinets."""
import hashlib
import hmac
import json
from http.cookies import SimpleCookie
from pathlib import Path
import secrets
import time

from fastapi import APIRouter, Request
from starlette.concurrency import run_in_threadpool


def browser_auth(root, port, sessions, session_cookie, session_mode, *, response, read_body):
    router = APIRouter()
    attempts = []

    def session(request):
        cookie = SimpleCookie()
        try:
            cookie.load(request.headers.get('cookie', ''))
            token = cookie[session_cookie].value if session_cookie in cookie else ''
        except Exception:
            return None, ''
        value = sessions.get(token)
        if value and value['expires'] > time.time():
            return value, token
        sessions.pop(token, None)
        return None, token

    @router.get('/api/session')
    async def get_session(request: Request):
        if request.headers.get('host') != f'127.0.0.1:{port}':
            return response(403, {'error': 'Недопустимый адрес'})
        value, _ = session(request)
        return response(200, {'authenticated': bool(value), 'csrf': value['csrf'] if value else None, **session_mode})

    @router.post('/api/login')
    @router.post('/api/logout')
    async def authentication(request: Request):
        if request.headers.get('host') != f'127.0.0.1:{port}' or request.headers.get('origin') != f'http://127.0.0.1:{port}':
            return response(403, {'error': 'Недопустимый источник запроса'})
        try:
            data = await read_body(request)
            if request.url.path == '/api/login':
                now = time.time()
                attempts[:] = [x for x in attempts if x > now-60]
                if len(attempts) >= 5:
                    return response(429, {'error': 'Слишком много попыток; повторите позже'})
                attempts.append(now)
                auth = json.loads((Path(root)/'local-auth.json').read_text())
                password = data.get('password')
                if not isinstance(password, str):
                    raise ValueError('Неверный пароль')
                def verify():
                    return hashlib.scrypt(password.encode(), salt=bytes.fromhex(auth['salt']), n=2**14, r=8, p=1).hex()
                if not hmac.compare_digest(await run_in_threadpool(verify), auth['hash']):
                    return response(401, {'error':'Неверный пароль'})
                attempts.clear()
                token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
                sessions[token] = {'csrf': csrf, 'expires': now+8*3600}
                return response(200, {'authenticated':True, 'csrf':csrf, **session_mode}, {'Set-Cookie':f'{session_cookie}={token}; HttpOnly; SameSite=Strict; Path=/'})
            value, token = session(request)
            if not value:
                return response(401, {'error':'Требуется вход'})
            if not hmac.compare_digest(request.headers.get('x-csrf-token', ''), value['csrf']):
                return response(403, {'error':'Ошибка защиты запроса'})
            sessions.pop(token, None)
            return response(200, {'authenticated':False}, {'Set-Cookie':f'{session_cookie}=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0'})
        except (ValueError, TypeError, KeyError, OSError) as error:
            return response(409, {'error':str(error)})

    return router, session
