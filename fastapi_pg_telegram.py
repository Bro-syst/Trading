"""Client-only stage-one Telegram API."""
import asyncio
import json
import os
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.requests import ClientDisconnect

import platform_pg_telegram as service
import platform_pg_telegram_archive as archive
import platform_pg_telegram_roles as roles
import platform_pg_telegram_routes as routes
import platform_pg_telegram_bindings as bindings
import platform_pg_telegram_incoming as incoming
import platform_pg_telegram_files as files
import platform_pg_telegram_preview as preview_service
import platform_pg_telegram_operations as operations

PREFIX = '/api/client/v1/trading/telegram'


class RequestTooLarge(Exception):
    pass


def _uuid(value):
    try:
        return isinstance(value, str) and str(UUID(value)) == value
    except (ValueError, AttributeError):
        return False


def _pairs(pairs):
    data = {}
    for key, value in pairs:
        if key in data:
            raise ValueError('duplicate')
        data[key] = value
    return data


async def _body(request, maximum=1000000):
    if request.headers.get('content-type', '').split(';')[0].strip().lower() != 'application/json':
        raise ValueError('content type')
    lengths = request.headers.getlist('content-length')
    if len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdigit():
        raise ValueError('length')
    length = int(lengths[0])
    if length > maximum:
        raise RequestTooLarge()
    if not length:
        raise ValueError('length')
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > maximum:
            raise RequestTooLarge()
        raw.extend(chunk)
    if len(raw) != length:
        raise ValueError('length')
    data = json.loads(raw.decode('utf-8'), object_pairs_hook=_pairs, parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
    if not isinstance(data, dict):
        raise ValueError('object')
    return data


def _valid(payload, route):
    revision = payload.get('expected_revision')
    if not isinstance(revision, str) or not revision or len(revision) > 200 or any(0xD800 <= ord(c) <= 0xDFFF for c in revision):
        return False
    if route == 'reveal':
        return set(payload) == {'expected_revision'}
    if payload.get('action') == 'disconnect':
        return set(payload) == {'action', 'expected_revision'}
    if payload.get('action') == 'connect' and set(payload) == {'action', 'token', 'expected_revision'}:
        token = payload['token']
        return isinstance(token, str) and 1 <= len(token) <= 256 and token.isascii() and all(c.isalnum() or c in '_-:' for c in token)
    return False


def _reply(request, status, payload):
    if status >= 400:
        try:
            request_id = str(UUID(request.state.request_id))
        except (AttributeError, ValueError):
            request_id = str(uuid4())
        payload = {'code': payload['code'], 'message': 'Request could not be completed.', 'request_id': request_id}
    return JSONResponse(payload, status_code=status, headers={'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
                                                              'Content-Type': 'application/json; charset=utf-8'})


def pg_telegram(session_factory, client_access, file_root=None):
    router = APIRouter(dependencies=[Depends(client_access)])
    # Hold references so an accepted command survives a disconnected client.
    tasks = set()
    reveal_allowed = os.environ.get('TRADING_TELEGRAM_CLOSED_TEST') == '1' and os.environ.get('TRADING_TELEGRAM_REVEAL') == '1'

    @router.get(PREFIX + '/status')
    async def status(request: Request):
        try:
            data = await service.status(session_factory, reveal_allowed)
        except Exception:
            return _reply(request, 503, {'code': 'storage_unavailable'})
        try:
            items = await asyncio.to_thread(archive.registry)
            bot_id = data['bot']['bot_id'] if data['bot'] else None
            data['collector'] = await asyncio.to_thread(archive.collector_status, items, bot_id)
            webhook, receiving = await asyncio.to_thread(archive.receiving_guard, items, bot_id)
            data['collector']['webhook'] = webhook
            data['quarantine']['receiving'] = receiving
        except archive.ArchiveError:
            data['collector']['archive_access'] = 'unavailable'
            data['collector']['limitations'] = ['archive_registry_unavailable']
            _, data['quarantine']['receiving'] = await asyncio.to_thread(archive.receiving_guard, [], None)
        return _reply(request, 200, data)

    @router.get(PREFIX + '/archives')
    async def archives(request: Request):
        try:
            items = await asyncio.to_thread(archive.registry)
            return _reply(request, 200, await asyncio.to_thread(archive.archives, items, None))
        except Exception:
            return _reply(request, 503, {'code': 'archive_unavailable'})

    @router.get(PREFIX + '/chats')
    async def chats(request: Request):
        try:
            return _reply(request, 200, await bindings.list_bindings(session_factory, request.query_params))
        except service.TelegramError as exc:
            return _reply(request, exc.status, {'code': exc.code})
        except Exception:
            return _reply(request, 503, {'code': 'storage_unavailable'})

    @router.get(PREFIX + '/sources')
    async def sources(request: Request):
        try:
            return _reply(request, 200, await roles.sources(session_factory, request.query_params))
        except service.TelegramError as exc:
            return _reply(request, exc.status, {'code': exc.code})
        except Exception:
            return _reply(request, 503, {'code': 'storage_unavailable'})

    @router.get(PREFIX + '/chats/{binding_id}/messages')
    async def incoming_messages(request: Request, binding_id: str):
        try:
            return _reply(request, 200, await incoming.list_messages(session_factory, binding_id, request.query_params))
        except service.TelegramError as exc:
            return _reply(request, exc.status, {'code': exc.code})
        except Exception:
            return _reply(request, 503, {'code': 'archive_unavailable'})

    @router.get(PREFIX + '/archive-conflicts/{observation_id}')
    async def incoming_conflicts(request: Request, observation_id: str):
        try:
            return _reply(request, 200, await asyncio.to_thread(incoming.conflicts, observation_id, request.query_params))
        except service.TelegramError as exc:
            return _reply(request, exc.status, {'code': exc.code})
        except Exception:
            return _reply(request, 503, {'code': 'archive_unavailable'})

    @router.get(PREFIX + '/messages/{observation_id}/files/{file_id}')
    async def incoming_file(request: Request, observation_id: str, file_id: str):
        from urllib.parse import quote
        try:
            file, metadata = await asyncio.to_thread(incoming.download, observation_id, file_id, request.query_params)
            def stream():
                try:
                    while chunk := file.read(65536):
                        yield chunk
                finally:
                    file.close()
            headers = {'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
                       'Content-Length': str(metadata['size_bytes']),
                       'Content-Disposition': "attachment; filename=\"file\"; filename*=UTF-8''" + quote(metadata['name'], safe='')}
            return StreamingResponse(stream(), media_type=metadata['mime_type'] or 'application/octet-stream', headers=headers)
        except service.TelegramError as exc:
            return _reply(request, exc.status, {'code': exc.code})
        except Exception:
            return _reply(request, 503, {'code': 'archive_unavailable'})

    @router.get(PREFIX + '/message-files/by-key/{key}')
    async def message_file_by_key(request: Request, key: str):
        try:
            return _reply(request, 200, await files.get_file(session_factory, file_root, command_key=key))
        except service.TelegramError as exc:
            return _reply(request, exc.status, {'code': exc.code})
        except Exception:
            return _reply(request, 503, {'code': 'storage_unavailable'})

    @router.get(PREFIX + '/message-files/{file_id}')
    async def message_file(request: Request, file_id: str):
        try:
            return _reply(request, 200, await files.get_file(session_factory, file_root, file_id=file_id))
        except service.TelegramError as exc:
            return _reply(request, exc.status, {'code': exc.code})
        except Exception:
            return _reply(request, 503, {'code': 'storage_unavailable'})

    async def upload_file(request: Request, *, registered=False):
        try:
            payload = await _body(request, 1000000 if registered else 14 * 1024 * 1024)
            keys = request.headers.getlist('idempotency-key')
            if len(keys) != 1 or not _uuid(keys[0]) or not (files.valid_registered(payload) if registered else files.valid_upload(payload)):
                raise ValueError('invalid request')
            data = None if registered else files.decode_upload(payload)
        except RequestTooLarge:
            return _reply(request, 413, {'code': 'request_too_large'})
        except service.TelegramError as exc:
            return _reply(request, exc.status, {'code': exc.code})
        except (ValueError, UnicodeError, OSError, TypeError, RecursionError, ClientDisconnect):
            return _reply(request, 422, {'code': 'invalid_request'})
        try:
            key = service.load_key()
        except (ValueError, OSError):
            return _reply(request, 503, {'code': 'storage_unavailable'})
        route = 'POST:' + PREFIX + ('/message-files/from-registered' if registered else '/message-files')
        async def run():
            published = []
            try:
                async def rollback():
                    await asyncio.to_thread(files.discard_uncommitted, file_root, published)
                async def action(session):
                    if registered:
                        return await files.save_registered(session, file_root, keys[0], payload, published=published)
                    return await files.save_bytes(session, file_root, keys[0], payload['name'], files.normalized_mime(payload['mime_type']), data, published=published)
                return await roles.execute(session_factory, key, keys[0], route, payload, action, success_status=201, on_rollback=rollback)
            except service.TelegramError as exc:
                return exc.status, {'code': exc.code}
            except Exception:
                return 503, {'code': 'storage_unavailable'}
        task = asyncio.create_task(run())
        tasks.add(task)
        task.add_done_callback(tasks.discard)
        return _reply(request, *(await asyncio.shield(task)))

    @router.post(PREFIX + '/message-files')
    async def upload_message_file(request: Request):
        return await upload_file(request)

    @router.post(PREFIX + '/message-files/from-registered')
    async def upload_registered_file(request: Request):
        return await upload_file(request, registered=True)

    @router.post(PREFIX + '/messages/preview')
    async def message_preview(request: Request):
        try:
            payload = await _body(request)
        except RequestTooLarge:
            return _reply(request, 413, {'code': 'request_too_large'})
        except (ValueError, UnicodeError, OSError, TypeError, RecursionError, ClientDisconnect):
            return _reply(request, 422, {'code': 'invalid_request'})
        try:
            return _reply(request, 200, await preview_service.preview(session_factory, file_root, payload))
        except service.TelegramError as exc:
            return _reply(request, exc.status, {'code': exc.code})
        except Exception:
            return _reply(request, 503, {'code': 'storage_unavailable'})

    @router.get(PREFIX + '/migration-reviews/{chat_id}')
    async def migration_review(request: Request, chat_id: str):
        try:
            return _reply(request, 200, await operations.get_migration_review(session_factory, chat_id))
        except service.TelegramError as exc:
            return _reply(request, exc.status, {'code': exc.code})
        except Exception:
            return _reply(request, 503, {'code': 'storage_unavailable'})

    @router.post(PREFIX + '/migration-reviews/{chat_id}/confirm')
    async def confirm_migration_review(request: Request, chat_id: str):
        try:
            payload = await _body(request)
            keys = request.headers.getlist('idempotency-key')
            if (len(keys) != 1 or not _uuid(keys[0]) or not operations.valid_migration_chat_id(chat_id)
                    or not operations.valid_migration_review(payload)):
                raise ValueError('invalid request')
        except RequestTooLarge:
            return _reply(request, 413, {'code': 'request_too_large'})
        except (ValueError, UnicodeError, OSError, TypeError, RecursionError, ClientDisconnect):
            return _reply(request, 422, {'code': 'invalid_request'})
        try:
            key = service.load_key()
        except (ValueError, OSError):
            return _reply(request, 503, {'code': 'storage_unavailable'})
        async def run():
            try:
                async def action(session):
                    return await operations.confirm_migration_review(session, chat_id, payload, request.state.trading_actor['id'])
                return await roles.execute(session_factory, key, keys[0], 'POST:' + PREFIX + '/migration-reviews/' + chat_id + '/confirm', payload, action)
            except service.TelegramError as exc:
                return exc.status, {'code': exc.code}
            except Exception:
                return 503, {'code': 'storage_unavailable'}
        task = asyncio.create_task(run())
        tasks.add(task)
        task.add_done_callback(tasks.discard)
        return _reply(request, *(await asyncio.shield(task)))

    @router.get(PREFIX + '/operations')
    async def list_operations(request: Request):
        try:
            return _reply(request, 200, await operations.list_operations(session_factory, request.query_params))
        except service.TelegramError as exc:
            return _reply(request, exc.status, {'code': exc.code})
        except Exception:
            return _reply(request, 503, {'code': 'storage_unavailable'})

    @router.get(PREFIX + '/operations/by-key/{key}')
    async def operation_by_key(request: Request, key: str):
        try:
            return _reply(request, 200, await operations.get(session_factory, command_key=key))
        except service.TelegramError as exc:
            return _reply(request, exc.status, {'code': exc.code})
        except Exception:
            return _reply(request, 503, {'code': 'storage_unavailable'})

    @router.get(PREFIX + '/operations/{operation_id}')
    async def get_operation(request: Request, operation_id: str):
        try:
            return _reply(request, 200, await operations.get(session_factory, operation_id=operation_id))
        except service.TelegramError as exc:
            return _reply(request, exc.status, {'code': exc.code})
        except Exception:
            return _reply(request, 503, {'code': 'storage_unavailable'})

    async def operation_write(request: Request, operation_id=None):
        try:
            payload = await _body(request)
            keys = request.headers.getlist('idempotency-key')
            valid = operations.valid_send(payload) if operation_id is None else archive._uuid(operation_id) and operations.valid_resolve(payload)
            if len(keys) != 1 or not _uuid(keys[0]) or not valid:
                raise ValueError('invalid request')
        except RequestTooLarge:
            return _reply(request, 413, {'code': 'request_too_large'})
        except (ValueError, UnicodeError, OSError, TypeError, RecursionError, ClientDisconnect):
            return _reply(request, 422, {'code': 'invalid_request'})
        try:
            key = service.load_key()
        except (ValueError, OSError):
            return _reply(request, 503, {'code': 'storage_unavailable'})
        route = 'POST:' + PREFIX + ('/messages/send' if operation_id is None else '/operations/' + operation_id + '/resolve')
        async def run():
            try:
                async def action(session):
                    if operation_id is None:
                        return await operations.create(session, file_root, keys[0], payload)
                    return await operations.resolve(session, file_root, operation_id, payload, request.state.trading_actor['id'])
                return await roles.execute(session_factory, key, keys[0], route, payload, action,
                                           success_status=202 if operation_id is None else 200)
            except service.TelegramError as exc:
                return exc.status, {'code': exc.code}
            except Exception:
                return 503, {'code': 'storage_unavailable'}
        task = asyncio.create_task(run())
        tasks.add(task)
        task.add_done_callback(tasks.discard)
        return _reply(request, *(await asyncio.shield(task)))

    @router.post(PREFIX + '/messages/send')
    async def send_message(request: Request):
        return await operation_write(request)

    @router.post(PREFIX + '/operations/{operation_id}/resolve')
    async def resolve_operation(request: Request, operation_id: str):
        return await operation_write(request, operation_id)

    def parse_chat_id(value):
        if not value.isascii() or not value.isdigit() or not value or value.startswith('0') or not roles.valid_id(int(value)):
            raise ValueError('invalid chat')
        return int(value)

    @router.get(PREFIX + '/routes/{source_id}')
    async def get_route(request: Request, source_id: str):
        try:
            return _reply(request, 200, await routes.get_route(session_factory, parse_chat_id(source_id)))
        except ValueError:
            return _reply(request, 422, {'code': 'invalid_request'})
        except service.TelegramError as exc:
            return _reply(request, exc.status, {'code': exc.code})
        except Exception:
            return _reply(request, 503, {'code': 'storage_unavailable'})

    @router.put(PREFIX + '/routes/{source_id}')
    async def put_route(request: Request, source_id: str):
        try:
            identifier = parse_chat_id(source_id)
            payload = await _body(request)
            keys = request.headers.getlist('idempotency-key')
            if len(keys) != 1 or not _uuid(keys[0]) or not routes.valid_route(payload):
                raise ValueError('invalid request')
        except RequestTooLarge:
            return _reply(request, 413, {'code': 'request_too_large'})
        except (ValueError, UnicodeError, OSError, TypeError, RecursionError, ClientDisconnect):
            return _reply(request, 422, {'code': 'invalid_request'})
        try:
            key = service.load_key()
        except (ValueError, OSError):
            return _reply(request, 503, {'code': 'storage_unavailable'})
        async def run():
            try:
                async def action(session):
                    return await routes.update_route(session, identifier, payload, request.state.trading_actor['id'])
                return await roles.execute(session_factory, key, keys[0], 'PUT:' + PREFIX + '/routes/' + str(identifier), payload, action)
            except service.TelegramError as exc:
                return exc.status, {'code': exc.code}
            except Exception:
                return 503, {'code': 'storage_unavailable'}
        task = asyncio.create_task(run())
        tasks.add(task)
        task.add_done_callback(tasks.discard)
        return _reply(request, *(await asyncio.shield(task)))

    @router.get(PREFIX + '/internal-chats/{chat_id}/roles')
    async def get_roles(request: Request, chat_id: str):
        try:
            return _reply(request, 200, await roles.get_roles(session_factory, parse_chat_id(chat_id)))
        except ValueError:
            return _reply(request, 422, {'code': 'invalid_request'})
        except service.TelegramError as exc:
            return _reply(request, exc.status, {'code': exc.code})
        except Exception:
            return _reply(request, 503, {'code': 'storage_unavailable'})

    @router.put(PREFIX + '/internal-chats/{chat_id}/roles')
    async def put_roles(request: Request, chat_id: str):
        try:
            identifier = parse_chat_id(chat_id)
            payload = await _body(request)
            keys = request.headers.getlist('idempotency-key')
            if len(keys) != 1 or not _uuid(keys[0]) or not roles.valid_roles(payload):
                raise ValueError('invalid request')
        except RequestTooLarge:
            return _reply(request, 413, {'code': 'request_too_large'})
        except (ValueError, UnicodeError, OSError, TypeError, RecursionError, ClientDisconnect):
            return _reply(request, 422, {'code': 'invalid_request'})
        try:
            key = service.load_key()
        except (ValueError, OSError):
            return _reply(request, 503, {'code': 'storage_unavailable'})
        async def run():
            try:
                actor = request.state.trading_actor['id']
                async def action(session):
                    return await roles.update_roles(session, identifier, payload, actor)
                return await roles.execute(session_factory, key, keys[0], 'PUT:' + PREFIX + '/internal-chats/' + str(identifier) + '/roles', payload, action)
            except service.TelegramError as exc:
                return exc.status, {'code': exc.code}
            except Exception:
                return 503, {'code': 'storage_unavailable'}
        task = asyncio.create_task(run())
        tasks.add(task)
        task.add_done_callback(tasks.discard)
        return _reply(request, *(await asyncio.shield(task)))

    @router.post(PREFIX + '/bindings')
    async def post_binding(request: Request):
        try:
            payload = await _body(request)
            keys = request.headers.getlist('idempotency-key')
            if len(keys) != 1 or not _uuid(keys[0]) or not bindings.valid_binding(payload):
                raise ValueError('invalid request')
        except RequestTooLarge:
            return _reply(request, 413, {'code': 'request_too_large'})
        except (ValueError, UnicodeError, OSError, TypeError, RecursionError, ClientDisconnect):
            return _reply(request, 422, {'code': 'invalid_request'})
        try:
            key = service.load_key()
        except (ValueError, OSError):
            return _reply(request, 503, {'code': 'storage_unavailable'})
        async def run():
            try:
                actor = request.state.trading_actor['id']
                async def action(session):
                    candidate = await bindings.candidate_for_bind(session, payload['binding_id']) if payload['action'] == 'bind' else None
                    return await bindings.update_binding(session, payload, actor, candidate)
                return await roles.execute(session_factory, key, keys[0], 'POST:' + PREFIX + '/bindings', payload, action)
            except service.TelegramError as exc:
                return exc.status, {'code': exc.code}
            except Exception:
                return 503, {'code': 'storage_unavailable'}
        task = asyncio.create_task(run())
        tasks.add(task)
        task.add_done_callback(tasks.discard)
        return _reply(request, *(await asyncio.shield(task)))

    async def mutate(request, route):
        try:
            payload = await _body(request)
            keys = request.headers.getlist('idempotency-key')
            if len(keys) != 1 or not _uuid(keys[0]) or not _valid(payload, route):
                raise ValueError('invalid request')
            if route == 'reveal' and not reveal_allowed:
                return _reply(request, 403, {'code': 'forbidden'})
        except RequestTooLarge:
            return _reply(request, 413, {'code': 'request_too_large'})
        except (ValueError, UnicodeError, OSError, TypeError, RecursionError, ClientDisconnect):
            return _reply(request, 422, {'code': 'invalid_request'})
        try:
            key = service.load_key()
        except (ValueError, OSError):
            return _reply(request, 503, {'code': 'storage_unavailable'})
        async def run():
            try:
                return await service.command(session_factory, key, keys[0], route, payload,
                                             get_me_fn=getattr(request.app.state, 'telegram_get_me', service.get_me),
                                             reveal_allowed=reveal_allowed,
                                             actor_id=request.state.trading_actor['id'])
            except service.TelegramError as exc:
                return exc.status, {'code': exc.code}
            except Exception:
                return 503, {'code': 'storage_unavailable'}
        task = asyncio.create_task(run())
        tasks.add(task)
        task.add_done_callback(tasks.discard)
        result = await asyncio.shield(task)
        return _reply(request, *result)

    @router.post(PREFIX + '/bot')
    async def bot(request: Request):
        return await mutate(request, 'bot')

    @router.post(PREFIX + '/bot/reveal')
    async def reveal(request: Request):
        return await mutate(request, 'reveal')

    return router
