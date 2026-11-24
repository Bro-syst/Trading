"""HTTP binding for the manual intake (WhatsApp files and text).

An extension of the local API outside the versioned v3 schema: the responses carry
`schema_version: 3` like the others, but the browser checks them with its own small
validator (`intake.mjs`), not with the generated contract validators.
"""
import asyncio
from urllib.parse import unquote
from fastapi import Request
from .manual_source import MAX_FILE, ManualError
from .store import Fault


def register_manual(app, archive, manual, mutation):
    def ok(**values):
        return {'schema_version': 3, **values}

    def public(chat):
        number = int(chat['telegram_chat_id'])
        return {'id': archive.ident('chat', number), 'telegram_chat_id': chat['telegram_chat_id'], 'name': chat['name']}

    def reject(error):
        raise Fault(error.status, error.code)

    @app.post('/local/v1/manual/uploads')
    async def manual_upload(request: Request):
        # The size is enforced on the bytes actually received, not on the declared length.
        data = bytearray()
        async for chunk in request.stream():
            data.extend(chunk)
            if len(data) > MAX_FILE:
                raise Fault(413, 'file_too_large')
        try:
            staged = await asyncio.to_thread(manual.stage, unquote(request.headers.get('x-file-name', '')), bytes(data))
        except ManualError as error:
            reject(error)
        return ok(upload=staged)

    @app.post('/local/v1/manual/messages')
    async def manual_messages(request: Request):
        def action(db, body):
            if not isinstance(body, dict) or set(body) != {'chat', 'text', 'author', 'uploads'}:
                raise Fault(422, 'invalid_input')
            chat, text, author, uploads = body['chat'], body['text'], body['author'], body['uploads']
            if (not isinstance(chat, dict) or set(chat) not in ({'id'}, {'name'})
                    or not all(isinstance(value, str) for value in chat.values())
                    or not all(value is None or isinstance(value, str) for value in (text, author))
                    or not isinstance(uploads, list) or not all(isinstance(item, str) for item in uploads)):
                raise Fault(422, 'invalid_input')
            try:
                created = manual.add(chat=chat, text=text, author=author, uploads=uploads)
            except ManualError as error:
                reject(error)
            number = int(created['telegram_chat_id'])
            summary = {'telegram_chat_id': created['telegram_chat_id'], 'name': created['title'].removeprefix('WhatsApp · ')}
            return 200, ok(chat=public(summary), messages=[
                {'message_id': archive.ident('message', f"{number}:{item['telegram_message_id']}")} for item in created['messages']])
        return await mutation(request, action)
