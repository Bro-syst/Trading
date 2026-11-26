"""Unregistered migration draft; never invoked by application migration.

The caller must isolate a disposable database and stop every other process.
This remains incomplete until legacy isolation, permissions, files, recovery,
full API lifecycle and release tests are implemented.
When registered it takes the next free version (v20-v26 are Telegram, v27 is
reserved for the product-groups package). It applies on top of the current
released schema, and the WA objects it creates switch the WA filters on
(platform_pg_legacy_visibility.wa_schema).
"""
from pathlib import Path
from sqlalchemy import text

import platform_pg_migrate
from platform_pg_wa_migration_audit import audit_legacy_sources


async def apply_draft(connection, *, expected_database, source_root=None):
    target = (await connection.execute(text('SELECT current_database(), current_schema()'))).one()
    if (not expected_database or target[0] != expected_database or not target[1]
            or not target[1].startswith(('test_source_', 'test_http_'))):
        raise ValueError('migration draft requires the dedicated synthetic test schema')
    version = await connection.scalar(text('SELECT version FROM platform_schema_version'))
    if version != platform_pg_migrate.VERSION:
        raise ValueError(f'expected schema v{platform_pg_migrate.VERSION}')
    await audit_legacy_sources(connection, source_root=source_root)
    constraints = (await connection.execute(text('''SELECT conname, pg_get_constraintdef(oid) AS definition
        FROM pg_constraint WHERE conrelid='s1_position'::regclass AND contype='c'
        AND pg_get_constraintdef(oid) LIKE '%contract_version%' '''))).mappings().all()
    if len(constraints) != 1 or constraints[0]['definition'] != 'CHECK ((contract_version = ANY (ARRAY[2, 3])))':
        raise ValueError('unexpected position version constraint')
    # Identifier comes from the selected schema's PostgreSQL catalog, not input.
    quoted = connection.dialect.identifier_preparer.quote(constraints[0]['conname'])
    script = Path(__file__).with_name('platform_pg_wa_migration_draft.sql').read_text(encoding='utf-8')
    raw = await connection.get_raw_connection()
    await raw.driver_connection.execute(script)
    await connection.execute(text(f'ALTER TABLE s1_position DROP CONSTRAINT {quoted}'))
    await connection.execute(text('ALTER TABLE s1_position ADD CONSTRAINT s1_position_contract_version_wa_check CHECK (contract_version IN (2,3,4))'))
    # Deliberately does not advance platform_schema_version or expose capability.
