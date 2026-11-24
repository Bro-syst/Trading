"""Protected collector configuration backup and fail-closed restore barrier."""
import hashlib
import hmac
import importlib.util
import os
import contextlib
from pathlib import Path

import platform_pg_telegram_archive as archive


class CollectorBackupError(ValueError):
    pass


def _module():
    path = Path(__file__).resolve().parent / 'telegram-collector' / 'managed_webhook.py'
    spec = importlib.util.spec_from_file_location('trading_webhook_backup', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _configured(*, allow_unavailable_archive=False):
    path = os.environ.get('TRADING_TELEGRAM_COLLECTOR_CONFIG')
    if not path:
        return None
    module = _module()
    try:
        config = module.load_config(path, allow_unavailable_archive=allow_unavailable_archive)
        archives = archive.registry()
        if not any(item['role'] == 'active' and item['archive_namespace'] == config['archive_namespace']
                   and item['root'] == config['archive_root'] for item in archives):
            raise CollectorBackupError('collector archive registry mismatch')
        return module, config, path
    except Exception:
        raise CollectorBackupError('collector configuration unavailable') from None


def _mac(key, files):
    value = hmac.new(key, b'trading.telegram.collector.backup.v1\0', hashlib.sha256)
    for name in sorted(files):
        data = files[name]
        value.update(name.encode('ascii') + b'\0' + len(data).to_bytes(8, 'big') + data)
    return value.hexdigest()


def collect(key, *, lock_held=False, allow_unavailable_archive=False):
    selected = _configured(allow_unavailable_archive=allow_unavailable_archive)
    if selected is None:
        if os.environ.get('TRADING_TELEGRAM_ARCHIVE_REGISTRY'):
            raise CollectorBackupError('collector configuration required for archive backup')
        return None
    if key is None:
        raise CollectorBackupError('Telegram backup key required')
    module, config, config_path = selected
    try:
        with (contextlib.nullcontext() if lock_held else module._lock(config['lock'])):
            module._read_registry(config['registry'])
            guard = module._read_json(config['restore_guard'])
            if not module.valid_restore_guard(guard):
                raise CollectorBackupError('invalid collector guard')
            module._inputs(config)
            files = {'collector-config': module._private_file(config_path),
                     'collector-registry': module._private_file(config['registry']),
                     'collector-guard': module._private_file(config['restore_guard']),
                     'collector-token': module._private_file(config['token_file']),
                     'collector-secret': module._private_file(config['secret_file']),
                     'archive-registry': module._private_file(os.environ['TRADING_TELEGRAM_ARCHIVE_REGISTRY'])}
            reviews_path = Path(config['restore_guard'] + '.reviews')
            if reviews_path.exists():
                files['collector-reviews'] = module._private_file(reviews_path)
            elif guard['version'] == 3:
                raise CollectorBackupError('restore review audit unavailable')
            return files, _mac(key, files)
    except Exception:
        raise CollectorBackupError('collector backup unavailable') from None


def write_backup(staged, files):
    for name, data in files.items():
        fd = os.open(staged / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())


def prepare_restore(source, expected_mac, key, *, snapshot_at=None, manifest_sha256=None):
    selected = _configured()
    if expected_mac is None and selected is None:
        if os.environ.get('TRADING_TELEGRAM_ARCHIVE_REGISTRY'):
            raise CollectorBackupError('collector configuration required for restore')
        return
    if selected is None:
        raise CollectorBackupError('collector configuration required for restore')
    module, config, config_path = selected
    try:
        if expected_mac is not None:
            if key is None or not isinstance(expected_mac, str):
                raise CollectorBackupError('collector backup key required')
            names = ['collector-config', 'collector-registry', 'collector-guard', 'collector-token', 'collector-secret', 'archive-registry']
            if (source / 'collector-reviews').exists():
                names.append('collector-reviews')
            saved = {name: module._private_file(source / name) for name in names}
            if not hmac.compare_digest(expected_mac, _mac(key, saved)):
                raise CollectorBackupError('collector backup mismatch')
            # Restored secrets must match, but a newer live registry is not
            # overwritten: it may contain facts newer than the snapshot.
            if not hmac.compare_digest(saved['collector-token'], module._private_file(config['token_file'])) or not hmac.compare_digest(saved['collector-secret'], module._private_file(config['secret_file'])):
                raise CollectorBackupError('collector credentials mismatch')
            saved_config = module._read_json(source / 'collector-config')
            for field in ('bot_id', 'archive_namespace', 'endpoint', 'allowed_updates'):
                if saved_config.get(field) != config[field]:
                    raise CollectorBackupError('collector configuration mismatch')
        with module._lock(config['lock']):
            if expected_mac is not None and 'collector-reviews' in saved:
                audit_path = Path(config['restore_guard'] + '.reviews')
                if audit_path.exists():
                    if not hmac.compare_digest(module._private_file(audit_path), saved['collector-reviews']):
                        raise CollectorBackupError('restore audit differs')
                else:
                    audit = module._read_json(source / 'collector-reviews')
                    module._write(audit_path, audit)
            guard = {'version': 1, 'restore_review': True}
            if snapshot_at is not None or manifest_sha256 is not None:
                guard = {'version': 2, 'restore_review': True, 'snapshot_at': snapshot_at, 'manifest_sha256': manifest_sha256}
                if not module.valid_restore_guard(guard):
                    raise CollectorBackupError('invalid snapshot evidence')
            module._write(config['restore_guard'], guard)
    except Exception:
        raise CollectorBackupError('collector restore remains blocked') from None
