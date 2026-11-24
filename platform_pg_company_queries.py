"""Protected v3 company queries for the PostgreSQL agent boundary."""
import asyncio
import base64
from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
import re
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import UUID

from sqlalchemy import text

from trading import valid_inn
from web_http import encode_json_response


COMMANDS = frozenset(("company-find", "company-dadata-lookup", "company-dadata-suggest", "company-dadata-details"))
DADATA_URL = "https://suggestions.dadata.ru/suggestions/api/4_1/rs/findById/party"
DADATA_SUGGEST_URL = "https://suggestions.dadata.ru/suggestions/api/4_1/rs/suggest/party"
MAX_RESPONSE_BYTES = 1_000_000
IDENTIFIERS = {
    "inn": re.compile(r"(?:[0-9]{10}|[0-9]{12})"),
    "kpp": re.compile(r"[0-9]{9}"),
    "ogrn": re.compile(r"(?:[0-9]{13}|[0-9]{15})"),
}


class ResultTooLarge(ValueError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _json_bytes(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()

def _reject_nonfinite(_):
    raise ValueError('non-finite JSON number')


def _identifier(key, value):
    return isinstance(value, str) and bool(IDENTIFIERS[key].fullmatch(value))


def _is_uuid(value):
    try:
        return isinstance(value, str) and str(UUID(value)) == value.lower()
    except ValueError:
        return False


def _read_provider(inn, token):
    request = Request(DADATA_URL, data=_json_bytes({"query": inn, "count": 100}), headers={
        "Content-Type": "application/json", "Accept": "application/json", "Authorization": f"Token {token}",
    })
    # The token is scoped to this provider. Never forward it to a redirect or inherited proxy.
    with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=8) as response:
        return response.read(MAX_RESPONSE_BYTES + 1)


def _read_suggestions(query, token):
    request = Request(DADATA_SUGGEST_URL, data=_json_bytes({"query": query, "count": 20}), headers={
        "Content-Type": "application/json", "Accept": "application/json", "Authorization": f"Token {token}",
    })
    with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=8) as response:
        return response.read(MAX_RESPONSE_BYTES + 1)

def _read_details(identifiers, token):
    payload = {'query': identifiers['inn'] or identifiers['ogrn'], 'count': 100}
    if identifiers['kpp']:
        payload['kpp'] = identifiers['kpp']
    request = Request(DADATA_URL, data=_json_bytes(payload), headers={
        'Content-Type': 'application/json', 'Accept': 'application/json', 'Authorization': f'Token {token}',
    })
    with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=8) as response:
        return response.read(MAX_RESPONSE_BYTES + 1)


def _normalize_candidate(suggestion):
    if not isinstance(suggestion, dict) or not isinstance(suggestion.get("data"), dict):
        raise ValueError("invalid candidate")
    data = suggestion["data"]
    raw_name = data.get("name")
    if raw_name is not None and not isinstance(raw_name, dict):
        raise ValueError("invalid candidate name")
    raw_name = (raw_name or {}).get("full_with_opf") or (raw_name or {}).get("short_with_opf")
    name = raw_name if isinstance(raw_name, str) and raw_name.strip() and len(raw_name) <= 512 else None
    result = {"name": name}
    for key in IDENTIFIERS:
        value = data.get(key)
        result[key] = value if _identifier(key, value) else None
    return result


def lookup(data, token, *, read_provider=_read_provider, now=None):
    # Validate before opening a connection and pass only the required INN to DaData.
    if (set(data) != {"kind", "schema_version", "request_id", "identifiers"}
            or data["kind"] != "dadata_lookup_request" or data["schema_version"] != 3
            or not _is_uuid(data["request_id"])):
        raise ValueError("invalid DaData lookup")
    identifiers = data["identifiers"]
    if (not isinstance(identifiers, dict) or set(identifiers) != IDENTIFIERS.keys()
            or not valid_inn(identifiers["inn"])
            or any(value is not None and not _identifier(key, value) for key, value in identifiers.items())):
        raise ValueError("invalid company identifiers")

    return _provider_result(data['request_id'], identifiers['inn'], token, read_provider, now)


def suggest(data, token, *, read_provider=_read_suggestions, now=None):
    if (not isinstance(data, dict) or set(data) != {'kind', 'schema_version', 'request_id', 'query'}
            or data['kind'] != 'dadata_suggest_request' or data['schema_version'] != 3
            or not _is_uuid(data['request_id']) or not isinstance(data['query'], str)
            or not data['query'].strip() or len(data['query']) > 512):
        raise ValueError('invalid DaData suggest')
    return _provider_result(data['request_id'], data['query'].strip(), token, read_provider, now, limit=20)


def details(data, token, *, read_provider=_read_details, now=None):
    """Read full provider records matching the explicitly selected identifiers."""
    if (not isinstance(data, dict) or set(data) != {'kind', 'schema_version', 'request_id', 'identifiers'}
            or data['kind'] != 'dadata_details_request' or data['schema_version'] != 3
            or not _is_uuid(data['request_id'])):
        raise ValueError('invalid DaData details request')
    identifiers = data['identifiers']
    if (not isinstance(identifiers, dict) or set(identifiers) != IDENTIFIERS.keys()
            or not (identifiers['inn'] or identifiers['ogrn'])
            or any(value is not None and not _identifier(key, value) for key, value in identifiers.items())):
        raise ValueError('invalid company identifiers')
    checked_at = (now or datetime.now(timezone.utc)).isoformat()
    def result(state, candidates=(), error=None, possibly_truncated=False):
        return {'kind': 'dadata_details_response', 'schema_version': 3, 'request_id': data['request_id'],
                'provider': 'dadata', 'state': state, 'checked_at': checked_at,
                'candidates': list(candidates), 'error_code': error, 'possibly_truncated': possibly_truncated}
    if not token:
        return result('unavailable', error='authentication')
    try:
        raw = read_provider(identifiers, token)
        if len(raw) > MAX_RESPONSE_BYTES:
            return result('error', error='result_too_large')
        payload = json.loads(raw.decode('utf-8'), parse_constant=_reject_nonfinite)
        if not isinstance(payload, dict) or not isinstance(payload.get('suggestions'), list) or len(payload['suggestions']) > 100:
            return result('error', error='invalid_response')
        candidates = []
        for item in payload['suggestions']:
            candidate = _normalize_candidate(item)
            if all(value is None or candidate[key] == value for key, value in identifiers.items()):
                candidates.append({**candidate, 'data': item['data'],
                                   'provider_fields': {key: value for key, value in item.items() if key != 'data'}})
        response = result('ok' if candidates else 'not_found', candidates,
                          possibly_truncated=len(payload['suggestions']) == 100)
        if len(encode_json_response(response)) > MAX_RESPONSE_BYTES:
            return result('error', error='result_too_large')
        return response
    except HTTPError as exc:
        code = {401: 'authentication', 403: 'forbidden', 429: 'rate_limited'}.get(exc.code, 'upstream')
        exc.close()
        return result('unavailable', error=code)
    except TimeoutError:
        return result('unavailable', error='timeout')
    except URLError as exc:
        return result('unavailable', error='timeout' if isinstance(exc.reason, TimeoutError) else 'network')
    except OSError:
        return result('unavailable', error='network')
    except (ValueError, RecursionError, UnicodeDecodeError):
        return result('error', error='invalid_response')


def _ogrn_valid(value):
    """Checksum of the ОГРН (13 digits, modulo 11) or ОГРНИП (15 digits, modulo 13)."""
    modulus = 11 if len(value) == 13 else 13
    return int(value[:-1]) % modulus % 10 == int(value[-1])


def parse_company_query(raw):
    """What the operator typed -> ('inn'|'ogrn', digits). Raises ValueError with the text to show."""
    if not isinstance(raw, str):
        raise ValueError('Введите ИНН (10 или 12 цифр) или ОГРН (13 или 15 цифр)')
    text = raw.strip()
    # Spaces and dashes between digits are common when a number is copied from a document.
    digits = re.sub(r'[\s\-]', '', text)
    if not digits or not digits.isascii() or not digits.isdigit():
        raise ValueError('Введите только цифры: ИНН (10 или 12 цифр) или ОГРН (13 или 15 цифр)')
    if len(digits) in (10, 12):
        if not valid_inn(digits):
            raise ValueError('ИНН не прошёл проверку контрольной суммы: проверьте цифры')
        return 'inn', digits
    if len(digits) in (13, 15):
        if not _ogrn_valid(digits):
            raise ValueError('ОГРН не прошёл проверку контрольной суммы: проверьте цифры')
        return 'ogrn', digits
    raise ValueError(f'В номере {len(digits)} цифр. ИНН — 10 или 12 цифр, ОГРН — 13 или 15 цифр')


def check_company(raw_query, token, *, read_provider=_read_details, now=None):
    """Informational lookup of one company by ИНН or ОГРН; nothing is saved anywhere."""
    from uuid import uuid4
    kind, value = parse_company_query(raw_query)
    identifiers = {'inn': None, 'kpp': None, 'ogrn': None, kind: value}
    reply = details({'kind': 'dadata_details_request', 'schema_version': 3, 'request_id': str(uuid4()),
                     'identifiers': identifiers}, token, read_provider=read_provider, now=now)
    return {'schema_version': 3, 'query': {'kind': kind, 'value': value}, 'state': reply['state'],
            'checked_at': reply['checked_at'], 'error_code': reply['error_code'],
            'possibly_truncated': reply['possibly_truncated'], 'candidates': reply['candidates']}


def _provider_result(request_id, query, token, read_provider, now, limit=100):
    def result(state, candidates=(), error=None):
        return {"kind": "dadata_lookup_response", "schema_version": 3, "request_id": request_id,
                "provider": "dadata", "state": state, "checked_at": (now or datetime.now(timezone.utc)).isoformat(),
                "candidates": list(candidates), "error_code": error}

    if not token:
        return result("unavailable", error="authentication")
    try:
        raw = read_provider(query, token)
        if len(raw) > MAX_RESPONSE_BYTES:
            return result("error", error="invalid_response")
        payload = json.loads(raw.decode("utf-8"))
        if not isinstance(payload, dict) or not isinstance(payload.get("suggestions"), list) or len(payload["suggestions"]) > limit:
            return result("error", error="invalid_response")
        candidates = [_normalize_candidate(item) for item in payload["suggestions"]]
        return result("ok" if candidates else "not_found", candidates)
    except HTTPError as exc:
        code = {401: "authentication", 403: "forbidden", 429: "rate_limited"}.get(exc.code, "upstream")
        exc.close()
        return result("unavailable", error=code)
    except TimeoutError:
        return result("unavailable", error="timeout")
    except URLError as exc:
        return result("unavailable", error="timeout" if isinstance(exc.reason, TimeoutError) else "network")
    except OSError:
        return result("unavailable", error="network")
    except (ValueError, RecursionError):
        return result("error", error="invalid_response")


def _cursor_scope(data, instance_ref):
    return _json_bytes([instance_ref, data["inn"], data["name"], data["limit"]])


def _cursor_signature(cursor_value, scope, key):
    return hmac.new(key, scope + b"\0" + cursor_value, hashlib.sha256).digest()


def _encode_cursor(last_id, scope, key):
    value = str(last_id).encode("ascii")
    return base64.urlsafe_b64encode(value + b"." + _cursor_signature(value, scope, key)).decode("ascii")


def _decode_cursor(cursor, scope, key):
    if cursor is None:
        return 0
    try:
        raw = base64.b64decode(cursor, altchars=b"-_", validate=True)
        value, signature = raw.split(b".", 1)
        if (not re.fullmatch(rb"[1-9][0-9]{0,18}", value)
                or not hmac.compare_digest(signature, _cursor_signature(value, scope, key))):
            raise ValueError("invalid cursor")
        return int(value)
    except (TypeError, ValueError) as error:
        raise ValueError("invalid cursor") from error


async def find(session, data, *, cursor_key):
    if set(data) != {"schema_version", "inn", "name", "cursor", "limit"} or data["schema_version"] != 3:
        raise ValueError("invalid company query")
    inn, name, cursor, limit = (data[k] for k in ("inn", "name", "cursor", "limit"))
    if (inn is None and name is None or inn is not None and not _identifier("inn", inn)
            or name is not None and (not isinstance(name, str) or not name.strip() or len(name) > 512)
            or cursor is not None and (not isinstance(cursor, str) or not 1 <= len(cursor) <= 1024)
            or type(limit) is not int or not 1 <= limit <= 100):
        raise ValueError("invalid company filters")
    instance = (await session.execute(text("SELECT instance_ref FROM platform_instance"))).scalar_one()
    scope = _cursor_scope(data, str(instance))
    after = _decode_cursor(cursor, scope, cursor_key)
    # Filter name using Unicode casefold, matching the existing PostgreSQL directory.
    # Keyset pagination and the streamed query keep memory bounded for wide catalogues.
    statement = """SELECT id, revision, name, inn, inn_status, kpp, ogrn FROM companies
                   WHERE id > :after"""
    params = {"after": after}
    if inn is not None:
        statement += " AND inn = :inn"
        params["inn"] = inn
    result = await session.stream(text(statement + " ORDER BY id"), params)
    items = []
    used = 256
    next_cursor = None
    try:
        async for row in result.mappings():
            if name is not None and name.casefold() not in (row["name"] or "").casefold():
                continue
            item = {"company_id": row["id"], "company_revision": str(row["revision"]), **{
                key: row[key] for key in ("name", "inn", "inn_status", "kpp", "ogrn")
            }}
            size = len(encode_json_response(item)) + 2
            if len(items) == limit or used + size > MAX_RESPONSE_BYTES:
                if not items:
                    raise ResultTooLarge("company row exceeds response limit")
                next_cursor = _encode_cursor(items[-1]["company_id"], scope, cursor_key)
                break
            items.append(item)
            used += size
    finally:
        await result.close()
    return {"schema_version": 3, "items": items, "next_cursor": next_cursor}


async def dispatch(session, command, data):
    if command == "company-find":
        return await find(session, data, cursor_key=os.environ.get("AGENT_API_KEY", "").encode("ascii"))
    if command == "company-dadata-lookup":
        return await asyncio.to_thread(lookup, data, os.environ.get("DADATA_API_KEY", ""))
    if command == "company-dadata-suggest":
        return await asyncio.to_thread(suggest, data, os.environ.get("DADATA_API_KEY", ""))
    if command == "company-dadata-details":
        return await asyncio.to_thread(details, data, os.environ.get("DADATA_API_KEY", ""))
    raise ValueError("unsupported company query")
