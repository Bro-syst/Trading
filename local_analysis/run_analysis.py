"""Coordinate one immutable run without applying its results or owning claims.

The caller owns the snapshot and claims and must atomically revalidate them before
persisting or applying anything. This module's checks do not replace that check.
"""
import copy
import time
from .extraction import extract, _cancelled
from .analysis import analyze

DEFAULT_BUDGET = {'files_remaining': 20, 'bytes_per_file': 20 * 1024 * 1024,
                  'pdf_pages_per_file': 10, 'pixels_per_page': 20_000_000,
                  'ocr_seconds_per_page': 10, 'task_seconds_remaining': 180,
                  'pages_remaining': 100}


def run_analysis(context, readers, cancellation, *, api_key, validate_snapshot,
                 transport=None, ocr=None, budget=None):
    """Return run artifacts only; readers maps selected file_version_id to read-only handle.

    validate_snapshot(snapshot) must fail closed on stale revisions, expired claims,
    archive changes, or inability to verify. A successful return is not a claim or
    authorization to apply. Unattempted IDs are reported without invented L2 results.
    """
    snapshot = copy.deepcopy(context)
    result = {'task_id': snapshot['task_id'], 'run_id': snapshot['run_id'],
              'task_revision': snapshot['task_revision'], 'outcome': 'failed',
              'extraction_results': [], 'not_attempted_file_ids': [], 'analysis_result': None,
              'reason': None}
    remaining = dict(DEFAULT_BUDGET if budget is None else budget)
    start = time.monotonic()
    def fresh():
        try: return validate_snapshot(snapshot) is True
        except Exception: return False
    if not fresh():
        result['reason'] = 'stale_or_unverified'; return result
    versions = snapshot['file_versions']
    ids = [x['file_version_id'] for x in versions]
    if len(set(ids)) != len(ids) or not set(readers).issubset(ids):
        result['reason'] = 'invalid_references'; return result
    for index, item in enumerate(versions):
        if _cancelled(cancellation):
            result.update(outcome='cancelled', reason='cancelled', not_attempted_file_ids=ids[index:]); return result
        remaining['task_seconds_remaining'] = max(0, int((budget or DEFAULT_BUDGET)['task_seconds_remaining'] - (time.monotonic() - start)))
        if remaining['files_remaining'] <= 0 or remaining['pages_remaining'] <= 0 or remaining['task_seconds_remaining'] <= 0:
            result.update(reason='budget_exceeded', not_attempted_file_ids=ids[index:]); return result
        file_result = extract(snapshot, item, remaining, cancellation, reader=readers.get(item['file_version_id']), ocr=ocr)
        result['extraction_results'].append(file_result)
        remaining['files_remaining'] -= file_result['usage']['files_used']
        remaining['pages_remaining'] -= file_result['usage']['pages_used']
        if file_result['outcome'] == 'cancelled':
            result.update(outcome='cancelled', reason='cancelled', not_attempted_file_ids=ids[index+1:]); return result
        if file_result['outcome'] == 'failed':
            # A later explicit run can use verified partial pages; do not silently
            # continue a failed extraction into a paid request.
            result.update(reason=file_result['error']['code'], not_attempted_file_ids=ids[index+1:]); return result
    if not fresh():
        result['reason'] = 'stale_or_unverified'; return result
    analysis = analyze(snapshot, result['extraction_results'], cancellation, api_key=api_key, transport=transport)
    result['analysis_result'] = analysis
    if not fresh():
        result['reason'] = 'stale_or_unverified'; return result
    result['outcome'] = analysis['outcome']
    result['reason'] = analysis['error']['code'] if analysis['error'] else None
    return result
