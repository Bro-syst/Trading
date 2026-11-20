#!/usr/bin/env python3
"""Small local client for the optional agent API; credentials stay in environment."""
import argparse
import base64
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit
from urllib.request import Request, HTTPRedirectHandler, build_opener
from urllib.error import HTTPError, URLError


def endpoint(value):
    value = value.strip().rstrip('/')
    if '?' in value or '#' in value:
        raise ValueError('AGENT_API_URL должен быть HTTPS-адресом без параметров')
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        raise ValueError('Неверный адрес API') from None
    if (parts.scheme != 'https' or not parts.hostname or parts.username or parts.password
            or parts.path or parts.query or parts.fragment or not parts.netloc or port == 0):
        raise ValueError('AGENT_API_URL должен быть HTTPS-адресом без пути и учётных данных')
    return value.strip().rstrip('/')


def prepare(args, raw, environ):
    base = endpoint(environ.get('AGENT_API_URL', ''))
    key = environ.get('AGENT_API_KEY', '')
    if not re.fullmatch(r'[A-Za-z0-9_-]{43,128}', key):
        raise ValueError('AGENT_API_KEY отсутствует или имеет неверный формат')
    if not isinstance(raw, dict) or set(raw) != {'command', 'payload'} or not isinstance(raw['payload'], dict):
        raise ValueError('Ожидается JSON с полями command и payload')
    if not isinstance(raw['command'], str):
        raise ValueError('Команда должна быть строкой')
    if getattr(args, 'output', None) and (args.mode != 'query' or raw['command'] not in ('document-read', 'source-read')):
        raise ValueError('--output доступен только для чтения файла')
    if args.mode == 'query' and raw['command'] in ('document-read', 'source-read') and not getattr(args, 'output', None):
        raise ValueError('Для чтения файла укажите новый локальный путь через --output')
    if args.mode == 'query' and args.operation_id:
        raise ValueError('--operation-id нужен только для записи')
    payload = dict(raw['payload'])
    if args.attach:
        if args.mode != 'execute' or raw['command'] not in ('document-upload', 'ingest-attachment'):
            raise ValueError('Вложения доступны только для document-upload и ingest-attachment')
        if (raw['command']=='document-upload' and 'files' in payload) or (raw['command']=='ingest-attachment' and (len(args.attach)!=1 or 'name' in payload or 'data' in payload)):
            raise ValueError('Для исходного вложения нужен один файл; поля файла не должны быть заданы вручную')
        if len(args.attach) > 10:
            raise ValueError('Можно приложить до 10 файлов')
        files, total = [], 0
        for name in args.attach:
            path = Path(name).expanduser()
            if not path.is_file() or path.stat().st_size > 10 * 1024 * 1024:
                raise ValueError('Файл отсутствует или превышает 10 МиБ')
            with path.open('rb') as stream:
                data = stream.read(10 * 1024 * 1024 + 1)
            total += len(data)
            if not data or len(data) > 10 * 1024 * 1024 or total > 20 * 1024 * 1024:
                raise ValueError('Файл пуст или превышен лимит файлов')
            files.append({'name': path.name, 'data': base64.b64encode(data).decode('ascii')})
        if raw['command']=='document-upload': payload['files'] = files
        else: payload.update(files[0])
    raw = {'command': raw['command'], 'payload': payload}
    headers = {'Authorization': 'Bearer ' + key, 'Accept': 'application/json', 'Content-Type': 'application/json', 'User-Agent': 'TradingAgent/1.0'}
    cf_id, cf_secret = environ.get('CF_ACCESS_CLIENT_ID', ''), environ.get('CF_ACCESS_CLIENT_SECRET', '')
    if bool(cf_id) != bool(cf_secret):
        raise ValueError('Для Cloudflare Access нужны одновременно CF_ACCESS_CLIENT_ID и CF_ACCESS_CLIENT_SECRET')
    if cf_id:
        if not all(re.fullmatch(r'[\x21-\x7e]{1,256}', v) for v in (cf_id, cf_secret)):
            raise ValueError('Неверный формат Cloudflare Access')
        headers.update({'CF-Access-Client-Id': cf_id, 'CF-Access-Client-Secret': cf_secret})
    if args.mode == 'execute':
        if not args.operation_id or not re.fullmatch(r'[A-Za-z0-9_-]{16,128}', args.operation_id):
            raise ValueError('Для записи нужен постоянный --operation-id из 16–128 букв, цифр, - или _')
        headers['Idempotency-Key'] = args.operation_id
    return Request(base + '/agent/v1/' + args.mode, json.dumps(raw, ensure_ascii=False).encode(), headers, method='POST')


def redact(value, secret):
    if isinstance(value, str):
        secrets = secret if isinstance(secret, (list, tuple)) else [secret]
        for item in secrets:
            if item: value = value.replace(item, '[СКРЫТО]')
        return value
    if isinstance(value, list):
        return [redact(item, secret) for item in value]
    if isinstance(value, dict):
        return {redact(k, secret): redact(v, secret) for k, v in value.items()}
    return value


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise HTTPError(req.full_url, code, 'Redirect refused', headers, fp)


def main():
    parser = argparse.ArgumentParser(description='Агентский API: JSON из stdin, ключ и адрес из окружения')
    parser.add_argument('mode', choices=['query', 'execute'])
    parser.add_argument('--input-file', help='Прочитать JSON из файла UTF-8 вместо stdin')
    parser.add_argument('--operation-id', help='Стабильный идентификатор записи для безопасного повтора')
    parser.add_argument('--attach', action='append', default=[], help='Локальный файл для загрузки; для ingest-attachment — один')
    parser.add_argument('--output', help='Сохранить прочитанный через document-read/source-read файл в новый локальный путь')
    args = parser.parse_args()
    try:
        if args.input_file:
            with Path(args.input_file).expanduser().open('r', encoding='utf-8-sig') as stream: payload=json.load(stream)
        else: payload=json.load(sys.stdin)
        req = prepare(args, payload, os.environ)
        with build_opener(NoRedirect()).open(req, timeout=30) as response:
            result = json.load(response)
        if args.output:
            if args.mode != 'query' or payload.get('command') not in ('document-read', 'source-read') or not isinstance(result,dict) or not isinstance(result.get('data'),str):
                raise ValueError('--output доступен только для чтения файла')
            import binascii, hashlib
            try: contents = base64.b64decode(result['data'], validate=True)
            except (ValueError, binascii.Error): raise ValueError('Некорректный файл в ответе') from None
            if len(contents)>10*1024*1024 or hashlib.sha256(contents).hexdigest()!=result.get('sha256'):
                raise ValueError('Контрольная сумма или размер полученного файла не совпадают')
            path=Path(args.output).expanduser()
            fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
            try:
                with os.fdopen(fd,'wb') as stream: stream.write(contents)
            except Exception:
                path.unlink(missing_ok=True)
                raise
            result={k:v for k,v in result.items() if k!='data'}
            result['saved_to']=str(path)
        print(json.dumps(redact(result, [os.environ.get(k, '') for k in ('AGENT_API_KEY', 'CF_ACCESS_CLIENT_ID', 'CF_ACCESS_CLIENT_SECRET')]), ensure_ascii=False))
    except HTTPError as exc:
        try: result = json.load(exc)
        except (ValueError, OSError): result = {'error': 'Ошибка сервера'}
        print(json.dumps(redact({'ok': False, 'http_status': exc.code, 'result': result}, [os.environ.get(k, '') for k in ('AGENT_API_KEY', 'CF_ACCESS_CLIENT_ID', 'CF_ACCESS_CLIENT_SECRET')]), ensure_ascii=False))
        return 1
    except (ValueError, OSError, URLError, json.JSONDecodeError) as exc:
        # No auth headers or input content are included in this diagnostic.
        print(json.dumps(redact({'ok': False, 'error': str(exc)}, [os.environ.get(k, '') for k in ('AGENT_API_KEY', 'CF_ACCESS_CLIENT_ID', 'CF_ACCESS_CLIENT_SECRET')]), ensure_ascii=False))
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
