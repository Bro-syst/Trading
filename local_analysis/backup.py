"""Offline backup and detached restore of the local archive, state and collector ledger.

Stop the collector and all local analysis processes before making or restoring a
backup. A restored copy requires read-only reconciliation with the target server.
The utility creates a new directory and does not overwrite existing state.
"""
import argparse
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile


def _digest(path):
    with path.open("rb") as stream:
        digest = sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
        return digest.hexdigest()


def _archive_files(root):
    if root.is_symlink() or not root.is_dir():
        raise ValueError("invalid archive directory")
    files = {}
    for parent, directories, names in os.walk(root, followlinks=False):
        parent = Path(parent)
        for name in directories:
            if (parent / name).is_symlink():
                raise ValueError("archive contains symlink")
        for name in names:
            path = parent / name
            if path.is_symlink() or not path.is_file():
                raise ValueError("archive contains non-regular file")
            files[path.relative_to(root).as_posix()] = _digest(path)
    return files


def _sqlite_copy(source, destination):
    if source.is_symlink() or not source.is_file():
        raise ValueError("state database is unavailable")
    src = sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)
    dst = sqlite3.connect(destination)
    try:
        if src.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("invalid SQLite database")
        src.backup(dst)
        if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("invalid SQLite backup")
    finally:
        src.close()
        dst.close()
    destination.chmod(0o600)


def _metadata(state):
    with closing(sqlite3.connect(state.as_uri() + "?mode=ro", uri=True)) as db:
        row = db.execute("SELECT value FROM metadata WHERE key='archive'").fetchone()
    if not row:
        raise ValueError("archive binding is missing")
    identity = json.loads(row[0])
    if not isinstance(identity, list) or len(identity) != 2 or not all(isinstance(x, str) for x in identity):
        raise ValueError("invalid archive binding")
    return identity


def _ledger_binding(ledger):
    with closing(sqlite3.connect(ledger.as_uri() + "?mode=ro", uri=True)) as db:
        table = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='metadata'").fetchone()
        row = db.execute("SELECT value FROM metadata WHERE key='archive_path'").fetchone() if table else None
    return row[0] if row else None


def _verify_ledger_binding(state, ledger, archive, namespace):
    """Require a platform-specific journal to belong to this exact archive."""
    with closing(sqlite3.connect(state.as_uri() + '?mode=ro',uri=True)) as db:
        row=db.execute("SELECT value FROM metadata WHERE key='source_binding'").fetchone()
        source=json.loads(row[0]) if row else None
        if source is not None and (not isinstance(source,list) or len(source)!=2 or source[0]!='whatsapp' or not isinstance(source[1],str) or not source[1]):
            raise ValueError('invalid source binding')
    with closing(sqlite3.connect(ledger.as_uri() + '?mode=ro',uri=True)) as db:
        tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if source and source[0]=='whatsapp':
            if len(source)!=2 or 'archive_binding' not in tables: raise ValueError('WhatsApp ledger binding is missing')
            binding=db.execute('SELECT archive,namespace,session,source FROM archive_binding WHERE singleton=1').fetchone()
            if binding != (str(archive),namespace,source[1],'whatsapp'): raise ValueError('WhatsApp ledger binding mismatch')
        else:
            if 'archive_binding' in tables: raise ValueError('ledger platform mismatch')
            binding=_ledger_binding(ledger)
            if binding is not None and binding != str(archive): raise ValueError('ledger archive binding mismatch')



def _verify_whatsapp_archive(state, archive, namespace):
    with closing(sqlite3.connect(state.as_uri()+'?mode=ro',uri=True)) as db:
        row=db.execute("SELECT value FROM metadata WHERE key='source_binding'").fetchone()
    if not row: return
    source=json.loads(row[0])
    if not isinstance(source,list) or len(source)!=2 or source[0]!='whatsapp': raise ValueError('invalid source binding')
    import importlib.util
    path=Path(__file__).resolve().parent.parent/'telegram-collector'/'waha_binding.py'
    spec=importlib.util.spec_from_file_location('_backup_waha_binding',path); module=importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    binding=module.read_binding(archive,session=source[1])
    if binding['namespace'] != namespace: raise ValueError('WhatsApp archive namespace mismatch')



def backup(archive, state, ledger, destination):
    archive, state, ledger, destination = [Path(p).expanduser().absolute() for p in (archive, state, ledger, destination)]
    if destination.exists() or not destination.parent.is_dir():
        raise ValueError("backup destination must be new")
    if archive.is_symlink() or state.is_symlink() or ledger.is_symlink():
        raise ValueError("symlink input")
    archive, state, ledger = archive.resolve(), state.resolve(), ledger.resolve()
    destination = destination.parent.resolve() / destination.name
    if archive in state.parents or archive in ledger.parents or destination == archive or archive in destination.parents:
        raise ValueError("separate state and backup required")
    identity = _metadata(state)
    if identity[0] != str(archive):
        raise ValueError("state archive binding mismatch")
    _verify_ledger_binding(state,ledger,archive,identity[1])
    _verify_whatsapp_archive(state,archive,identity[1])
    files = _archive_files(archive)
    with tempfile.TemporaryDirectory(prefix=".local-backup-", dir=destination.parent) as temp:
        staged = Path(temp) / "result"
        staged.mkdir(mode=0o700)
        shutil.copytree(archive, staged / "archive", symlinks=False)
        _sqlite_copy(state, staged / "state.sqlite")
        _sqlite_copy(ledger, staged / "ledger.sqlite")
        _verify_ledger_binding(staged / 'state.sqlite',staged / 'ledger.sqlite',archive,identity[1])
        _verify_whatsapp_archive(staged / 'state.sqlite',staged / 'archive',identity[1])
        if _archive_files(staged / "archive") != files or _archive_files(archive) != files:
            raise ValueError("archive changed during backup")
        manifest = {"version": 1, "archive_path": str(archive), "namespace": identity[1], "files": files,
                    "state_sha256": _digest(staged / "state.sqlite"), "ledger_sha256": _digest(staged / "ledger.sqlite")}
        (staged / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, sort_keys=True), encoding="utf-8")
        (staged / "manifest.json").chmod(0o600)
        staged.rename(destination)
    return {"path": str(destination), "namespace": identity[1], "files": len(files)}



def _mark_restoration(db):
    """Mark all local facts requiring proof after an explicitly declared restore."""
    if db.execute("SELECT 1 FROM metadata WHERE key='restore_barrier'").fetchone():
        raise ValueError("restore barrier already active")
    # Restored local evidence can precede or follow the server backup.
    # Preserve prior evidence, and require read-only reconciliation.
    db.execute("INSERT INTO events(task_id,kind,data) VALUES (NULL,'restore',?)",
               (json.dumps({"server_reconciliation": "required"}),))
    db.execute("INSERT INTO metadata(key,value) VALUES ('restore_barrier','required') "
               "ON CONFLICT(key) DO UPDATE SET value='required'")
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "submissions" in tables:
        db.execute("CREATE TABLE IF NOT EXISTS restored_unstarted(submission_id TEXT PRIMARY KEY)")
        db.execute("CREATE TABLE IF NOT EXISTS restored_resumable(submission_id TEXT PRIMARY KEY, steps TEXT NOT NULL)")
        db.execute("DELETE FROM restored_unstarted")
        db.execute("DELETE FROM restored_resumable")
        for identifier, state, raw in db.execute("SELECT id,state,result FROM submissions").fetchall():
            result = json.loads(raw)
            if state in ("queued", "running") and all(item.get("state") == "queued" for item in result):
                started = ("submission_steps" in tables and db.execute(
                    "SELECT 1 FROM submission_steps WHERE submission_id=? AND state!='prepared' LIMIT 1",
                    (identifier,)).fetchone())
                if not started:
                    db.execute("INSERT OR IGNORE INTO restored_unstarted VALUES (?)", (identifier,))
            for item in result:
                if item["state"] == "saved":
                    db.execute("INSERT INTO events(task_id,kind,data) VALUES (NULL,'restore_prior_result',?)",
                               (json.dumps({"submission_id": identifier, "position_id": item["position_id"],
                                            "result": item}, ensure_ascii=False, sort_keys=True,
                                           separators=(",", ":")),))
                    item["readback"] = None
                    item["reconciliation"] = None
                if item["state"] in ("queued", "running", "saved"):
                    item["state"] = "unknown"
            restored_state = "unknown" if state in ("queued", "running", "completed") else state
            db.execute("UPDATE submissions SET state=?,result=? WHERE id=?",
                       (restored_state, json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":")), identifier))
    for task_id, position_id, raw in db.execute("SELECT task_id,id,data FROM drafts").fetchall():
        draft = json.loads(raw)
        if draft.get("status") in ("saved", "submitting"):
            draft["status"] = "unknown"
            db.execute("UPDATE drafts SET data=? WHERE task_id=? AND id=?",
                       (json.dumps(draft, ensure_ascii=False, sort_keys=True, separators=(",", ":")), task_id, position_id))
    if "submission_steps" in tables:
        db.execute("UPDATE submission_steps SET state='unknown' WHERE state='sending'")
        if 'protocol' in {r[1] for r in db.execute('PRAGMA table_info(submission_steps)')}:
            db.execute("UPDATE submission_steps SET state='unknown' WHERE protocol='position-v4' AND state IN ('prepared','sending','confirmed')")
    if 'wa_wire_steps' in tables:
        # An older copy cannot prove that a prepared request was not sent later.
        db.execute("UPDATE wa_wire_steps SET state='unknown' WHERE state IN ('prepared','sending','received','operation_confirmed','verified')")
    binding=db.execute("SELECT value FROM metadata WHERE key='source_binding'").fetchone()
    if 'mapping_operations' in tables and binding and json.loads(binding[0])[0]=='whatsapp':
        db.execute("UPDATE mapping_operations SET state='restore_unverified' WHERE state IN ('pending','sending','confirmed')")
        if 'wa_wire_steps' in tables:
            db.execute("UPDATE mapping_operations SET state='restore_unverified' WHERE state='rejected' AND EXISTS (SELECT 1 FROM wa_wire_steps WHERE step_id='mapping:' || mapping_operations.key)")
    db.execute("UPDATE claim_checks SET state='unknown' WHERE state='current'")


def mark_server_restored(state):
    """Block writes after the operator restored the server; run offline."""
    state = Path(state).expanduser().absolute()
    if state.is_symlink() or not state.is_file():
        raise ValueError("state database is unavailable")
    with closing(sqlite3.connect(state)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        _mark_restoration(db)
    return {"reconciliation": "required"}

def recover_position(state, task_id, origin_event_id):
    """Reconstruct only from protected origin evidence in a stopped restored copy."""
    state = Path(state).expanduser().absolute()
    if state.is_symlink() or not state.is_file():
        raise ValueError("state database is unavailable")
    from .recovery import recover
    with closing(sqlite3.connect(state)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN IMMEDIATE")
        return recover(db, task_id, origin_event_id)


def restore(source, destination):
    source, destination = [Path(p).expanduser().absolute() for p in (source, destination)]
    if source.is_symlink() or not source.is_dir() or destination.exists() or not destination.parent.is_dir():
        raise ValueError("restore requires a new destination")
    source = source.resolve()
    destination = destination.parent.resolve() / destination.name
    if source == destination or source in destination.parents:
        raise ValueError("restore destination must be outside backup")
    allowed = {"archive", "state.sqlite", "ledger.sqlite", "manifest.json"}
    if {item.name for item in source.iterdir()} != allowed or any((source / name).is_symlink() for name in allowed):
        raise ValueError("invalid backup contents")
    manifest = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
    if (set(manifest) != {"version", "archive_path", "namespace", "files", "state_sha256", "ledger_sha256"}
            or manifest["version"] != 1 or _archive_files(source / "archive") != manifest["files"]
            or _digest(source / "state.sqlite") != manifest["state_sha256"]
            or _digest(source / "ledger.sqlite") != manifest["ledger_sha256"]
            or _metadata(source / "state.sqlite") != [manifest["archive_path"], manifest["namespace"]]):
        raise ValueError("backup integrity mismatch")
    _verify_ledger_binding(source / 'state.sqlite',source / 'ledger.sqlite',manifest['archive_path'],manifest['namespace'])
    _verify_whatsapp_archive(source / 'state.sqlite',source / 'archive',manifest['namespace'])
    with tempfile.TemporaryDirectory(prefix=".local-restore-", dir=destination.parent) as temp:
        staged = Path(temp) / "result"
        shutil.copytree(source, staged, symlinks=False)
        restored_archive = str(destination / "archive")
        with closing(sqlite3.connect(staged / "state.sqlite")) as db, db:
            db.execute("UPDATE metadata SET value=? WHERE key='archive'",
                       (json.dumps([restored_archive, manifest["namespace"]]),))
            _mark_restoration(db)
        with closing(sqlite3.connect(staged / "ledger.sqlite")) as db, db:
            wa_table=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='archive_binding'").fetchone()
            if wa_table:
                changed=db.execute("UPDATE archive_binding SET archive=? WHERE singleton=1 AND archive=? AND namespace=? AND source='whatsapp'",(restored_archive,manifest['archive_path'],manifest['namespace']))
                if changed.rowcount != 1: raise ValueError('WhatsApp ledger binding changed')
            table = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='metadata'").fetchone()
            if table:
                db.execute("UPDATE metadata SET value=? WHERE key='archive_path'", (restored_archive,))
        (staged / "manifest.json").unlink()
        staged.rename(destination)
    return {"path": str(destination), "namespace": manifest["namespace"], "reconciliation": "required"}


def acknowledge(state):
    """Finish an offline restoration after all affected submissions are reconciled."""
    state = Path(state).expanduser().absolute()
    if state.is_symlink() or not state.is_file():
        raise ValueError("state database is unavailable")
    with closing(sqlite3.connect(state)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT value FROM metadata WHERE key='restore_barrier'").fetchone()
        if row is None:
            raise ValueError("restore barrier is absent")
        tables = {item[0] for item in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if 'submission_steps' in tables and 'protocol' in {r[1] for r in db.execute('PRAGMA table_info(submission_steps)')}:
            if db.execute("SELECT 1 FROM submission_steps WHERE protocol='position-v4' AND state IN ('prepared','sending','unknown') LIMIT 1").fetchone():
                raise ValueError('WhatsApp position reconciliation is incomplete')
            if db.execute("SELECT 1 FROM submission_steps WHERE protocol='position-v4' LIMIT 1").fetchone():
                if 'submissions' not in tables or db.execute("SELECT 1 FROM submission_steps x LEFT JOIN submissions s ON s.id=x.submission_id WHERE x.protocol='position-v4' AND (s.id IS NULL OR s.approval_key IS NULL) LIMIT 1").fetchone():
                    raise ValueError('WhatsApp position approval is missing')
        if 'wa_wire_steps' in tables and db.execute("SELECT 1 FROM wa_wire_steps WHERE state IN ('prepared','sending','received','unknown','operation_confirmed') LIMIT 1").fetchone():
            raise ValueError('WhatsApp source reconciliation is incomplete')
        binding=db.execute("SELECT value FROM metadata WHERE key='source_binding'").fetchone()
        if binding and json.loads(binding[0])[0]=='whatsapp' and 'mapping_operations' in tables and db.execute("SELECT 1 FROM mapping_operations WHERE state IN ('pending','sending','restore_unverified') LIMIT 1").fetchone():
            raise ValueError('WhatsApp mapping reconciliation is incomplete')
        table = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='submissions'").fetchone()
        if table:
            for identifier, submission_state, raw in db.execute("SELECT id,state,result FROM submissions"):
                results = json.loads(raw)
                pending = db.execute("SELECT 1 FROM restored_unstarted WHERE submission_id=?", (identifier,)).fetchone()
                if pending:
                    if submission_state != "unknown" or any(item.get("state") != "unknown" for item in results):
                        raise ValueError("unstarted queue state changed")
                    if db.execute("SELECT 1 FROM submission_steps WHERE submission_id=? AND state!='prepared' LIMIT 1",
                                  (identifier,)).fetchone():
                        raise ValueError("unstarted queue was dispatched")
                    continue
                verified = db.execute("SELECT steps FROM restored_resumable WHERE submission_id=?",
                                      (identifier,)).fetchone()
                if verified:
                    current = [{"id": row[0], "state": row[1], "body_sha256": row[2]}
                               for row in db.execute("SELECT id,state,body_sha256 FROM submission_steps "
                                                     "WHERE submission_id=? ORDER BY id", (identifier,))]
                    if (submission_state != "partial" or current != json.loads(verified[0])
                            or any(item.get("state") not in ("saved", "partial") for item in results)
                            or any(item.get("state") == "saved" and
                                   ((item.get("reconciliation") or {}).get("comparison") or {}).get("status") != "match"
                                   for item in results)
                            or not any(item["state"] == "confirmed" for item in current)
                            or not all(item["state"] in ("prepared", "confirmed") for item in current)):
                        raise ValueError("partial queue state changed")
                    continue
                if submission_state in ("queued", "running", "unknown", "partial"):
                    raise ValueError("server reconciliation is incomplete")
                for item in results:
                    if item.get("state") == "saved":
                        reconciliation = item.get("reconciliation") or {}
                        if (reconciliation.get("comparison") or {}).get("status") != "match":
                            raise ValueError("server reconciliation is incomplete")
                    elif item.get("state") != "rejected":
                        raise ValueError("server reconciliation is incomplete")
        if table:
            for identifier, raw in db.execute("""SELECT s.id,s.result FROM submissions s
                    JOIN restored_unstarted r ON r.submission_id=s.id""").fetchall():
                results = json.loads(raw)
                for item in results:
                    item["state"] = "queued"
                    row = db.execute("SELECT data FROM drafts WHERE id=?", (item["position_id"],)).fetchone()
                    if row:
                        draft = json.loads(row[0])
                        if draft.get("status") != "unknown":
                            raise ValueError("unstarted draft state changed")
                        draft["status"] = "submitting"
                        db.execute("UPDATE drafts SET data=? WHERE id=?", (json.dumps(draft, ensure_ascii=False,
                                   sort_keys=True, separators=(",", ":")), item["position_id"]))
                db.execute("UPDATE submissions SET state='queued',result=? WHERE id=?",
                           (json.dumps(results, ensure_ascii=False, sort_keys=True, separators=(",", ":")), identifier))
        db.execute("DELETE FROM metadata WHERE key='restore_barrier'")
        db.execute("INSERT INTO events(task_id,kind,data) VALUES (NULL,'restore_acknowledged',?)",
                   (json.dumps({"server_reconciliation": "completed"}),))
    return {"reconciliation": "acknowledged"}


def restore_status(state):
    state=Path(state).expanduser().absolute()
    if state.is_symlink() or not state.is_file(): raise ValueError('state database is unavailable')
    state=state.resolve()
    with closing(sqlite3.connect(state.as_uri()+'?mode=ro',uri=True)) as db:
        tables={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        barrier=bool(db.execute("SELECT 1 FROM metadata WHERE key='restore_barrier'").fetchone())
        mappings=[{'key':r[0],'state':r[1]} for r in db.execute("SELECT key,state FROM mapping_operations WHERE state='restore_unverified'")] if 'mapping_operations' in tables else []
        sources=[{'step_id':r[0],'state':r[1]} for r in db.execute("SELECT step_id,state FROM wa_wire_steps WHERE command='wa-source-event-register-v2' AND state!='verified'")] if 'wa_wire_steps' in tables else []
        positions=[]
        if 'submission_steps' in tables and 'protocol' in {r[1] for r in db.execute('PRAGMA table_info(submission_steps)')}:
            positions=[{'step_id':r[0],'state':r[1]} for r in db.execute("SELECT id,state FROM submission_steps WHERE protocol='position-v4' AND state!='confirmed'")]
        return {'restore_barrier':barrier,'mappings':mappings,'sources':sources,'positions':positions}


def reconcile_wa(state,archive,namespace,session,step_id,kind):
    from .target_config import from_environment
    from .store import LocalStore
    from .whatsapp_source import WhatsAppSource
    from .whatsapp_restore import reconcile_source,reconcile_position
    client=from_environment(os.environ)
    if client is None: raise ValueError('agent target configuration is required')
    source=WhatsAppSource(archive,namespace,session); store=LocalStore(state,source)
    if kind=='source': reconcile_source(store,source,client.agent,step_id)
    else: reconcile_position(store,source,client.agent,step_id)
    return {'step_id':step_id,'status':'verified'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    copy_parser = commands.add_parser("backup")
    copy_parser.add_argument("--archive", required=True)
    copy_parser.add_argument("--state", required=True)
    copy_parser.add_argument("--ledger", required=True)
    copy_parser.add_argument("--destination", required=True)
    restore_parser = commands.add_parser("restore")
    restore_parser.add_argument("--source", required=True)
    restore_parser.add_argument("--destination", required=True)
    marker_parser = commands.add_parser("mark-server-restored")
    marker_parser.add_argument("--state", required=True)
    acknowledge_parser = commands.add_parser("acknowledge")
    acknowledge_parser.add_argument("--state", required=True)
    recovery_parser = commands.add_parser("recover-position")
    recovery_parser.add_argument("--state", required=True)
    recovery_parser.add_argument("--task-id", required=True)
    recovery_parser.add_argument("--origin-event-id", required=True, type=int)
    status_parser = commands.add_parser('restore-status')
    status_parser.add_argument('--state',required=True)
    for kind in ('source','position'):
        command = commands.add_parser('reconcile-wa-'+kind)
        for option in ('state','archive','namespace','session','step-id'): command.add_argument('--'+option,required=True)
    args = parser.parse_args()
    try:
        if args.action == "backup":
            result = backup(args.archive, args.state, args.ledger, args.destination)
        elif args.action == "restore":
            result = restore(args.source, args.destination)
        elif args.action == "mark-server-restored":
            result = mark_server_restored(args.state)
        elif args.action == "recover-position":
            result = recover_position(args.state, args.task_id, args.origin_event_id)
        elif args.action == 'restore-status':
            result = restore_status(args.state)
        elif args.action in ('reconcile-wa-source','reconcile-wa-position'):
            result = reconcile_wa(args.state,args.archive,args.namespace,args.session,args.step_id,args.action.rsplit('-',1)[1])
        else:
            result = acknowledge(args.state)
        print(json.dumps(result, ensure_ascii=False))
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.exit(1, f"Local backup or restore failed: {error}\n")
    except Exception as error:
        from .store import Fault
        if isinstance(error, Fault): parser.exit(1, f"Local backup or restore failed: {error.code}\n")
        raise


if __name__ == "__main__":
    main()
