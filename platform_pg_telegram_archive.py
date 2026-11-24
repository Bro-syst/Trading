"""Read-only stage-two projection of explicitly registered local archives."""
import base64
import datetime as dt
import fcntl
import hashlib
import importlib.util
import json
import os
import re
import stat
from pathlib import Path
from uuid import UUID, uuid5

MAX_EVENT = 4 * 1024 * 1024
# The ingress limit applies to raw JSON. Parsing and canonicalizing numbers can
# expand it (e.g. 1e15 becomes 1000000000000000.0). Five times the raw limit
# bounds this expansion for Python's finite JSON number rendering; metadata is
# bounded separately. This does not change the collector's ingress limit.
MAX_CANONICAL_EVENT = 5 * MAX_EVENT
MAX_STORED_EVENT = MAX_CANONICAL_EVENT + 65536
MAX_ENTRIES = 200000


class ArchiveError(Exception):
    pass


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate')
        result[key] = value
    return result


def _decode(data):
    return json.loads(data.decode('utf-8'), object_pairs_hook=_object,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError('invalid number')))


def _uuid(value):
    try:
        return isinstance(value, str) and str(UUID(value)) == value
    except (ValueError, TypeError):
        return False


def _tg_id(value):
    return type(value) is int and -(2**63) <= value < 2**63


def _instant(value):
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})', value):
        return None
    try:
        parsed = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
        return value if parsed.tzinfo is not None else None
    except ValueError:
        return None


def _later(a, b):
    if not a:
        return b
    if not b:
        return a
    return max((a, b), key=lambda value: dt.datetime.fromisoformat(value.replace('Z', '+00:00')))


def _observation_order(item):
    received = item['received']
    timestamp = dt.datetime.fromisoformat(received.replace('Z', '+00:00')).timestamp() if received else float('-inf')
    return timestamp, item['update_id']


def _canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8')


def decode_cursor(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,4096}', value):
        raise ValueError('invalid cursor')
    return _decode(base64.b64decode(value + '=' * (-len(value) % 4), altchars=b'-_', validate=True))


def _open_dir(path, *, parent=None):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | getattr(os, 'O_NOFOLLOW', 0), dir_fd=parent)
    if not stat.S_ISDIR(os.fstat(fd).st_mode):
        os.close(fd)
        raise ArchiveError('invalid directory')
    return fd


def _read(dir_fd, name, maximum=MAX_EVENT):
    fd = os.open(name, os.O_RDONLY | os.O_NONBLOCK | getattr(os, 'O_NOFOLLOW', 0), dir_fd=dir_fd)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > maximum:
            raise ArchiveError('invalid archive item')
        with os.fdopen(fd, 'rb', closefd=False) as stream:
            data = stream.read(maximum + 1)
        if len(data) > maximum:
            raise ArchiveError('invalid archive item')
        return _decode(data)
    finally:
        os.close(fd)


def registry():
    path = os.environ.get('TRADING_TELEGRAM_ARCHIVE_REGISTRY')
    if not path:
        return []
    try:
        registry_path = Path(path)
        if not registry_path.is_absolute() or registry_path.is_symlink() or str(registry_path.resolve()) != path:
            raise ArchiveError('invalid registry')
        info = registry_path.stat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_size > 65536:
            raise ArchiveError('invalid registry')
        data = _decode(registry_path.read_bytes())
        if not isinstance(data, dict) or set(data) != {'version', 'archives'} or type(data['version']) is not int or data['version'] != 1 or not isinstance(data['archives'], list):
            raise ArchiveError('invalid registry')
        items, namespaces, physical, roots = [], set(), set(), set()
        for entry in data['archives']:
            if not isinstance(entry, dict) or set(entry) != {'archive_namespace', 'root', 'label', 'role'}:
                raise ArchiveError('invalid registry')
            namespace, root, label, role = (entry[k] for k in ('archive_namespace', 'root', 'label', 'role'))
            if not _uuid(namespace) or namespace in namespaces or not isinstance(root, str) or not Path(root).is_absolute() or not isinstance(label, str) or not label or role not in ('active', 'historical'):
                raise ArchiveError('invalid registry')
            root_path = Path(root)
            if root_path.is_symlink() or str(root_path.resolve()) != root or root in roots:
                raise ArchiveError('invalid registry')
            roots.add(root)
            namespaces.add(namespace)
            available = False
            try:
                fd = _open_dir(root)
                try:
                    st = os.fstat(fd)
                    identity = (st.st_dev, st.st_ino)
                    if identity in physical:
                        raise ArchiveError('duplicate archive')
                    physical.add(identity)
                    available = True
                finally:
                    os.close(fd)
            except OSError:
                pass
            items.append({**entry, 'access': 'available' if available else 'unavailable'})
        if sum(item['role'] == 'active' for item in items) > 1:
            raise ArchiveError('multiple active archives')
        return items
    except (OSError, ValueError, TypeError, UnicodeError):
        raise ArchiveError('registry unavailable') from None


def _chat_message(update):
    for kind in ('message', 'edited_message', 'channel_post', 'edited_channel_post'):
        if kind in update:
            value = update[kind]
            if (not isinstance(value, dict) or not isinstance(value.get('chat'), dict)
                    or not _tg_id(value['chat'].get('id')) or value['chat']['id'] == 0
                    or not _tg_id(value.get('message_id')) or value['message_id'] <= 0):
                raise ArchiveError('invalid chat observation')
            return value
    return None


def _identity(root_fd, event, namespace, bot_id):
    identity = event.get('collector_identity')
    unknown = {'identity': 'unknown', 'archive_namespace': namespace, 'observer_bot_id': None,
               'run_id': None, 'observation_id': None, 'confirmed_at': None}
    if not isinstance(identity, dict) or set(identity) != {'archive_namespace', 'bot_id', 'run_id'}:
        return unknown
    if identity['archive_namespace'] != namespace or not _uuid(identity['run_id']) or not isinstance(identity['bot_id'], str) or not re.fullmatch(r'[1-9][0-9]{0,18}', identity['bot_id']) or int(identity['bot_id']) >= 2**63:
        return unknown
    try:
        state = _open_dir('_состояние', parent=root_fd)
        try:
            metadata = _read(state, 'collector-identity.json', 65536)
            runs = _open_dir('подтверждённые-запуски', parent=state)
            try:
                run = _read(runs, identity['run_id'] + '.json', 65536)
            finally:
                os.close(runs)
        finally:
            os.close(state)
        if metadata != {'archive_namespace': namespace, 'bot_id': identity['bot_id']} or not isinstance(run, dict) or any(run.get(k) != v for k, v in identity.items()) or run.get('evidence') != 'collector_get_me' or not _instant(run.get('confirmed_at')):
            return unknown
        observed = identity['bot_id']
        state = 'unknown' if bot_id is None else ('confirmed' if bot_id == observed else 'mismatch')
        return {'identity': state, 'archive_namespace': namespace, 'observer_bot_id': observed,
                'run_id': identity['run_id'], 'observation_id': str(uuid5(UUID(namespace), 'version:' + str(event['update']['update_id']))),
                'confirmed_at': run['confirmed_at']}
    except (OSError, ValueError, TypeError, KeyError, UnicodeError, ArchiveError):
        return unknown


def _scan(item, bot_id):
    root = _open_dir(item['root'])
    try:
        try:
            events = _open_dir('_события', parent=root)
        except FileNotFoundError:
            return []
        try:
            names = os.listdir(events)
            if len(names) > MAX_ENTRIES:
                raise ArchiveError('archive too large')
            records, original_updates = {}, {}
            for name in names:
                if not re.fullmatch(r'[0-9]+\.json', name):
                    continue
                event = _read(events, name, MAX_STORED_EVENT)
                if not isinstance(event, dict) or not isinstance(event.get('update'), dict):
                    raise ArchiveError('invalid envelope')
                update = event['update']
                if len(_canonical(update)) > MAX_CANONICAL_EVENT:
                    raise ArchiveError('update too large')
                if not _tg_id(update.get('update_id')) or update['update_id'] < 0 or name != str(update['update_id']) + '.json':
                    raise ArchiveError('invalid update')
                original_updates[update['update_id']] = update
                msg = _chat_message(update)
                if msg is None:
                    continue
                chat = msg['chat']
                chat_id = chat['id']
                title = chat.get('title') or ' '.join(v for v in (chat.get('first_name'), chat.get('last_name')) if isinstance(v, str)) or chat.get('username')
                if title is not None and not isinstance(title, str):
                    raise ArchiveError('invalid title')
                kind = chat.get('type') if chat.get('type') in ('group', 'supergroup', 'private') else 'other' if chat.get('type') in ('channel',) else 'unknown'
                received = _instant(event.get('received_at'))
                provenance = _identity(root, event, item['archive_namespace'], bot_id)
                candidate = {'id': chat_id, 'title': title or None, 'type': kind, 'received': received,
                             'update_id': update['update_id'], 'provenance': provenance, 'conflict': False,
                             'observed_received': received if provenance['identity'] == 'confirmed' else None}
                prior = records.get(chat_id)
                chosen = candidate if prior is None or _observation_order(candidate) > _observation_order(prior) else prior
                if prior:
                    chosen['observed_received'] = _later(prior['observed_received'], candidate['observed_received'])
                if prior and prior['provenance']['identity'] == 'confirmed' and provenance['identity'] != 'confirmed':
                    chosen['provenance'] = prior['provenance']
                elif prior and provenance['identity'] == 'confirmed' and prior['provenance']['identity'] != 'confirmed':
                    chosen['provenance'] = provenance
                records[chat_id] = chosen
            try:
                state_fd = _open_dir('_состояние', parent=root)
                try:
                    conflict_fd = _open_dir('конфликты', parent=state_fd)
                    try:
                        conflict_names = os.listdir(conflict_fd)
                        if len(conflict_names) > MAX_ENTRIES:
                            raise ArchiveError('archive too large')
                        for name in conflict_names:
                            if not re.fullmatch(r'[0-9]+-[a-f0-9]{64}\.json', name):
                                continue
                            proof = _read(conflict_fd, name, MAX_STORED_EVENT)
                            if not isinstance(proof, dict) or not _tg_id(proof.get('update_id')) or proof['update_id'] not in original_updates or not isinstance(proof.get('update'), dict):
                                raise ArchiveError('invalid conflict')
                            original = original_updates[proof['update_id']]
                            alternative = proof['update']
                            if len(_canonical(alternative)) > MAX_CANONICAL_EVENT:
                                raise ArchiveError('update too large')
                            if (proof.get('original_sha256') != hashlib.sha256(_canonical(original)).hexdigest()
                                    or proof.get('incoming_sha256') != hashlib.sha256(_canonical(alternative)).hexdigest()
                                    or name != f"{proof['update_id']}-{proof['incoming_sha256']}.json"):
                                raise ArchiveError('invalid conflict')
                            for update in (original, alternative):
                                message = _chat_message(update)
                                if message is None:
                                    continue
                                chat = message['chat']
                                chat_id = chat['id']
                                if chat_id not in records:
                                    title = chat.get('title') if isinstance(chat.get('title'), str) else None
                                    records[chat_id] = {'id': chat_id, 'title': title, 'type': 'unknown',
                                                        'received': _instant(proof.get('received_at')), 'update_id': proof['update_id'],
                                                        'provenance': {'identity': 'unknown', 'archive_namespace': item['archive_namespace'],
                                                                       'observer_bot_id': None, 'run_id': None,
                                                                       'observation_id': None, 'confirmed_at': None}, 'conflict': True,
                                                        'observed_received': None}
                                records[chat_id]['conflict'] = True
                    finally:
                        os.close(conflict_fd)
                finally:
                    os.close(state_fd)
            except FileNotFoundError:
                pass
            return list(records.values())
        finally:
            os.close(events)
    finally:
        os.close(root)


def archives(items, bot_id):
    result = []
    for item in items:
        evidence = _run_info(item) if item['access'] == 'available' else None
        observed = evidence['bot_id'] if evidence else None
        result.append({'archive_namespace': item['archive_namespace'], 'bot_id': observed,
                       'label': item['label'], 'role': item['role'], 'access': item['access'], 'history_complete': False})
    return {'items': result}


def _run_info(item):
    try:
        root = _open_dir(item['root'])
        try:
            state = _open_dir('_состояние', parent=root)
            try:
                metadata = _read(state, 'collector-identity.json', 65536)
                runs = _open_dir('подтверждённые-запуски', parent=state)
                try:
                    names = os.listdir(runs)
                    if len(names) > MAX_ENTRIES:
                        raise ArchiveError('too many runs')
                    evidence = []
                    for name in names:
                        if not name.endswith('.json') or not _uuid(name[:-5]):
                            continue
                        run = _read(runs, name, 65536)
                        if (not isinstance(run, dict) or run.get('run_id') != name[:-5]
                                or run.get('archive_namespace') != item['archive_namespace']
                                or run.get('evidence') != 'collector_get_me' or not _instant(run.get('confirmed_at'))
                                or not isinstance(run.get('bot_id'), str) or not re.fullmatch(r'[1-9][0-9]{0,18}', run['bot_id']) or int(run['bot_id']) >= 2**63
                                or metadata != {'archive_namespace': item['archive_namespace'], 'bot_id': run['bot_id']}):
                            raise ArchiveError('invalid run')
                        evidence.append(run)
                    return max(evidence, key=lambda run: dt.datetime.fromisoformat(run['confirmed_at'].replace('Z', '+00:00'))) if evidence else None
                finally:
                    os.close(runs)
            finally:
                os.close(state)
        finally:
            os.close(root)
    except (OSError, ValueError, TypeError, UnicodeError, ArchiveError):
        return None


def collector_status(items, bot_id):
    active = next((item for item in items if item['role'] == 'active'), None)
    if active is None:
        return {'archive_namespace': None, 'archive_access': 'unconfigured', 'identity': 'unknown',
                'observer_bot_id': None, 'identity_evidence': None, 'evidence_at': None,
                'webhook': 'unknown', 'receiving': 'unknown', 'last_observed_at': None,
                'history_complete': False, 'limitations': []}
    result = {'archive_namespace': active['archive_namespace'], 'archive_access': active['access'],
              'identity': 'unknown', 'observer_bot_id': None, 'identity_evidence': None, 'evidence_at': None,
              'webhook': 'unknown', 'receiving': 'unknown', 'last_observed_at': None,
              'history_complete': False, 'limitations': []}
    if active['access'] != 'available':
        return result
    evidence = _run_info(active)
    if evidence:
        observed = evidence['bot_id']
        result.update(observer_bot_id=observed, identity_evidence='collector_get_me', evidence_at=evidence['confirmed_at'],
                      identity='unknown' if bot_id is None else 'confirmed' if observed == bot_id else 'mismatch')
    try:
        rows = _scan(active, bot_id)
        timestamps = [row['observed_received'] for row in rows if row['observed_received']]
        if timestamps:
            result.update(receiving='observed', last_observed_at=max(timestamps, key=lambda value: dt.datetime.fromisoformat(value.replace('Z', '+00:00'))))
    except (OSError, ValueError, TypeError, UnicodeError, ArchiveError):
        result['limitations'].append('archive_read_incomplete')
    return result


def _owner_active(item, bot_id):
    root = _open_dir(item['root'])
    try:
        state = _open_dir('_состояние', parent=root)
        try:
            current = _read(state, 'current-run.json', 65536)
            if not isinstance(current, dict) or current.get('archive_namespace') != item['archive_namespace'] or current.get('bot_id') != bot_id or not _uuid(current.get('run_id')):
                return False
            runs = _open_dir('подтверждённые-запуски', parent=state)
            try:
                if _read(runs, current['run_id'] + '.json', 65536) != current or current.get('evidence') != 'collector_get_me' or not _instant(current.get('confirmed_at')):
                    return False
            finally:
                os.close(runs)
        finally:
            os.close(state)
        fd = os.open('.collector-receiver.lock', os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0), dir_fd=root)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                return False
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                # Re-read after checking the lock: a stopped run may have
                # been replaced by a different owner between the two reads.
                state = _open_dir('_состояние', parent=root)
                try:
                    return _read(state, 'current-run.json', 65536) == current
                finally:
                    os.close(state)
            else:
                fcntl.flock(fd, fcntl.LOCK_UN)
                return False
        finally:
            os.close(fd)
    finally:
        os.close(root)


def receiving_guard(items, bot_id):
    """Read independent receiving guards locally, retaining known restrictions."""
    unknown = {'state': 'unknown', 'restrictions': [], 'checked_at': None}
    active = next((item for item in items if item['role'] == 'active' and item['access'] == 'available'), None)
    path = os.environ.get('TRADING_TELEGRAM_COLLECTOR_CONFIG')
    if not path:
        return 'unknown', unknown
    try:
        module_path = Path(__file__).resolve().parent / 'telegram-collector' / 'managed_webhook.py'
        spec = importlib.util.spec_from_file_location('trading_managed_webhook_read', module_path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        if not active:
            raw = module._read_json(path)
            guard_path = raw.get('restore_guard') if isinstance(raw, dict) else None
            if isinstance(guard_path, str) and Path(guard_path).is_absolute():
                guard = module._read_json(guard_path)
                if module.valid_restore_guard(guard) and guard['restore_review'] is True:
                    return 'unknown', {'state': 'unknown', 'restrictions': [{'scope': 'instance', 'reason': 'restore_review'}], 'checked_at': None}
            return 'unknown', unknown
        config = module.load_config(path)
        if config['archive_namespace'] != active['archive_namespace'] or config['archive_root'] != active['root']:
            return 'unknown', unknown
    except Exception:
        return 'unknown', unknown

    incomplete = False
    restrictions = set()
    restore_blocked = False
    guard_known = False
    try:
        marker = module._read_json(Path(config['archive_root']) / '.collector-managed.json')
        marker_valid = marker == {'archive_namespace': config['archive_namespace'], 'bot_id': config['bot_id']}
        if not marker_valid:
            incomplete = True
    except Exception:
        marker_valid = False
        incomplete = True
    try:
        owner_active = _owner_active(active, config['bot_id'])
        if not owner_active:
            incomplete = True
    except (OSError, ValueError, TypeError, UnicodeError, ArchiveError):
        incomplete = True
    try:
        guard = module._read_json(config['restore_guard'])
        if not module.valid_restore_guard(guard):
            incomplete = True
        else:
            guard_known = True
            if guard['restore_review']:
                restore_blocked = True
                restrictions.add(('instance', 'restore_review'))
    except Exception:
        incomplete = True
    webhook = 'unknown'
    try:
        registry = module._read_registry(config['registry'])
        record = registry['bots'].get(config['bot_id'])
        if record is None:
            incomplete = True
            if marker_valid:
                restrictions.add(('instance', 'webhook_unconfirmed'))
        elif record['result'] == 'pending':
            restrictions.add(('instance', 'webhook_unconfirmed'))
        else:
            _, secret = module._inputs(config)
            parameters = {'url': config['endpoint'], 'secret_token': secret,
                          'allowed_updates': config['allowed_updates'], 'drop_pending_updates': False}
            if (record['parameter_hash'] != hashlib.sha256(module._json(parameters)).hexdigest()
                    or record['endpoint'] != config['endpoint']
                    or record['secret_sha256'] != hashlib.sha256(secret.encode('ascii')).hexdigest()):
                restrictions.add(('instance', 'webhook_unconfirmed'))
            elif marker_valid and guard_known and not restore_blocked:
                webhook = 'configured'
    except Exception:
        incomplete = True
    details = [{'scope': scope, 'reason': reason} for scope, reason in sorted(restrictions)]
    if incomplete:
        return webhook, {'state': 'unknown', 'restrictions': details, 'checked_at': None}
    return webhook, {'state': 'restricted' if details else 'clear', 'restrictions': details,
                     'checked_at': dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')}


def candidates(items, bot_id, query):
    allowed = {'q', 'state', 'internal_chat_id', 'scope', 'archive_namespace', 'limit', 'cursor'}
    if set(query) - allowed or any(len(query.getlist(key)) != 1 for key in query):
        raise ValueError('invalid query')
    scope = query.get('scope', 'active')
    state = query.get('state')
    namespace = query.get('archive_namespace')
    limit = query.get('limit', '50')
    if scope not in ('active', 'history', 'all') or state not in (None, 'unbound', 'bound', 'unavailable', 'conflict') or (namespace is not None and not _uuid(namespace)) or not limit.isascii() or not limit.isdigit() or not 1 <= int(limit) <= 100:
        raise ValueError('invalid query')
    internal_id = query.get('internal_chat_id')
    if internal_id is not None and (not internal_id.isascii() or not internal_id.isdigit() or not 0 < int(internal_id) <= 2**53 - 1):
        raise ValueError('invalid query')
    filters = {'scope': scope, 'state': state, 'archive_namespace': namespace, 'q': query.get('q', ''), 'internal_chat_id': internal_id, 'limit': int(limit)}
    selected = [item for item in items if (scope == 'all' or item['role'] == ('active' if scope == 'active' else 'historical')) and (namespace is None or item['archive_namespace'] == namespace)]
    if not selected or any(item['access'] != 'available' for item in selected):
        raise ArchiveError('archive unavailable')
    rows = []
    try:
        for item in selected:
            for source in _scan(item, bot_id):
                provenance = source['provenance']
                candidate = {'binding_id': str(uuid5(UUID(item['archive_namespace']), 'chat:' + str(source['id']))),
                             'current_link': None, 'historical_links': [], 'lifecycle': item['role'],
                             'bot_id': provenance['observer_bot_id'] if provenance['identity'] == 'confirmed' else None,
                             'telegram_chat_id': str(source['id']), 'telegram_title': source['title'],
                             'internal_chat_id': None, 'internal_name': None, 'chat_type': source['type'],
                             'recipient': False, 'source': False, 'revision': '', 'provenance': provenance,
                             'state': 'conflict' if source['conflict'] else 'unbound', 'send_capability': 'unknown', 'last_seen_at': source['received']}
                candidate['revision'] = hashlib.sha256(_canonical(candidate)).hexdigest()
                if internal_id is None and (state is None or state == candidate['state']) and (not filters['q'] or filters['q'].casefold() in (candidate['telegram_title'] or '').casefold()):
                    rows.append(candidate)
    except (OSError, ValueError, TypeError, KeyError, UnicodeError):
        raise ArchiveError('archive unavailable') from None
    rows.sort(key=lambda row: (row['telegram_title'] or '', row['telegram_chat_id'], row['binding_id']))
    fingerprint = hashlib.sha256(_canonical(rows)).hexdigest()
    offset = 0
    cursor = query.get('cursor')
    if cursor is not None:
        try:
            token = decode_cursor(cursor)
            if not isinstance(token, dict) or set(token) != {'filters', 'fingerprint', 'offset'} or token['filters'] != filters or token['fingerprint'] != fingerprint or type(token['offset']) is not int or not 0 <= token['offset'] <= len(rows):
                raise ValueError()
            offset = token['offset']
        except (ValueError, TypeError, UnicodeError):
            raise ValueError('invalid_cursor') from None
    end = min(offset + int(limit), len(rows))
    next_cursor = base64.urlsafe_b64encode(_canonical({'filters': filters, 'fingerprint': fingerprint, 'offset': end})).decode().rstrip('=') if end < len(rows) else None
    return {'items': rows[offset:end], 'next_cursor': next_cursor}
