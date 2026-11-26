"""Identity and isolation marker for a single WhatsApp archive."""
import json
from pathlib import Path
import uuid
from zoneinfo import ZoneInfo

MARKER = '_waha_archive.json'


def root_path(path):
    path = Path(path).expanduser()
    if path.is_symlink(): raise ValueError('archive root must not be a symlink')
    return path.resolve()


def validate_root(path):
    root = root_path(path)
    for parent in root.parents:
        if (parent / MARKER).exists() or (parent / '.collector-managed.json').exists():
            raise ValueError('archive overlaps another collector archive')
        if (parent / '_события').is_dir() and (parent / '_состояние').is_dir():
            raise ValueError('archive is inside another collector archive')
    return root


def read_binding(path, session=None, timezone=None):
    root = validate_root(path)
    marker = root / MARKER
    if marker.is_symlink() or not marker.is_file():
        raise ValueError('archive identity marker missing')
    try:
        binding = json.loads(marker.read_bytes())
        if set(binding) != {'source', 'namespace', 'session', 'timezone'} or binding['source'] != 'whatsapp':
            raise ValueError('invalid archive identity')
        if str(uuid.UUID(binding['namespace'])) != binding['namespace']:
            raise ValueError('invalid namespace')
        if not isinstance(binding['session'], str) or not binding['session']:
            raise ValueError('invalid session')
        ZoneInfo(binding['timezone'])
    except (OSError, TypeError, KeyError, AttributeError, json.JSONDecodeError) as exc:
        raise ValueError('invalid archive identity') from exc
    if session is not None and binding['session'] != session:
        raise ValueError('archive belongs to another session')
    if timezone is not None and binding['timezone'] != timezone:
        raise ValueError('archive belongs to another timezone')
    return binding
