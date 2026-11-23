import copy
import json
import sqlite3
from uuid import uuid4

from local_analysis.prepare_snapshot import snapshot_hash
from local_analysis.readback import validate_v3
from local_analysis.submission_service import SubmissionService, empty_position
from tests.test_local_readback import fixture


def test_historical_conflict_uses_verified_saved_snapshot_after_restart(tmp_path):
    snapshot, pid, _, show, _ = fixture()
    snapshot['id'] = str(uuid4())
    snapshot['hash'] = snapshot_hash(snapshot)
    item = empty_position(pid)
    item.update(state='position_conflict', position_conflict={'state': 'observed', 'current': show['position'],
                'revision': show['revision'], 'observed_at': '2026-11-22T10:00:00Z'})
    path = tmp_path / 'state.sqlite'
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE submissions(id TEXT, snapshot_id TEXT, state TEXT, result TEXT, plan TEXT)')
        db.execute('CREATE TABLE submission_steps(id TEXT, position_id TEXT, name TEXT, state TEXT, submission_id TEXT)')
        db.execute('CREATE TABLE approved_snapshots(id TEXT, data TEXT)')
        db.execute('INSERT INTO approved_snapshots VALUES (?,?)', (snapshot['id'], json.dumps({'snapshot': snapshot})))
        db.execute('INSERT INTO submissions VALUES (?,?,?,?,?)', ('s', snapshot['id'], 'failed', json.dumps([item]),
            json.dumps([{'template': {'position_id': pid, 'confirmation': {'snapshot_id': snapshot['id'], 'snapshot_hash': snapshot['hash']}}}])))
    service = object.__new__(SubmissionService)
    def read():
        with sqlite3.connect(path) as db:
            db.row_factory = sqlite3.Row
            return service.show(db, None, 's')['submission']['positions'][0]['position_conflict']
    conflict = read()
    assert conflict['confirmed']['card'] == snapshot['positions'][0]['card']
    assert conflict['confirmed']['local_position_revision'] == snapshot['positions'][0]['draft_revision']
    assert conflict['revision'] == 's1'
    assert validate_v3('local', 'PositionConflictObservation', conflict)
    with sqlite3.connect(path) as db:
        changed = copy.deepcopy(snapshot)
        changed['positions'][0]['card']['company']['name'] = 'tampered'
        changed['hash'] = snapshot_hash(changed)
        db.execute('UPDATE approved_snapshots SET data=?', (json.dumps({'snapshot': changed}),))
    assert read()['confirmed']['state'] == 'unavailable'
    with sqlite3.connect(path) as db:
        db.execute('UPDATE approved_snapshots SET data=?', (json.dumps({'snapshot': snapshot}),))
        item['position_conflict']['current']['summary']['position_id'] = str(uuid4())
        db.execute('UPDATE submissions SET result=?', (json.dumps([item]),))
    conflict = read()
    assert conflict['state'] == 'unavailable' and conflict['reason'] == 'invalid_response'
    assert conflict['confirmed']['state'] == 'available'
    assert validate_v3('local', 'PositionConflictObservation', conflict)
    item['position_conflict'] = {'state': 'pending', 'current': None}
    with sqlite3.connect(path) as db:
        db.execute('UPDATE submissions SET result=?', (json.dumps([item]),))
    assert validate_v3('local', 'PositionConflictObservation', read())
