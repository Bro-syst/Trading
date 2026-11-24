"""Managed webhook state machine. Only an explicitly configured operator calls apply."""
import base64
import contextlib
import datetime as dt
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
from urllib.parse import urlsplit
from uuid import uuid4
from uuid import UUID


class GuardError(ValueError):
    pass


def _json(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')


def _read_json(path):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise GuardError('invalid protected state')
            result[key] = value
        return result
    try:
        return json.loads(_private_file(path).decode('utf-8'), object_pairs_hook=unique,
                          parse_constant=lambda _: (_ for _ in ()).throw(GuardError('invalid protected state')))
    except (OSError, UnicodeError, ValueError):
        raise GuardError('protected state unavailable') from None


def _private_file(path):
    path = Path(path)
    if not path.is_absolute() or path.is_symlink() or str(path.resolve()) != str(path):
        raise GuardError('invalid protected file')
    try:
        info = path.stat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_size > 65536:
            raise GuardError('invalid protected file')
        return path.read_bytes()
    except OSError:
        raise GuardError('protected file unavailable') from None


def _sync_directory(directory):
    fd = os.open(directory, os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _write(path, data):
    path = Path(path)
    if not path.is_absolute() or path.is_symlink():
        raise GuardError('invalid protected file')
    fd, temp = tempfile.mkstemp(prefix='.webhook-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(_json(data) + b'\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
        _sync_directory(path.parent)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def _timestamp():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')


def _valid_uuid(value):
    try:
        return isinstance(value, str) and str(UUID(value)) == value
    except ValueError:
        return False


def _valid_time(value):
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})', value):
        return False
    try:
        return dt.datetime.fromisoformat(value.replace('Z', '+00:00')).tzinfo is not None
    except ValueError:
        return False


@contextlib.contextmanager
def _lock(path):
    path = Path(path)
    if not path.is_absolute() or path.is_symlink():
        raise GuardError('invalid lock')
    flags = os.O_RDWR | os.O_CREAT | getattr(os, 'O_NOFOLLOW', 0)
    try:
        fd = os.open(path, flags, 0o600)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            os.close(fd)
            raise GuardError('invalid lock')
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            raise GuardError('owner already active') from None
    except OSError:
        raise GuardError('lock unavailable') from None
    try:
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def load_config(path, *, allow_unavailable_archive=False):
    config = _read_json(path)
    required = {'bot_id', 'endpoint', 'allowed_updates', 'token_file', 'secret_file', 'registry', 'lock', 'restore_guard',
                'archive_namespace', 'archive_root'}
    if not isinstance(config, dict) or set(config) != required:
        raise GuardError('invalid configuration')
    bot_id = config['bot_id']
    if not isinstance(bot_id, str) or not re.fullmatch(r'[1-9][0-9]{0,18}', bot_id) or int(bot_id) >= 2**63:
        raise GuardError('invalid bot identity')
    if not isinstance(config['endpoint'], str):
        raise GuardError('invalid endpoint')
    parsed = urlsplit(config['endpoint'])
    if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
        raise GuardError('invalid endpoint')
    allowed = config['allowed_updates']
    valid_updates = {'message', 'edited_message', 'channel_post', 'edited_channel_post'}
    if not isinstance(allowed, list) or not allowed or any(type(item) is not str or item not in valid_updates for item in allowed) or len(set(allowed)) != len(allowed):
        raise GuardError('invalid updates')
    for name in ('token_file', 'secret_file', 'registry', 'lock', 'restore_guard', 'archive_root'):
        if not isinstance(config[name], str) or not Path(config[name]).is_absolute():
            raise GuardError('invalid protected path')
    try:
        if str(UUID(config['archive_namespace'])) != config['archive_namespace']:
            raise ValueError()
    except (ValueError, TypeError, AttributeError):
        raise GuardError('invalid namespace') from None
    root = Path(config['archive_root'])
    if (root.is_symlink() or str(root.resolve()) != str(root)
            or (not root.is_dir() and not (allow_unavailable_archive and not root.exists()))):
        raise GuardError('invalid archive root')
    for name in ('token_file', 'secret_file', 'registry', 'lock', 'restore_guard'):
        if Path(config[name]).resolve().is_relative_to(root):
            raise GuardError('protected state must be outside archive')
    if config['lock'] != config['registry'] + '.lock':
        raise GuardError('invalid registry lock')
    return config


def _inputs(config):
    try:
        token = _private_file(config['token_file']).decode('ascii').strip()
        secret = _private_file(config['secret_file']).decode('ascii').strip()
    except UnicodeError:
        raise GuardError('invalid protected credentials') from None
    if not token or not re.fullmatch(r'[A-Za-z0-9_:-]{1,256}', token):
        raise GuardError('invalid protected credentials')
    try:
        raw = base64.urlsafe_b64decode(secret + '=' * (-len(secret) % 4))
    except (ValueError, base64.binascii.Error):
        raise GuardError('invalid webhook secret') from None
    if not re.fullmatch(r'[A-Za-z0-9_-]{43}', secret) or len(raw) != 32 or base64.urlsafe_b64encode(raw).decode().rstrip('=') != secret:
        raise GuardError('invalid webhook secret')
    return token, secret


def _read_registry(path):
    registry = _read_json(path)
    if not isinstance(registry, dict) or set(registry) != {'version', 'bots'} or type(registry['version']) is not int or registry['version'] != 1 or not isinstance(registry['bots'], dict):
        raise GuardError('invalid registry')
    fields = {'attempt_id', 'result', 'bot_id', 'endpoint', 'secret_sha256', 'parameter_hash',
              'created_at', 'applied_at', 'late_risk'}
    for bot_id, record in registry['bots'].items():
        if (not isinstance(bot_id, str) or not re.fullmatch(r'[1-9][0-9]{0,18}', bot_id) or int(bot_id) >= 2**63
                or not isinstance(record, dict) or set(record) != fields or record['bot_id'] != bot_id
                or record['result'] not in ('pending', 'confirmed') or type(record['late_risk']) is not bool
                or not _valid_uuid(record['attempt_id']) or not isinstance(record['endpoint'], str)
                or not _valid_time(record['created_at'])
                or (record['result'] == 'pending' and record['applied_at'] is not None)
                or (record['result'] == 'confirmed' and not _valid_time(record['applied_at']))
                or any(not isinstance(record[name], str) or not re.fullmatch(r'[a-f0-9]{64}', record[name])
                       for name in ('secret_sha256', 'parameter_hash'))):
            raise GuardError('invalid registry')
    return registry


def valid_restore_guard(guard):
    if not isinstance(guard, dict) or type(guard.get('version')) is not int or type(guard.get('restore_review')) is not bool:
        return False
    if guard['version'] == 1:
        return set(guard) == {'version', 'restore_review'}
    fields = {'version', 'restore_review', 'snapshot_at', 'manifest_sha256'}
    if guard['version'] == 3:
        fields.add('review_id')
    return (guard['version'] in (2, 3) and set(guard) == fields
            and guard['restore_review'] and _valid_time(guard['snapshot_at'])
            and isinstance(guard['manifest_sha256'], str) and re.fullmatch(r'[a-f0-9]{64}', guard['manifest_sha256']) is not None
            and (guard['version'] != 3 or _valid_uuid(guard['review_id'])))


def _state(config):
    registry = _read_registry(config['registry'])
    guard = _read_json(config['restore_guard'])
    if not valid_restore_guard(guard):
        raise GuardError('invalid restore guard')
    if guard['restore_review']:
        raise GuardError('restore review required')
    return registry


def status(config):
    """Read only; no URL, secret, fingerprint, paths, or Telegram calls."""
    try:
        registry = _state(config)
        record = registry['bots'].get(config['bot_id'])
        if record is None:
            return {'state': 'unconfigured', 'late_risk': False}
        if not isinstance(record, dict) or record.get('result') not in ('pending', 'confirmed') or type(record.get('late_risk')) is not bool:
            raise GuardError('invalid registry')
        return {'state': record['result'], 'late_risk': record['late_risk'] or record['result'] == 'pending'}
    except (GuardError, OSError):
        return {'state': 'unknown', 'late_risk': False}


@contextlib.contextmanager
def legacy_guard(registry_path, restore_guard, lock, telegram):
    """Fail closed if management state is absent; check bot before legacy mutation."""
    if not registry_path or not restore_guard or not lock:
        raise GuardError('managed registry unavailable')
    if lock != registry_path + '.lock':
        raise GuardError('invalid registry lock')
    with _lock(lock):
        registry = _state({'registry': registry_path, 'restore_guard': restore_guard})
        identity = telegram.api('getMe', {})
        if (not isinstance(identity, dict) or identity.get('is_bot') is not True
                or type(identity.get('id')) is not int or not 0 < identity['id'] < 2**63):
            raise GuardError('bot identity unavailable')
        if str(identity['id']) in registry['bots']:
            raise GuardError('managed bot requires managed command')
        yield


@contextlib.contextmanager
def receive_guard(config):
    """Serialize each local acceptance with managed webhook changes."""
    with _lock(config['lock']):
        registry = _state(config)
        marker = _read_json(Path(config['archive_root']) / '.collector-managed.json')
        if marker != {'archive_namespace': config['archive_namespace'], 'bot_id': config['bot_id']}:
            raise GuardError('archive management mismatch')
        _, secret = _inputs(config)
        params = {'url': config['endpoint'], 'secret_token': secret,
                  'allowed_updates': config['allowed_updates'], 'drop_pending_updates': False}
        expected = hashlib.sha256(_json(params)).hexdigest()
        record = registry['bots'].get(config['bot_id'])
        if (not record or record['result'] != 'confirmed' or record['parameter_hash'] != expected
                or record['endpoint'] != config['endpoint']
                or record['secret_sha256'] != hashlib.sha256(secret.encode('ascii')).hexdigest()):
            raise GuardError('webhook not confirmed')
        yield


def ensure_archive_marker(config):
    """Mark a managed archive before network use; never unmark on failure."""
    root = Path(config['archive_root'])
    marker = root / '.collector-managed.json'
    expected = {'archive_namespace': config['archive_namespace'], 'bot_id': config['bot_id']}
    with _lock(str(root / '.collector-writer.lock')):
        if marker.exists():
            if _read_json(marker) != expected:
                raise GuardError('archive management mismatch')
            _sync_directory(root)
        else:
            _write(marker, expected)


def _awaiting_review(config, guard, registry, parameter_hash):
    audit_path = config['restore_guard'] + '.reviews'
    audit = _read_json(audit_path)
    if not isinstance(audit, dict) or set(audit) != {'version', 'reviews'} or audit['version'] != 1 or not isinstance(audit['reviews'], list):
        raise GuardError('restore audit unavailable')
    matching = [entry for entry in audit['reviews'] if isinstance(entry, dict) and entry.get('review_id') == guard['review_id']]
    if len(matching) != 1:
        raise GuardError('restore review unavailable')
    review = matching[0]
    if (review.get('manifest_sha256') != guard['manifest_sha256'] or review.get('snapshot_at') != guard['snapshot_at']
            or review.get('bot_id') != config['bot_id'] or review.get('parameter_hash') != parameter_hash
            or not isinstance(review.get('journal'), dict) or review['journal'].get('manifest_sha256') != guard['manifest_sha256']
            or review.get('journal_digest') != hashlib.sha256(_json(review['journal'])).hexdigest()
            or not isinstance(review.get('registry'), dict)
            or review.get('registry_digest') != hashlib.sha256(_json(review['registry'])).hexdigest()):
        raise GuardError('restore review differs')
    baseline = review['registry']
    if registry != baseline:
        pending = review.get('apply_attempt')
        if not isinstance(pending, dict) or set(registry['bots']) != set(baseline['bots']) | {config['bot_id']}:
            raise GuardError('restore registry differs')
        if any(registry['bots'][bot] != record for bot, record in baseline['bots'].items() if bot != config['bot_id']):
            raise GuardError('restore registry differs')
        actual = registry['bots'].get(config['bot_id'])
        confirmed = {**pending, 'result': 'confirmed', 'applied_at': actual.get('applied_at') if isinstance(actual, dict) else None}
        if actual != pending and (actual != confirmed or not _valid_time(actual['applied_at'])):
            raise GuardError('restore attempt differs')
    return audit, review


def apply(config, telegram, *, owner_stopped=False):
    """Persist pending before setWebhook; uncertain prior calls fence changes."""
    with _lock(config['lock']):
        guard = _read_json(config['restore_guard'])
        if not valid_restore_guard(guard) or (guard['restore_review'] and guard['version'] != 3):
            raise GuardError('restore review required')
        registry = _read_registry(config['registry'])
        token, secret = _inputs(config)
        secret_hash = hashlib.sha256(secret.encode('ascii')).hexdigest()
        parameters = {'url': config['endpoint'], 'secret_token': secret,
                      'allowed_updates': config['allowed_updates'], 'drop_pending_updates': False}
        parameter_hash = hashlib.sha256(_json(parameters)).hexdigest()
        audit = review = None
        if guard['version'] == 3:
            audit, review = _awaiting_review(config, guard, registry, parameter_hash)
        records = registry['bots']
        old = records.get(config['bot_id'])
        if old is not None:
            if not isinstance(old, dict) or old.get('result') not in ('pending', 'confirmed') or type(old.get('late_risk')) is not bool:
                raise GuardError('invalid registry')
            if old['result'] == 'pending' and not owner_stopped:
                raise GuardError('owner confirmation required')
            if (old['result'] == 'pending' or old['late_risk']) and old.get('parameter_hash') != parameter_hash:
                raise GuardError('unresolved prior attempt')
        for bot_id, record in records.items():
            if bot_id != config['bot_id']:
                if not isinstance(record, dict) or not isinstance(record.get('secret_sha256'), str) or record['secret_sha256'] == secret_hash:
                    raise GuardError('prior secret unknown or reused')
        ensure_archive_marker(config)
        identity = telegram(token, 'getMe', {})
        if not isinstance(identity, dict) or identity.get('is_bot') is not True or type(identity.get('id')) is not int or str(identity['id']) != config['bot_id']:
            raise GuardError('bot identity mismatch')
        attempt_id = str(uuid4())
        risk = bool(old and (old['result'] == 'pending' or old['late_risk']))
        records[config['bot_id']] = {'attempt_id': attempt_id, 'result': 'pending', 'bot_id': config['bot_id'],
                                     'endpoint': config['endpoint'], 'secret_sha256': secret_hash,
                                     'parameter_hash': parameter_hash, 'created_at': _timestamp(),
                                     'applied_at': None, 'late_risk': risk}
        if review is not None:
            review['apply_attempt'] = dict(records[config['bot_id']])
            if len(_json(audit)) > 65535:
                raise GuardError('restore audit full')
            _write(config['restore_guard'] + '.reviews', audit)
        _write(config['registry'], registry)
        result = telegram(token, 'setWebhook', parameters)
        if result is not True:
            raise GuardError('webhook outcome unknown')
        current_guard = _read_json(config['restore_guard'])
        if current_guard != guard:
            raise GuardError('restore guard changed')
        current = _read_registry(config['registry'])
        record = current['bots'].get(config['bot_id'])
        if not isinstance(record, dict) or record.get('attempt_id') != attempt_id or record.get('result') != 'pending':
            raise GuardError('attempt no longer current')
        record['result'] = 'confirmed'
        record['applied_at'] = _timestamp()
        _write(config['registry'], current)
        if guard['version'] == 3:
            _write(config['restore_guard'], {'version': 1, 'restore_review': False})
        return {'state': 'confirmed', 'late_risk': risk}


def review_restore(config, evidence_path):
    """Record independent post-snapshot evidence; remain blocked until fresh apply."""
    evidence = _read_json(evidence_path)
    fields = {'version', 'actor', 'reason', 'scope', 'stopped_evidence', 'absence_evidence', 'journal_path', 'journal_sha256'}
    if (not isinstance(evidence, dict) or set(evidence) != fields or type(evidence['version']) is not int or evidence['version'] != 1
            or any(not isinstance(evidence[name], str) or not 1 <= len(evidence[name].strip()) <= 500
                   for name in ('actor', 'reason', 'scope', 'stopped_evidence', 'absence_evidence'))
            or not isinstance(evidence['journal_path'], str) or not Path(evidence['journal_path']).is_absolute()
            or not isinstance(evidence['journal_sha256'], str) or re.fullmatch(r'[a-f0-9]{64}', evidence['journal_sha256']) is None):
        raise GuardError('invalid restore evidence')
    journal_bytes = _private_file(evidence['journal_path'])
    if hashlib.sha256(journal_bytes).hexdigest() != evidence['journal_sha256']:
        raise GuardError('independent journal differs')
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise GuardError('duplicate independent journal key')
            result[key] = value
        return result
    try:
        journal = json.loads(journal_bytes.decode('utf-8'), object_pairs_hook=unique,
                             parse_constant=lambda _: (_ for _ in ()).throw(GuardError('invalid independent journal')))
    except (ValueError, UnicodeError):
        raise GuardError('invalid independent journal') from None
    if (not isinstance(journal, dict) or set(journal) != {'version', 'manifest_sha256', 'source', 'covers_since', 'covers_through', 'attempts'}
            or type(journal['version']) is not int or journal['version'] != 1
            or not isinstance(journal['source'], str) or not 1 <= len(journal['source'].strip()) <= 500
            or not _valid_time(journal['covers_since']) or not _valid_time(journal['covers_through'])
            or not isinstance(journal['attempts'], list)):
        raise GuardError('invalid independent journal')
    def instant(value): return dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
    now = dt.datetime.now(dt.timezone.utc)
    through = instant(journal['covers_through'])
    if through > now or now - through > dt.timedelta(seconds=120):
        raise GuardError('independent journal is not current')
    with _lock(config['registry'] + '.receiver.lock'), _lock(str(Path(config['archive_root']) / '.collector-writer.lock')), _lock(config['lock']):
        guard = _read_json(config['restore_guard'])
        if not valid_restore_guard(guard) or guard['version'] != 2 or not guard['restore_review']:
            raise GuardError('snapshot-bound restore guard required')
        if journal['manifest_sha256'] != guard['manifest_sha256'] or instant(journal['covers_since']) > instant(guard['snapshot_at']) or through < instant(guard['snapshot_at']):
            raise GuardError('independent journal does not cover snapshot')
        registry = _read_registry(config['registry'])
        if any(record['result'] == 'pending' or record['late_risk'] for record in registry['bots'].values()):
            raise GuardError('unresolved webhook attempt')
        latest = {}
        for entry in journal['attempts']:
            required = {'bot_id', 'attempt_id', 'parameter_hash', 'result', 'late_risk', 'at'}
            if (not isinstance(entry, dict) or set(entry) != required or entry['bot_id'] not in registry['bots']
                    or not _valid_uuid(entry['attempt_id']) or not isinstance(entry['parameter_hash'], str)
                    or re.fullmatch(r'[a-f0-9]{64}', entry['parameter_hash']) is None
                    or entry['result'] != 'confirmed' or entry['late_risk'] is not False or not _valid_time(entry['at'])
                    or not instant(journal['covers_since']) <= instant(entry['at']) <= through):
                raise GuardError('unresolved or invalid independent attempt')
            if entry['bot_id'] not in latest or instant(entry['at']) > instant(latest[entry['bot_id']]['at']):
                latest[entry['bot_id']] = entry
        for bot_id, entry in latest.items():
            current = registry['bots'][bot_id]
            if any(current[name] != entry[name] for name in ('attempt_id', 'parameter_hash', 'result', 'late_risk')):
                raise GuardError('independent journal not reconciled')
        audit_path = config['restore_guard'] + '.reviews'
        if Path(audit_path).exists():
            audit = _read_json(audit_path)
            if not isinstance(audit, dict) or set(audit) != {'version', 'reviews'} or audit['version'] != 1 or not isinstance(audit['reviews'], list):
                raise GuardError('invalid restore audit')
        else:
            audit = {'version': 1, 'reviews': []}
        review_id = str(uuid4())
        _, secret = _inputs(config)
        parameters = {'url': config['endpoint'], 'secret_token': secret,
                      'allowed_updates': config['allowed_updates'], 'drop_pending_updates': False}
        audit['reviews'].append({'review_id': review_id, 'at': _timestamp(), 'evidence': evidence, 'journal': journal,
                                 'journal_digest': hashlib.sha256(_json(journal)).hexdigest(),
                                 'registry_sha256': hashlib.sha256(_private_file(config['registry'])).hexdigest(),
                                 'registry_digest': hashlib.sha256(_json(registry)).hexdigest(),
                                 'registry': registry, 'bot_id': config['bot_id'],
                                 'snapshot_at': guard['snapshot_at'], 'manifest_sha256': guard['manifest_sha256'],
                                 'parameter_hash': hashlib.sha256(_json(parameters)).hexdigest()})
        if len(_json(audit)) > 65535:
            raise GuardError('restore audit full')
        _write(audit_path, audit)
        awaiting = {**guard, 'version': 3, 'review_id': review_id}
        _write(config['restore_guard'], awaiting)
        return {'state': 'awaiting_apply', 'review_id': review_id}
