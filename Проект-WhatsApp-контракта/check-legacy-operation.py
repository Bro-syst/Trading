#!/usr/bin/env python3
"""Exercise the existing PostgreSQL status function with a synthetic session stub.
No DB, socket, persisted records or changes to application code.
"""
import asyncio
import json
import pathlib
import sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import agent_api
import platform_pg_agent_operations as legacy
import trading

class Result:
    def __init__(self, row): self.row = row
    def mappings(self): return self
    def one_or_none(self): return self.row

class Session:
    def __init__(self, rows): self.rows = rows
    async def execute(self, sql, params):
        assert str(sql) == 'SELECT payload_hash, result FROM operations WHERE key=:key'
        return Result(self.rows.get(params['key']))

async def main():
    key = 'synthetic_legacy_key_01'
    body = {'command':'chat','payload':{'name':'Вымышленный чат'}}
    digest = trading.sha(trading.canonical(body).encode())
    saved = {'payload_hash': digest, 'result': json.dumps({'chat_id': 42})}
    session = Session({'agent:' + key: saved})
    assert agent_api.ID_FORMAT.fullmatch(key)
    assert await legacy.operation_status(session, {'idempotency_key':key}) == {'found':True,'payload_hash':digest,'result':{'chat_id':42}}
    assert await legacy.operation_status(session, {'idempotency_key':'other_legacy_key_01'}) == {'found':False}
    try: await legacy.operation_status(session, {'idempotency_key': key, 'schema_version':2})
    except Exception: pass
    else: raise AssertionError('legacy status must reject extra v2 fields')
    assert trading.sha(trading.canonical(body).encode()) == digest
    assert trading.sha(trading.canonical({'payload': body['payload'], 'command':body['command']}).encode()) == digest
    print('5/5 legacy operation-status/canonical checks with synthetic session stub passed')

asyncio.run(main())
