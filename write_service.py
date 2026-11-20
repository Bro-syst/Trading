"""Shared browser write operations. The caller owns transaction and file cleanup."""
import file_service
import trading as t
import web_core as core
import web_offer_types

EXACT_ROUTES = frozenset({'/api/offers/create', '/api/common-preview', '/api/blocks', '/api/chat', '/api/chat-platform', '/api/chat-visibility', '/api/recipient', '/api/correction'})
TERM_ACTIONS = {'offer-type': web_offer_types.change_offer_type, 'invoice': core.edit_invoice, 'lifecycle': core.offer_lifecycle, 'card': core.save_card, 'review': core.set_operator_review, 'vat-classification': core.classify_vat, 'client-fields': core.edit_client_fields, 'classification': core.classify_term, 'public-text': core.save_public_text, 'client-comment': core.save_client_comment}


def matches(path):
    if path in EXACT_ROUTES:
        return True
    parts = path.split('/')
    if path.startswith('/api/terms/'):
        return (len(parts) == 5 and parts[4] in {*TERM_ACTIONS, 'documents'}
                or len(parts) == 7 and parts[4] == 'documents' and parts[6] == 'share')
    return path.startswith('/api/blocks/') and path.endswith('/send')


def write(db, root, path, payload, saved):
    if path == '/api/offers/create':
        tracker = t.AGENT_FILE_TRACKER.set(saved)
        try:
            return core.create_manual_offer(db, root, payload)
        finally:
            t.AGENT_FILE_TRACKER.reset(tracker)
    if path.startswith('/api/terms/'):
        parts = path.split('/')
        term_id = int(parts[3])
        if len(parts) == 7:
            return file_service.share(db, root, term_id, int(parts[5]), payload)
        if parts[4] == 'documents':
            return file_service.upload(db, root, term_id, payload, saved)
        return TERM_ACTIONS[parts[4]](db, root, term_id, payload)
    if path == '/api/common-preview':
        return core.common_preview(db, root, payload)
    if path == '/api/blocks':
        return core.prepare(db, root, payload)
    if path.startswith('/api/blocks/'):
        return core.confirm(db, root, int(path.split('/')[3]), payload)
    if path == '/api/chat':
        name = payload.get('name')
        existing = db.execute('SELECT id FROM chats WHERE name=?', (name.strip(),)).fetchone() if isinstance(name, str) else None
        if existing:
            return {'chat_id': existing['id'], 'created': False, 'hidden': t.chat_hidden(db, existing['id'])}
    return t.execute(db, root, path.removeprefix('/api/'), payload)
