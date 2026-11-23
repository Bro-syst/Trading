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


def backup(archive, state, ledger, destination):
    archive, state, ledger, destination = [Path(p).expanduser().absolute() for p in (archive, state, ledger, destination)]
    if destination.exists() or not destination.parent.is_dir():
        raise ValueError("backup destination must be new")
    if archive.is_symlink() or state.is_symlink() or ledger.is_symlink():
        raise ValueError("symlink input")
    archive, state, ledger = archive.resolve(), state.resolve(), ledger.resolve()
    if archive in state.parents or archive in ledger.parents or destination == archive or archive in destination.parents:
        raise ValueError("separate state and backup required")
    identity = _metadata(state)
    if identity[0] != str(archive):
        raise ValueError("state archive binding mismatch")
    binding = _ledger_binding(ledger)
    if binding is not None and binding != str(archive):
        raise ValueError("ledger archive binding mismatch")
    files = _archive_files(archive)
    with tempfile.TemporaryDirectory(prefix=".local-backup-", dir=destination.parent) as temp:
        staged = Path(temp) / "result"
        staged.mkdir(mode=0o700)
        shutil.copytree(archive, staged / "archive", symlinks=False)
        _sqlite_copy(state, staged / "state.sqlite")
        _sqlite_copy(ledger, staged / "ledger.sqlite")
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
    if _ledger_binding(source / "ledger.sqlite") not in (None, manifest["archive_path"]):
        raise ValueError("ledger archive binding mismatch")
    with tempfile.TemporaryDirectory(prefix=".local-restore-", dir=destination.parent) as temp:
        staged = Path(temp) / "result"
        shutil.copytree(source, staged, symlinks=False)
        restored_archive = str(destination / "archive")
        with closing(sqlite3.connect(staged / "state.sqlite")) as db, db:
            db.execute("UPDATE metadata SET value=? WHERE key='archive'",
                       (json.dumps([restored_archive, manifest["namespace"]]),))
            _mark_restoration(db)
        with closing(sqlite3.connect(staged / "ledger.sqlite")) as db, db:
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
        else:
            result = acknowledge(args.state)
        print(json.dumps(result, ensure_ascii=False))
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.exit(1, f"Local backup or restore failed: {error}\n")


if __name__ == "__main__":
    main()
