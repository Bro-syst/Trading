"""Restartable scan of committed events; media retrieval is opt-in."""
from pathlib import Path

from waha_projection import rebuild, _read
from waha_media import record_unverified_edit
from waha_binding import read_binding


def run_once(root, timezone, downloader=None):
    read_binding(root, timezone=timezone)
    try:
        result = rebuild(root, timezone)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        result = {'messages': 0, 'issues': 1, 'projection_error': True}
    if downloader is None:
        return result
    attempted = errors = 0
    seen = set()
    for path in sorted((Path(root) / '_события').glob('*.json')):
        try:
            meta, event = _read(path)
            if meta['event_key'] in seen:
                continue
            seen.add(meta['event_key'])
            payload = event.get('payload')
            if not isinstance(payload, dict) or payload.get('hasMedia') is not True:
                continue
            if event.get('event') == 'message.edited':
                record_unverified_edit(root, meta['event_key'])
                attempted += 1
                errors += 1
                continue
            if event.get('event') != 'message.any':
                continue
            state = downloader.fetch(path)
            attempted += 1
            if state['state'] not in ('saved',): errors += 1
        except (OSError, ValueError, KeyError, TypeError, RuntimeError):
            # No message text, IDs, URLs or exception strings in ordinary logs.
            errors += 1
    result.update({'media_checked': attempted, 'media_not_saved': errors})
    if attempted:
        try:
            refreshed = rebuild(root, timezone)
            result.update(refreshed)
            result.pop('projection_error', None)
        except (OSError, ValueError, KeyError, TypeError, RuntimeError):
            result['issues'] = max(result.get('issues', 0), 1)
            result['projection_error'] = True
    return result
