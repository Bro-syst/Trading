"""Shared parsing and search for the local HTTP adapters."""
import web_core as core


def filters_from_query(query):
    keys = ('date', 'q', 'category', 'max_duration', 'min_rate', 'max_rate',
            'rate_type', 'rate_basis', 'color', 'offer_type', 'source_chat_id', 'vat_condition')
    filters = {key: query[key][0] for key in keys if key in query and query[key][0] != ''}
    if 'group' in query:
        filters['group'] = query['group']
    return filters


def search(db, root, query):
    found = core.search(db, root, filters_from_query(query))
    return {'results': found['items'], 'coverage_warning': found['coverage_warning']}
