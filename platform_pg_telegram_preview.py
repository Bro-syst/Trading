"""Immutable, non-delivering preview of exact Telegram notification parts."""
import json
from uuid import uuid4

from sqlalchemy import text

import platform_pg_chats as chats
import platform_pg_telegram as telegram
import platform_pg_telegram_archive as archive
import platform_pg_telegram_files as files


def valid_preview(payload):
    expected = {'binding_ids', 'text', 'file_ids', 'delivery_mode', 'caption_file_id'}
    if set(payload) != expected:
        return False
    bindings, file_ids, value = payload['binding_ids'], payload['file_ids'], payload['text']
    if (not isinstance(bindings, list) or not 1 <= len(bindings) <= 100 or not all(archive._uuid(v) for v in bindings)
            or len(set(bindings)) != len(bindings) or not isinstance(file_ids, list) or len(file_ids) > 10
            or not all(archive._uuid(v) for v in file_ids) or len(set(file_ids)) != len(file_ids)
            or not isinstance(value, str) or len(value) > 20000 or any(0xD800 <= ord(c) <= 0xDFFF for c in value)):
        return False
    if payload['delivery_mode'] == 'separate':
        return payload['caption_file_id'] is None
    return payload['delivery_mode'] == 'caption' and archive._uuid(payload['caption_file_id']) and payload['caption_file_id'] in file_ids


def split_text(value):
    parts, start, units = [], 0, 0
    for index, character in enumerate(value):
        size = 2 if ord(character) > 0xffff else 1
        if units + size > 4096:
            parts.append(value[start:index])
            start, units = index, 0
        units += size
    if start < len(value):
        parts.append(value[start:])
    return parts


def _parts(payload, chosen):
    result = []
    def add(kind, value, file):
        result.append({'part_id': str(uuid4()), 'order': len(result) + 1, 'kind': kind, 'text': value, 'file': file})
    if payload['delivery_mode'] == 'separate':
        for piece in split_text(payload['text']):
            add('text', piece, None)
        for file in chosen:
            add('file', None, file)
    else:
        for file in chosen:
            is_caption = file['file_id'] == payload['caption_file_id']
            add('file_caption' if is_caption else 'file', payload['text'] if is_caption else None, file)
    return result


async def preview(session_factory, root, payload):
    if not valid_preview(payload):
        raise telegram.TelegramError(422, 'invalid_request')
    if not payload['text'] and not payload['file_ids']:
        raise telegram.TelegramError(422, 'empty_message')
    if payload['delivery_mode'] == 'caption':
        if not payload['text']:
            raise telegram.TelegramError(422, 'empty_message')
        if len(payload['text'].encode('utf-16-le')) // 2 > 1024:
            raise telegram.TelegramError(422, 'caption_too_long')
    async with session_factory.begin() as session:
        await session.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ'))
        await chats.pin_schema(session)
        bot = (await session.execute(text('SELECT bot_id,revision FROM telegram_bot_settings'))).mappings().one()
        chosen = []
        for identifier in payload['file_ids']:
            try:
                item = await files.lookup(session, root, file_id=identifier)
            except telegram.TelegramError as exc:
                if exc.code == 'not_found':
                    raise telegram.TelegramError(409, 'file_not_available') from None
                raise
            if item['state'] != 'available':
                raise telegram.TelegramError(409, 'file_not_available')
            chosen.append(item)
        if sum(item['size_bytes'] for item in chosen) > files.MAX_TOTAL:
            raise telegram.TelegramError(422, 'invalid_file')
        records = (await session.execute(text('''SELECT b.binding_id,b.bot_id,b.telegram_chat_id,b.telegram_title,b.chat_type,
                b.internal_chat_id,b.lifecycle,b.revision,b.provenance,c.name,c.recipient
            FROM telegram_bindings b LEFT JOIN chats c ON c.id=b.internal_chat_id
            WHERE b.binding_id=ANY(CAST(:ids AS uuid[]))'''), {'ids': payload['binding_ids']})).mappings().all()
        by_id = {str(row['binding_id']): row for row in records}
        accepted, excluded = [], []
        for identifier in payload['binding_ids']:
            row = by_id.get(identifier)
            reason = None
            if row is None or row['lifecycle'] != 'active' or row['internal_chat_id'] is None:
                reason = 'not_bound'
            elif row['bot_id'] != bot['bot_id'] or bot['bot_id'] is None:
                reason = 'bot_mismatch'
            elif not row['recipient']:
                reason = 'not_recipient'
            elif row['chat_type'] not in ('group', 'supergroup', 'private'):
                reason = 'unsupported_chat'
            elif not row['provenance'] or row['provenance'].get('identity') != 'confirmed' or row['provenance'].get('observer_bot_id') != row['bot_id']:
                reason = 'binding_conflict'
            if reason:
                excluded.append({'binding_id': identifier, 'reason_code': reason})
            else:
                accepted.append({'binding_id': identifier, 'internal_chat_id': row['internal_chat_id'],
                    'internal_name': row['name'], 'telegram_title': row['telegram_title'], 'bot_id': row['bot_id'],
                    'telegram_chat_id': row['telegram_chat_id'], 'binding_revision': str(row['revision']), 'parts': _parts(payload, chosen)})
        preview_id, revision = str(uuid4()), str(uuid4())
        result = {'preview_id': preview_id, 'revision': revision, 'bot_revision': str(bot['revision']),
                  'delivery_mode': payload['delivery_mode'], 'caption_file_id': payload['caption_file_id'],
                  'recipients': accepted, 'excluded': excluded, 'coverage': 'partial'}
        await session.execute(text('''INSERT INTO telegram_previews(preview_id,revision,bot_revision,snapshot,request_body)
            VALUES (CAST(:id AS uuid),CAST(:revision AS uuid),CAST(:bot_revision AS uuid),CAST(:snapshot AS jsonb),CAST(:request AS jsonb))'''),
            {'id': preview_id, 'revision': revision, 'bot_revision': str(bot['revision']),
             'snapshot': json.dumps(result, ensure_ascii=False), 'request': json.dumps(payload, ensure_ascii=False)})
        return result
