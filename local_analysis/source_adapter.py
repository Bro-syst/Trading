"""Internal, platform-neutral views over collector archives."""
import datetime as dt


def _time(value):
    if type(value) is not int or value <= 0:
        return None
    try:
        return dt.datetime.fromtimestamp(value, dt.timezone.utc).isoformat()
    except (ValueError, OverflowError, OSError):
        return None


class TelegramSource:
    """Expose the existing archive without altering its identifiers or ordering."""

    def __init__(self, archive):
        self.archive = archive

    def versions(self):
        index = self.archive.index()
        result = []
        targets = {(v['telegram_chat_id'], str(v['telegram_message_id'])): v['message_id'] for v in index.values()}
        for version in index.values():
            message = version['message']
            chat = message.get('chat') or {}
            author = message.get('sender_chat') or message.get('from') or {}
            names = [author.get('first_name'), author.get('last_name')]
            author_name = author.get('title') or ' '.join(n for n in names if n) or author.get('username') or None
            relations = []
            def relation(kind, chat_id, message_id):
                chat_id = str(chat_id) if chat_id is not None else None
                message_id = str(message_id) if message_id is not None else None
                target = targets.get((chat_id, message_id)) if chat_id and message_id else None
                relations.append({'type': kind, 'state': 'resolved' if target else ('missing' if chat_id and message_id else 'unknown'),
                                  'source_chat_id': chat_id, 'source_message_id': message_id,
                                  'target_message_id': target, 'source_group_id': None})
            reply = message.get('reply_to_message')
            if isinstance(reply, dict):
                relation('reply', (reply.get('chat') or {}).get('id', version['telegram_chat_id']), reply.get('message_id'))
            external = message.get('external_reply')
            if isinstance(external, dict):
                relation('reply', (external.get('chat') or {}).get('id'), external.get('message_id'))
            origin = message.get('forward_origin')
            if isinstance(origin, dict):
                relation('forward', (origin.get('chat') or {}).get('id'), origin.get('message_id'))
            if message.get('media_group_id') is not None:
                relations.append({'type': 'album', 'state': 'resolved', 'source_chat_id': version['telegram_chat_id'],
                                  'source_message_id': None, 'target_message_id': None,
                                  'source_group_id': str(message['media_group_id'])})
            file = version['file']
            attachments = []
            if file:
                state = {'missing': 'unavailable'}.get(file['received'], file['received'])
                attachments.append({'file_id': file['id'], 'file_version_id': file['version_id'],
                                    'name': file['name'], 'mime': file['mime'],
                                    'expected_size': None, 'size': file['size'],
                                    'sha256': file['sha256'], 'state': state, 'reason_code': None})
            result.append({'schema_version': 1, 'source': 'telegram',
                           'archive_namespace': str(self.archive.namespace),
                           'chat_id': version['chat_id'], 'message_id': version['message_id'],
                           'version_id': version['id'], 'source_chat_id': version['telegram_chat_id'],
                           'source_message_id': str(version['telegram_message_id']),
                           'source_event_id': str(version['update_id']), 'session_id': None,
                           'chat_name': chat.get('title') or None,
                           'author_id': str(author['id']) if author.get('id') is not None else None,
                           'author_name': author_name, 'direction': 'unknown',
                           'sent_at': _time(message.get('date')), 'edited_at': _time(message.get('edit_date')),
                           'received_at': version.get('received_at'),
                           'text': message.get('text', message.get('caption')),
                           'kind': 'edit' if version['kind'].startswith('edited_') else 'message',
                           'source_hash': version['sha256'], 'source_hash_profile': 'telegram-update-python-v1',
                           'raw_ref': version['id'], 'current': version['current'],
                           'order_ambiguous': version['order_ambiguous'],
                           'relations': relations, 'attachments': attachments, 'problems': []})
        return result
