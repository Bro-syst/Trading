"""Configured agent endpoint and chat mapping using the existing Agent API."""
import base64
from hashlib import sha256
import hmac
import re
from urllib.parse import urlsplit

from .submission import AgentTarget, DefiniteRejection, UnknownReply, canonical


class TargetClient:
    def __init__(self, agent):
        self.agent = agent

    def _status(self):
        self.agent.verify()
        result = self.agent.query('status', {})
        chats = result.get('chats')
        if not isinstance(chats, list):
            raise UnknownReply()
        return chats

    def chats(self, query='', cursor=None, limit=50):
        if not isinstance(query, str) or len(query) > 256 or type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError('invalid chat query')
        scope = canonical([self.agent.instance_ref, query, limit])
        start = 0
        if cursor is not None:
            try:
                raw = base64.b64decode(cursor, altchars=b'-_', validate=True)
                value, signature = raw.split(b'.', 1)
                expected = hmac.digest(self.agent._key.encode(), scope + b'\0' + value, 'sha256')
                if not re.fullmatch(rb'[1-9][0-9]{0,18}', value) or not hmac.compare_digest(signature, expected):
                    raise ValueError('invalid cursor')
                start = int(value)
            except (TypeError, ValueError):
                raise ValueError('invalid cursor') from None
        found = []
        rows = self._status()
        if any(not isinstance(row, dict) or type(row.get('id')) is not int
               or not isinstance(row.get('name'), str) or row.get('platform') not in (None, 'telegram', 'whatsapp')
               for row in rows):
            raise UnknownReply()
        for row in sorted(rows, key=lambda item: item['id']):
            if row['id'] <= start or query.casefold() not in row['name'].casefold():
                continue
            found.append(row)
        page = found[:limit]
        result = []
        for row in page:
            revision = self.agent.query('entity-version', {'entity': 'chat', 'id': row['id']})
            if revision.get('id') != row['id'] or not isinstance(revision.get('version'), str):
                raise UnknownReply()
            result.append({'id': row['id'], 'name': row['name'], 'platform': row['platform'] or 'unknown',
                           'revision': revision['version']})
        next_cursor = None
        if len(found) > limit:
            value = str(page[-1]['id']).encode()
            signature = hmac.digest(self.agent._key.encode(), scope + b'\0' + value, 'sha256')
            next_cursor = base64.urlsafe_b64encode(value + b'.' + signature).decode()
        return {'schema_version': 3, 'items': result, 'next_cursor': next_cursor}

    def chat(self, chat_id):
        for row in self._status():
            if not isinstance(row, dict):
                raise UnknownReply()
            if row.get('id') == chat_id:
                if not isinstance(row.get('name'), str) or row.get('platform') not in (None, 'telegram', 'whatsapp'):
                    break
                revision = self.agent.query('entity-version', {'entity': 'chat', 'id': chat_id})
                if revision.get('id') != chat_id or not isinstance(revision.get('version'), str):
                    break
                return {'id': chat_id, 'name': row['name'], 'platform': row['platform'] or 'unknown',
                        'revision': revision['version'], 'instance_ref': self.agent.instance_ref}
        raise DefiniteRejection('not_found')

    def company(self, instance_ref, company_id, identity):
        from .store import Fault
        inn = identity.get('inn')
        name = identity.get('name')
        if inn and re.fullmatch(r'(?:[0-9]{10}|[0-9]{12})', inn):
            name = None
        else:
            inn = None
        if inn is None and not name:
            raise Fault(422, 'invalid_input')
        cursor = None
        seen = set()
        for _ in range(10):
            result = self.agent.checked_query(instance_ref, 'company-find', {
                'schema_version': 3, 'inn': inn, 'name': name, 'cursor': cursor, 'limit': 100,
            })
            for row in result['items']:
                if row['company_id'] == company_id:
                    return {'id': company_id, 'revision': row['company_revision'],
                            **{field: row[field] for field in ('name', 'inn', 'kpp', 'ogrn')}}
            cursor = result['next_cursor']
            if cursor is None:
                break
            if not isinstance(cursor, str) or cursor in seen:
                raise UnknownReply()
            seen.add(cursor)
        raise Fault(409, 'stale_revision')

    def set_mapping(self, namespace, telegram_chat_id, chat_id, expected_revision, reason, local_key):
        self.agent.verify((('source-mapping-list', 1), ('source-mapping-set', 1)))
        data = {'schema_version': 1, 'archive_namespace': str(namespace), 'telegram_chat_id': str(telegram_chat_id)}
        current = self.agent.query('source-mapping-list', data)
        items = current.get('items')
        if current.get('schema_version') != 1 or not isinstance(items, list):
            raise UnknownReply()
        active = [item for item in items if item.get('active') is True]
        if len(active) > 1:
            raise UnknownReply()
        current = active[0] if active else None
        if current is not None and (type(current.get('chat_id')) is not int or not isinstance(current.get('revision'), str)):
            raise UnknownReply()
        payload = {**data, 'chat_id': chat_id, 'expected_revision': expected_revision, 'reason': reason}
        body = canonical({'command': 'source-mapping-set', 'payload': payload})
        key = sha256(canonical([self.agent.instance_ref, local_key, payload])).hexdigest()
        if current and current['chat_id'] == chat_id and current['revision'] == expected_revision:
            return current['revision']
        if current is not None and current['revision'] != expected_revision:
            status = self.agent.query('operation-status', {'idempotency_key': key})
            if (status.get('found') is True and status.get('payload_hash') == sha256(body).hexdigest()
                    and isinstance(status.get('result'), dict) and status['result'].get('chat_id') == chat_id
                    and status['result'].get('revision') == current['revision'] and current['chat_id'] == chat_id):
                return current['revision']
            raise DefiniteRejection('stale_revision')
        if current is None and expected_revision is not None:
            raise DefiniteRejection('stale_revision')
        result = self.agent.execute(body, key)
        if (result.get('schema_version') != 1 or result.get('chat_id') != chat_id
                or not isinstance(result.get('revision'), str) or not result['revision']):
            raise UnknownReply()
        return result['revision']


def from_environment(environ):
    origin = environ.get('AGENT_API_URL')
    instance = environ.get('AGENT_INSTANCE_REF')
    key = environ.get('AGENT_API_KEY')
    if not any((origin, instance, key)):
        return None
    if not all((origin, instance, key)):
        raise ValueError('AGENT_API_URL, AGENT_INSTANCE_REF and AGENT_API_KEY must all be set')
    from uuid import UUID
    try:
        instance = str(UUID(instance))
    except ValueError:
        raise ValueError('invalid AGENT_INSTANCE_REF') from None
    parts = urlsplit(origin)
    local_marker = environ.get('AGENT_API_LOCAL_PROXY_HOST')
    if parts.scheme != 'http' and local_marker:
        raise ValueError('local proxy marker requires loopback HTTP')
    access_id, access_secret = environ.get('CF_ACCESS_CLIENT_ID'), environ.get('CF_ACCESS_CLIENT_SECRET')
    if bool(access_id) != bool(access_secret):
        raise ValueError('Cloudflare Access requires both client credentials')
    if access_id and not all(re.fullmatch(r'[\x21-\x7e]{1,256}', value) for value in (access_id, access_secret)):
        raise ValueError('invalid Cloudflare Access credentials')
    access_headers = ({'CF-Access-Client-Id': access_id, 'CF-Access-Client-Secret': access_secret}
                      if access_id else None)
    return TargetClient(AgentTarget(origin, instance, key, local_proxy_host=local_marker, access_headers=access_headers,
                                    enforce_position_contract=True))
