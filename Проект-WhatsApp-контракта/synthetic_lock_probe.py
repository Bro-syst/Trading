#!/usr/bin/env python3
"""Isolated SQL lock-order experiment; never runs against a non-designated DB.

PG_SLICE_TEST_URL=postgresql+asyncpg://postgres:...@127.0.0.1:PORT/wa_spec_test \
  .venv/bin/python Проект-WhatsApp-контракта/synthetic_lock_probe.py
Creates and drops only a randomly named schema in the designated synthetic DB.
This executes excerpts of SQL, not application handlers or full schema.
"""
import asyncio
import os
from urllib.parse import urlsplit
from uuid import uuid4
import asyncpg

url = os.environ.get('PG_SLICE_TEST_URL', '').replace('postgresql+asyncpg://', 'postgresql://', 1)
parsed = urlsplit(url)
if parsed.scheme != 'postgresql' or parsed.hostname != '127.0.0.1' or parsed.path != '/wa_spec_test' or parsed.username != 'postgres':
    raise SystemExit('Refusing: set PG_SLICE_TEST_URL to the designated local wa_spec_test database')
schema = 'synthetic_lock_' + uuid4().hex
NS = '00000000-0000-4000-8000-000000000001'
OBS = '00000000-0000-4000-8000-000000000002'
SRC = '00000000-0000-4000-8000-000000000003'
M = "SELECT chat_id,revision FROM s1_source_mapping WHERE archive_namespace=$1::uuid AND telegram_chat_id=$2 FOR UPDATE"
E_REGISTER = "SELECT revision,sort_time FROM s1_source_event WHERE observation_id=$1::uuid ORDER BY revision FOR UPDATE"
E_POSITION = """SELECT e.*,o.archive_namespace AS observation_namespace,o.telegram_chat_id,m.chat_id,m.text
 FROM s1_source_event e JOIN s1_source_observation o ON o.id=e.observation_id
 JOIN messages m ON m.id=e.message_id WHERE e.source_version_id=$1::uuid FOR UPDATE OF e"""
M_SHARE = "SELECT chat_id,revision FROM s1_source_mapping WHERE archive_namespace=$1::uuid AND telegram_chat_id=$2 FOR SHARE"
GATE = 'SELECT pg_advisory_xact_lock(1463897171, 1)'

async def connect():
    c = await asyncpg.connect(url, timeout=5)
    await c.execute(f'SET search_path TO {schema}')
    await c.execute("SET lock_timeout='5s'; SET statement_timeout='8s'")
    return c

async def probe_deadlock():
    a, b = await connect(), await connect()
    try:
        await a.execute('BEGIN'); await b.execute('BEGIN')
        # Same advisory mapping-key protection as the registering path; the position
        # validation excerpt does not take that advisory lock.
        await a.execute("SELECT pg_advisory_xact_lock(hashtextextended($1,0))", 's1:mapping:synthetic')
        await a.fetch(M, NS, 'chat')
        await b.fetch(E_POSITION, SRC)
        async def finish(c, sql, *args):
            try:
                await c.fetch(sql, *args)
                await c.execute('COMMIT')
                return 'committed'
            except asyncpg.PostgresError as e:
                await c.execute('ROLLBACK')
                return e.sqlstate
        outcomes = await asyncio.wait_for(asyncio.gather(finish(a, E_REGISTER, OBS), finish(b, M_SHARE, NS, 'chat')), 12)
        assert sorted(outcomes) == ['40P01', 'committed'], outcomes
        print('ungated M/E:', outcomes)
    finally:
        await a.close(); await b.close()

async def wait_blocked(observer, pid):
    # Wait for actual PostgreSQL advisory-lock wait; polling does not drive scheduling.
    async with asyncio.timeout(5):
        while True:
            row = await observer.fetchrow('SELECT wait_event_type,wait_event FROM pg_stat_activity WHERE pid=$1', pid)
            if row and row['wait_event_type'] == 'Lock' and row['wait_event'] == 'advisory':
                return
            await asyncio.sleep(.02)

async def gate_case(first):
    a, b, observer = await connect(), await connect(), await connect()
    async def run_second():
        await b.execute('BEGIN')
        await b.execute(GATE)
        seen = await b.fetchval('SELECT marker FROM fixture_state WHERE id=1')
        if first == 'register':
            await b.fetch(E_POSITION, SRC); await b.fetch(M_SHARE, NS, 'chat')
        else:
            await b.fetch(M, NS, 'chat'); await b.fetch(E_REGISTER, OBS)
        await b.execute('UPDATE fixture_state SET marker=marker+1 WHERE id=1')
        await b.execute('COMMIT')
        return seen
    try:
        await observer.execute('UPDATE fixture_state SET marker=0 WHERE id=1')
        await a.execute('BEGIN'); await a.execute(GATE)
        if first == 'register':
            await a.fetch(M, NS, 'chat'); await a.fetch(E_REGISTER, OBS)
        else:
            await a.fetch(E_POSITION, SRC); await a.fetch(M_SHARE, NS, 'chat')
        await a.execute('UPDATE fixture_state SET marker=marker+1 WHERE id=1')
        task = asyncio.create_task(run_second())
        await wait_blocked(observer, b.get_server_pid())
        await a.execute('COMMIT')
        seen = await asyncio.wait_for(task, 8)
        final = await observer.fetchval('SELECT marker FROM fixture_state WHERE id=1')
        assert (seen, final) == (1, 2), (seen, final)
        print('gated first=' + first + ': waiter saw committed marker=1; final=2')
    finally:
        await a.close(); await b.close(); await observer.close()

async def main():
    admin = await asyncpg.connect(url, timeout=5)
    try:
        await admin.execute(f'CREATE SCHEMA {schema}')
        await admin.execute(f'SET search_path TO {schema}')
        await admin.execute('''CREATE TABLE s1_source_mapping (archive_namespace uuid, telegram_chat_id text, chat_id bigint, revision bigint);
          CREATE TABLE s1_source_observation (id uuid PRIMARY KEY, archive_namespace uuid, telegram_chat_id text);
          CREATE TABLE messages (id bigint PRIMARY KEY, chat_id bigint, text text);
          CREATE TABLE s1_source_event (source_version_id uuid PRIMARY KEY, observation_id uuid, message_id bigint, revision bigint, sort_time timestamptz);
          CREATE TABLE fixture_state (id int PRIMARY KEY, marker int);
          INSERT INTO fixture_state VALUES (1,0)''')
        await admin.execute('INSERT INTO s1_source_mapping VALUES ($1::uuid,$2,1,1)', NS, 'chat')
        await admin.execute('INSERT INTO s1_source_observation VALUES ($1::uuid,$2::uuid,$3)', OBS, NS, 'chat')
        await admin.execute("INSERT INTO messages VALUES (1,1,'synthetic')")
        await admin.execute('INSERT INTO s1_source_event VALUES ($1::uuid,$2::uuid,1,1,NULL)', SRC, OBS)
        print('PostgreSQL', await admin.fetchval('SHOW server_version'))
        await probe_deadlock()
        await gate_case('register')
        await gate_case('position')
    finally:
        await admin.execute(f'DROP SCHEMA IF EXISTS {schema} CASCADE')
        await admin.close()
        print('synthetic schema removed')

asyncio.run(main())
