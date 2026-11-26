"""Exclusive archive writer and verifiable collector-run boundary."""
import contextlib
from pathlib import Path
from uuid import uuid4

import collector
import managed_webhook


@contextlib.contextmanager
def writer_lock(root):
    root = Path(root)
    if not root.is_absolute() or root.is_symlink() or not root.is_dir() or str(root.resolve()) != str(root):
        raise managed_webhook.GuardError('invalid archive root')
    with managed_webhook._lock(str(root / '.collector-writer.lock')):
        yield


@contextlib.contextmanager
def confirmed_run(config, telegram, *, attach_existing_unknown=False):
    root = Path(config['archive_root'])
    # Keep the registry-wide receiver lock for the entire run. The per-root
    # lock still provides the archive adapter with its liveness signal.
    with (managed_webhook._lock(config['registry'] + '.receiver.lock'),
          writer_lock(root), managed_webhook._lock(str(root / '.collector-receiver.lock'))):
        marker = root / '.collector-managed.json'
        if managed_webhook._read_json(marker) != {'archive_namespace': config['archive_namespace'], 'bot_id': config['bot_id']}:
            raise managed_webhook.GuardError('archive management mismatch')
        # Serialize initial verification with setWebhook and require the actual
        # protected receiving guard, not an old saved observation.
        with managed_webhook.receive_guard(config):
            identity = telegram.api('getMe', {})
            if (not isinstance(identity, dict) or identity.get('is_bot') is not True
                    or type(identity.get('id')) is not int or str(identity['id']) != config['bot_id']):
                raise managed_webhook.GuardError('bot identity mismatch')
            state_dir = root / '_состояние'
            collector.durable_directory(state_dir)
            metadata_path = state_dir / 'collector-identity.json'
            if metadata_path.exists():
                metadata = managed_webhook._read_json(metadata_path)
                if metadata != {'archive_namespace': config['archive_namespace'], 'bot_id': config['bot_id']}:
                    raise managed_webhook.GuardError('archive identity mismatch')
            else:
                events = root / '_события'
                if events.exists() and any(events.glob('*.json')) and not attach_existing_unknown:
                    raise managed_webhook.GuardError('existing history requires explicit review')
                managed_webhook._write(metadata_path, {'archive_namespace': config['archive_namespace'],
                                                       'bot_id': config['bot_id']})
            identity = {'archive_namespace': config['archive_namespace'], 'bot_id': config['bot_id'],
                        'run_id': str(uuid4())}
            runs = state_dir / 'подтверждённые-запуски'
            collector.durable_directory(runs)
            record = {**identity, 'confirmed_at': managed_webhook._timestamp(), 'evidence': 'collector_get_me'}
            path = runs / (identity['run_id'] + '.json')
            if not collector.durable_create(path, collector.canonical_json(record) + b'\n'):
                raise managed_webhook.GuardError('run id collision')
            current = state_dir / 'current-run.json'
            managed_webhook._write(current, record)
        try:
            yield identity
        finally:
            current.unlink()
            managed_webhook._sync_directory(state_dir)
