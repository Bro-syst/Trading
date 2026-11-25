"""Local approval and durable queue for the v3 position writer."""
from datetime import datetime, timezone
import re
import secrets
import json
from threading import Thread
from uuid import UUID

from .archive import ArchiveUnavailable, source_edits
from .frozen_sources import compile_sources, freeze_source_orders
from .prepare_snapshot import build_snapshot, snapshot_hash
from .readback import compare_position, validate_v3
from .store import Fault
from .submission import DefiniteRejection, PositionWriter, StepJournal, UnknownReply, confirm_template


def now():
    return datetime.now(timezone.utc).isoformat()


def position(snapshot, position_id):
    return next(item for item in snapshot["positions"] if item["position_id"] == position_id)


def empty_position(position_id):
    return {"position_id": position_id, "state": "queued", "steps": [], "readback": None, "reconciliation": None,
            "markdown_state": "not_updated",
            "server_ids": {"offer_id": None, "term_ids": [], "company_id": None, "invoice_id": None}}


def conflict_confirmed(saved, snapshot_id, position_id, plan):
    """Project only the verified, originally confirmed position; never consult the archive."""
    unavailable = {"state": "unavailable", "local_position_revision": None, "card": None, "client_text": None}
    try:
        snapshot = json.loads(saved)["snapshot"]
        matching = [p["template"] for p in json.loads(plan) if p["template"]["position_id"] == position_id]
        if len(matching) != 1:
            return unavailable
        confirmation = matching[0]["confirmation"]
        if (snapshot["id"] != snapshot_id or confirmation["snapshot_id"] != snapshot_id or
                confirmation["snapshot_hash"] != snapshot["hash"] or snapshot_hash(snapshot) != snapshot["hash"]):
            return unavailable
        matches = [p for p in snapshot["positions"] if p["position_id"] == position_id]
        if len(matches) != 1:
            return unavailable
        item = matches[0]
        if not validate_v3("local", "SnapshotCard", item["card"]):
            return unavailable
        if not isinstance(item["draft_revision"], str) or not item["draft_revision"]:
            return unavailable
        if item["client_text"] is not None and not isinstance(item["client_text"], str):
            return unavailable
        return {"state": "available", "local_position_revision": item["draft_revision"],
                "card": item["card"], "client_text": item["client_text"]}
    except (KeyError, TypeError, ValueError, Fault):
        return unavailable


class SubmissionService:
    def __init__(self, store, target, ledger_path=None):
        self.store = store
        self.ledger_path = ledger_path
        self.target = target
        self.journal = StepJournal(store)
        self.cursor_key = secrets.token_bytes(32)
        self.writer = PositionWriter(self.journal, target)
        self.journal.interrupted()
        with store.transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS approved_snapshots(
                id TEXT PRIMARY KEY, task_id TEXT NOT NULL, data TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS submissions(
                id TEXT PRIMARY KEY, snapshot_id TEXT NOT NULL UNIQUE, state TEXT NOT NULL,
                plan TEXT NOT NULL, result TEXT NOT NULL, approval_key TEXT)""")
            if "approval_key" not in {row["name"] for row in db.execute("PRAGMA table_info(submissions)")}:
                db.execute("ALTER TABLE submissions ADD COLUMN approval_key TEXT")
            db.execute("""CREATE TABLE IF NOT EXISTS markdown_confirmations(
                submission_id TEXT PRIMARY KEY, source_ref TEXT NOT NULL, reason TEXT NOT NULL,
                confirmed_at TEXT NOT NULL, actor_ref TEXT NOT NULL)""")
            db.execute("CREATE TABLE IF NOT EXISTS restored_unstarted(submission_id TEXT PRIMARY KEY)")
            db.execute("CREATE TABLE IF NOT EXISTS restored_resumable(submission_id TEXT PRIMARY KEY, steps TEXT NOT NULL)")
            for row in db.execute("SELECT id,result FROM submissions WHERE state='running'").fetchall():
                result = json.loads(row["result"])
                for item in result:
                    if item["state"] == "queued":
                        item["state"] = "unknown"
                db.execute("UPDATE submissions SET state='unknown',result=? WHERE id=?",
                           (store.encode(result), row["id"]))

    def resume_queue(self):
        with self.store.connect() as db:
            if db.execute("SELECT 1 FROM metadata WHERE key='restore_barrier'").fetchone():
                return
            ids = [row["id"] for row in db.execute("""SELECT id FROM submissions WHERE state='queued'
                AND id NOT IN (SELECT submission_id FROM restored_unstarted)
                AND id NOT IN (SELECT submission_id FROM restored_resumable)""")]
        for identifier in ids:
            Thread(target=self.work, args=(identifier,), daemon=True).start()

    def prepare(self, db, store, task, body):
        row = db.execute("SELECT data FROM mappings WHERE chat_id=?", (task["chat_id"],)).fetchone()
        if row is None:
            raise Fault(422, "blocked")
        mapping = json.loads(row["data"])
        target = {"instance_ref": self.target.instance_ref, "archive_chat_id": task["chat_id"],
                  "target_chat_id": mapping["target_chat_id"], "mapping_revision": mapping["revision"],
                  "label": mapping["target_name"], "origin": self.target.origin}
        result = {"schema_version": 3, **build_snapshot(db, store, task, body["position_ids"], target)}
        if not validate_v3("local", "PrepareResponse", result):
            raise Fault(422, "blocked")
        db.execute("INSERT INTO approved_snapshots VALUES (?,?,?)",
                   (result["snapshot"]["id"], task["id"], store.encode(result)))
        return result

    def raw_preview(self, db, store, task_id, snapshot_id, source_version_id):
        row = db.execute("SELECT data FROM approved_snapshots WHERE id=? AND task_id=?",
                         (snapshot_id, task_id)).fetchone()
        if row is None:
            raise Fault(404, "not_found")
        snapshot = json.loads(row["data"])["snapshot"]
        task = store.task(db, task_id, snapshot["task_revision"])
        if snapshot_hash(snapshot) != snapshot["hash"]:
            raise Fault(409, "snapshot_changed")
        if not any(source["local_source_version_id"] == source_version_id
                   for position in snapshot["positions"] for source in position["sources"]):
            raise Fault(404, "not_found")
        from .routes import verify_source
        version = verify_source(db, store.archive, task, source_version_id, with_record=True)
        return {"schema_version": 3, "snapshot_id": snapshot_id, "snapshot_hash": snapshot["hash"],
                "source_version_id": source_version_id, "raw_update_sha256": version["sha256"],
                "raw_update_json": version["raw"]}

    def verify_new_approval(self, key):
        if not self.target.enforce_position_contract:
            return
        with self.store.connect() as db:
            if db.execute("SELECT 1 FROM operations WHERE key=?", (key,)).fetchone():
                return
        try:
            self.target.verify_publication()
        except DefiniteRejection as error:
            code = error.code if error.code in ("unsupported_capability", "target_changed") else "server_unavailable"
            raise Fault(409 if code != "server_unavailable" else 503, code) from None
        except (UnknownReply, OSError):
            raise Fault(503, "server_unavailable") from None

    def queue(self, db, store, body, *, key):
        if db.execute("SELECT 1 FROM metadata WHERE key='restore_barrier'").fetchone():
            raise Fault(409, "snapshot_changed")
        try:
            if str(UUID(body["submission_id"])) != body["submission_id"]:
                raise ValueError()
        except ValueError:
            raise Fault(422, "invalid_input") from None
        row = db.execute("SELECT * FROM approved_snapshots WHERE id=?", (body["snapshot_id"],)).fetchone()
        if row is None:
            raise Fault(404, "not_found")
        approved = json.loads(row["data"])
        snapshot = approved["snapshot"]
        expected = [item["position_id"] for item in snapshot["positions"]]
        if (body["snapshot_hash"] != snapshot["hash"] or snapshot_hash(snapshot) != snapshot["hash"]
                or set(expected) != set(body["position_ids"]) or snapshot["target"]["instance_ref"] != self.target.instance_ref):
            raise Fault(409, "snapshot_changed")
        if approved["blocking"]:
            raise Fault(422, "blocked")
        prior = db.execute("SELECT * FROM submissions WHERE id=? OR snapshot_id=?",
                           (body["submission_id"], snapshot["id"])).fetchone()
        if prior:
            if (prior["id"], prior["snapshot_id"], prior["approval_key"]) != (body["submission_id"], snapshot["id"], key):
                raise Fault(409, "idempotency_conflict")
            return {"schema_version": 3, "submission_id": prior["id"], "state": "queued"}
        task = store.task(db, row["task_id"], snapshot["task_revision"])
        current = build_snapshot(db, store, task, expected, snapshot["target"])
        if current["blocking"] or current["snapshot"]["hash"] != snapshot["hash"]:
            raise Fault(409, "snapshot_changed")
        approved_at = now()
        plan = []
        for pid in expected:
            sources, files = compile_sources(db, store, snapshot, pid)
            template = confirm_template(snapshot, pid, store.archive.namespace, approved_at)
            source_orders = freeze_source_orders(db, store, (vid for vid, _ in sources))
            plan.append({"template": template, "sources": sources, "files": files, "source_orders": source_orders})
            draft_row = db.execute("SELECT data FROM drafts WHERE task_id=? AND id=?", (task["id"], pid)).fetchone()
            draft = json.loads(draft_row["data"])
            draft["status"] = "submitting"
            db.execute("UPDATE drafts SET data=? WHERE task_id=? AND id=?", (store.encode(draft), task["id"], pid))
        result = [empty_position(pid) for pid in expected]
        db.execute("INSERT INTO submissions VALUES (?,?,'queued',?,?,?)",
                   (body["submission_id"], snapshot["id"], store.encode(plan), store.encode(result), key))
        return {"schema_version": 3, "submission_id": body["submission_id"], "state": "queued"}

    def show(self, db, store, submission_id, *, include_source_edits=True):
        row = db.execute("SELECT * FROM submissions WHERE id=?", (submission_id,)).fetchone()
        if row is None:
            raise Fault(404, "not_found")
        result = json.loads(row["result"])
        steps = db.execute("""SELECT id,position_id,name,state FROM submission_steps
                             WHERE submission_id=? ORDER BY rowid""", (submission_id,)).fetchall()
        by_position = {record["position_id"]: record for record in result}
        for step in steps:
            by_position[step["position_id"]]["steps"].append(
                {"step_id": step["id"], "name": step["name"], "state": step["state"]})
        if any(item.get("state") == "position_conflict" for item in result):
            saved = db.execute("SELECT data FROM approved_snapshots WHERE id=?", (row["snapshot_id"],)).fetchone()
            for item in result:
                if item.get("state") != "position_conflict" or not isinstance(item.get("position_conflict"), dict):
                    continue
                conflict = item["position_conflict"]
                if conflict.get("state") == "observed":
                    try:
                        current = conflict["current"]
                        if (current["summary"]["position_id"] != item["position_id"] or
                                current["summary"]["revision"] != conflict["revision"] or
                                current["enrichment"]["server_revision"] != conflict["revision"]):
                            raise ValueError()
                    except (KeyError, TypeError, ValueError):
                        conflict = item["position_conflict"] = {"state": "unavailable", "current": None,
                                                                "reason": "invalid_response"}
                conflict["confirmed"] = conflict_confirmed(saved["data"] if saved else "{}", row["snapshot_id"], item["position_id"], row["plan"])
        # Readback remains available when the separate collector archive is offline.
        index = None
        if include_source_edits and any(item["state"] == "saved" for item in result):
            try:
                index = store.archive.index()
            except ArchiveUnavailable:
                pass
        if index is not None:
            saved = db.execute("SELECT data FROM approved_snapshots WHERE id=?", (row["snapshot_id"],)).fetchone()
            if saved:
                snapshot = json.loads(saved["data"])["snapshot"]
                frozen = {p["position_id"]: p for p in snapshot["positions"]}
                for item in result:
                    if item["state"] == "saved" and item["position_id"] in frozen:
                        sources = frozen[item["position_id"]]["sources"]
                        item["source_edits"] = source_edits(index, [s["local_source_version_id"] for s in sources])
        return {"schema_version": 3, "submission": {"id": submission_id, "state": row["state"], "positions": result}}

    def by_key(self, db, store, key):
        row = db.execute("SELECT id FROM submissions WHERE approval_key=?", (key,)).fetchone()
        if row is None:
            raise Fault(404, "not_found")
        return self.show(db, store, row["id"])

    def list_for_task(self, db, store, query):
        from platform_pg_company_queries import _decode_cursor, _encode_cursor
        from .submission import canonical

        task_id = query.get("task_id")
        limit_text = query.get("limit", "50")
        try:
            if task_id is not None:
                if str(UUID(task_id)) != task_id:
                    raise ValueError()
                store.task(db, task_id)
            limit = int(limit_text)
            if not 1 <= limit <= 100 or str(limit) != limit_text:
                raise ValueError()
            scope = canonical(["local-submissions", task_id, limit])
            cursor = query.get("cursor")
            before = _decode_cursor(cursor, scope, self.cursor_key) if cursor is not None else 2**63 - 1
        except ValueError:
            raise Fault(422, "invalid_input") from None
        rows = db.execute("""SELECT s.rowid,s.id FROM submissions s
            JOIN approved_snapshots a ON a.id=s.snapshot_id
            WHERE s.rowid<? AND (? IS NULL OR a.task_id=?) ORDER BY s.rowid DESC LIMIT ?""",
            (before, task_id, task_id, limit + 1)).fetchall()
        items, used, last = [], 128, None
        for row in rows:
            item = self.show(db, store, row["id"], include_source_edits=False)["submission"]
            size = len(canonical(item)) + 2
            if len(items) >= limit or used + size > 1_000_000:
                if last is None:
                    raise Fault(422, "result_too_large")
                return {"schema_version": 3, "items": items,
                        "next_cursor": _encode_cursor(last, scope, self.cursor_key)}
            items.append(item)
            used += size
            last = row["rowid"]
        return {"schema_version": 3, "items": items, "next_cursor": None}

    def reconcile(self, db, store, submission_id, body):
        return self.show(db, store, submission_id)

    def markdown_status(self, db, store, submission_id, body):
        if (body.get("action") != "confirm_updated" or
                any(not isinstance(body.get(k), str) or not body[k].strip() or len(body[k]) > 4096
                    for k in ("source_ref", "reason"))):
            raise Fault(422, "invalid_input")
        row = db.execute("""SELECT s.*, a.data FROM submissions s
                            JOIN approved_snapshots a ON a.id=s.snapshot_id WHERE s.id=?""",
                         (submission_id,)).fetchone()
        if row is None:
            raise Fault(404, "not_found")
        if db.execute("SELECT 1 FROM metadata WHERE key='restore_barrier'").fetchone():
            raise Fault(409, "snapshot_changed")
        snapshot = json.loads(row["data"])["snapshot"]
        items = json.loads(row["result"])
        if (row["state"] != "completed" or not items or
                len(items) != len(snapshot["positions"]) or
                {item["position_id"] for item in items} != {item["position_id"] for item in snapshot["positions"]} or
                snapshot_hash(snapshot) != snapshot["hash"] or
                snapshot["target"]["instance_ref"] != self.target.instance_ref):
            raise Fault(409, "snapshot_changed")
        for item in items:
            reconciliation = item.get("reconciliation") or {}
            comparison = reconciliation.get("comparison") or {}
            if (item.get("state") != "saved" or item.get("markdown_state") not in ("not_updated", "updated")
                    or comparison.get("status") != "match" or reconciliation.get("snapshot_id") != snapshot["id"]
                    or reconciliation.get("snapshot_hash") != snapshot["hash"]
                    or reconciliation.get("target_instance_ref") != self.target.instance_ref
                    or not validate_v3("server", "PositionSnapshotV3", item.get("readback"))
                    or item["readback"]["summary"]["position_id"] != item["position_id"]):
                raise Fault(409, "snapshot_changed")
        prior = db.execute("SELECT source_ref,reason FROM markdown_confirmations WHERE submission_id=?",
                           (submission_id,)).fetchone()
        if prior and (prior["source_ref"] != body["source_ref"] or prior["reason"] != body["reason"]):
            raise Fault(409, "idempotency_conflict")
        if not prior:
            db.execute("INSERT INTO markdown_confirmations VALUES (?,?,?,?,?)",
                       (submission_id, body["source_ref"], body["reason"], now(), "local-operator"))
        for item in items:
            item["markdown_state"] = "updated"
        db.execute("UPDATE submissions SET result=? WHERE id=?", (store.encode(items), submission_id))
        return {"schema_version": 3}

    def after_commit(self, action, response):
        identifier = response.get("submission_id") if action == "queue" else response["submission"]["id"]
        Thread(target=self.work, args=(identifier,), kwargs={"reconcile": action == "reconcile",
                                                            "explicit_resume": action == "queue"},
               daemon=True).start()

    def work(self, identifier, *, reconcile=False, explicit_resume=False):
        with self.store.transaction() as db:
            if not reconcile and db.execute("SELECT 1 FROM metadata WHERE key='restore_barrier'").fetchone():
                return
            eligible = ("unknown", "partial", "failed") if reconcile else ("queued", "unknown", "partial") if explicit_resume else ("queued",)
            row = db.execute("""SELECT s.*, a.task_id,a.data FROM submissions s
                                JOIN approved_snapshots a ON a.id=s.snapshot_id WHERE s.id=?""", (identifier,)).fetchone()
            if row is None or row["state"] not in eligible:
                return
            results = json.loads(row["result"])
            plan = json.loads(row["plan"])
            snapshot = json.loads(row["data"]).get("snapshot")
            if not isinstance(snapshot, dict) or not results or len(results) != len(plan):
                db.execute("UPDATE submissions SET state='unknown' WHERE id=?", (identifier,))
                return
            # A failed submission is eligible solely for read-only conflict observation.
            if reconcile and row["state"] == "failed" and not any(
                    item.get("state") == "position_conflict" and
                    item.get("position_conflict", {}).get("state") in ("pending", "unavailable")
                    for item in results):
                return
            pending = db.execute("SELECT 1 FROM restored_unstarted WHERE submission_id=?", (identifier,)).fetchone()
            resumable = db.execute("SELECT 1 FROM restored_resumable WHERE submission_id=?", (identifier,)).fetchone()
            if pending and (not explicit_resume or reconcile):
                return
            if (pending or resumable) and explicit_resume and not reconcile:
                db.execute("DELETE FROM restored_unstarted WHERE submission_id=?", (identifier,))
                db.execute("DELETE FROM restored_resumable WHERE submission_id=?", (identifier,))
            if reconcile:
                db.execute("DELETE FROM restored_resumable WHERE submission_id=?", (identifier,))
            db.execute("UPDATE submissions SET state='running' WHERE id=?", (identifier,))
        retry_unknown = explicit_resume and row["state"] in ("unknown", "partial")
        has_reconciliation_work = any(item["state"] in (
            "unknown", "partial", "readback_unavailable", "readback_mismatch", "readback_stale")
            for item in results)
        if reconcile and has_reconciliation_work and self.ledger_path is not None:
            from .claims import ClaimCoordinator
            try:
                ClaimCoordinator(self.store, self.ledger_path).recheck(row["task_id"])
            except Exception:
                with self.store.transaction() as db:
                    db.execute("UPDATE submissions SET state='unknown' WHERE id=?", (identifier,))
                return
        for result, item in zip(results, plan, strict=True):
            if reconcile and result["state"] == "position_conflict":
                if result.get("position_conflict", {}).get("state") in ("pending", "unavailable"):
                    # Only position-show is allowed here; do not re-enter the writer.
                    try:
                        observation = self.writer._observe_conflict(item["template"], None)["position_conflict"]
                    except Exception:
                        observation = {"state": "unavailable", "current": None, "reason": "unavailable"}
                    result["position_conflict"] = observation
                    with self.store.transaction() as db:
                        db.execute("UPDATE submissions SET result=? WHERE id=?",
                                   (self.store.encode(results), identifier))
                continue
            if result["state"] in ("saved", "rejected", "position_conflict") or reconcile and result["state"] not in ("unknown", "partial", "readback_unavailable", "readback_mismatch", "readback_stale"):
                continue
            try:
                pid = result["position_id"]
                def compare(mapped, show, created, source_map, file_map):
                    assessment = self._compare(row["task_id"], snapshot, item, pid, show, created, source_map, file_map)
                    result["reconciliation"] = {"snapshot_id": snapshot["id"], "snapshot_hash": snapshot["hash"],
                        "target_instance_ref": self.target.instance_ref, "checked_at": now(), "issues": [],
                        "comparison": assessment}
                    return assessment["status"]

                if not reconcile:
                    self._fresh(row["task_id"], snapshot, item, pid)
                    # A send that was already started keeps its bytes; a new one first checks the decision about the company.
                    if not retry_unknown and self._company_taken(item):
                        self._forget_company_decision(row["task_id"], pid)
                        raise Fault(409, "company_exists")
                outcome = self.writer.write(identifier, item["template"], item["sources"], item["files"],
                                            compare=compare, reconcile=reconcile, retry_unknown=retry_unknown,
                                            before_write=lambda: self._fresh(row["task_id"], snapshot, item, pid),
                                            **({"source_orders": item["source_orders"]} if item.get("source_orders") else {}))

            except (UnknownReply, OSError):
                result["state"] = "unknown"
            except (DefiniteRejection, Fault):
                result["state"] = "unknown" if reconcile or retry_unknown else "rejected"
            except Exception:
                # A result may have committed remotely. Do not leak protected
                # records or convert an unexpected failure to a safe retry.
                result["state"] = "unknown"
            else:
                result["state"] = outcome["state"]
                if reconcile and outcome["state"] in ("unknown", "readback_unavailable"):
                    step = self.journal.load(outcome["step"])
                    code = step.error or ("readback_unavailable" if outcome["state"] == "readback_unavailable" else "operation_unresolved")
                    result["reconciliation"] = {
                        "snapshot_id": snapshot["id"], "snapshot_hash": snapshot["hash"],
                        "target_instance_ref": self.target.instance_ref, "checked_at": now(),
                        "comparison": None,
                        "issues": [{"step_id": step.id, "category": "other", "code": code, "retryable": None}],
                    }
                if outcome.get("position_conflict"):
                    result["position_conflict"] = outcome["position_conflict"]
                if outcome.get("readback") and result["reconciliation"] is not None:
                    assessment = result["reconciliation"]["comparison"]
                    if assessment["status"] in ("match", "mismatch"):
                        result["readback"] = outcome["readback"]["position"]
                created = outcome.get("creation")
                if created:
                    if created.get("outcome") == "existing":
                        created = created["creation_result"]
                    result["server_ids"] = {key: created[key] for key in result["server_ids"]}
            if result["state"] in ("prepared", "rejected"):
                with self.store.connect() as db:
                    progress = db.execute("""SELECT 1 FROM submission_steps
                        WHERE submission_id=? AND position_id=? AND state='confirmed' LIMIT 1""",
                        (identifier, result["position_id"])).fetchone()
                if progress:
                    result["state"] = "partial"
            self._save(identifier, row["task_id"], result, results)
        states = {record["state"] for record in results}
        final = ("completed" if states == {"saved"} else "partial" if states & {"saved", "partial"}
                 else "unknown" if any(state == "unknown" or state.startswith("readback_") for state in states)
                 else "failed")
        with self.store.transaction() as db:
            if reconcile and states <= {"saved", "partial"} and "partial" in states:
                steps = [dict(step) for step in db.execute(
                    "SELECT id,state,body_sha256 FROM submission_steps WHERE submission_id=? ORDER BY id", (identifier,))]
                if (any(step["state"] == "confirmed" for step in steps)
                        and any(step["state"] == "prepared" for step in steps)
                        and all(step["state"] in ("confirmed", "prepared") for step in steps)):
                    db.execute("INSERT OR REPLACE INTO restored_resumable VALUES (?,?)",
                               (identifier, self.store.encode(steps)))
            db.execute("UPDATE submissions SET state=?,result=? WHERE id=?", (final, self.store.encode(results), identifier))

    def _company_taken(self, item):
        """True when the decision is «create the company» but a company with this INN is already on the server.

        The operator decided when the company was not there yet (for example another request of the same company
        was sent in between). Creating it again would duplicate the company: the server refuses it only for a
        verified INN, and the analysis app sends unverified ones. An unanswered search is not a reason to refuse:
        the server stays the final guard."""
        template = item["template"]
        action = ((template.get("enrichment") or {}).get("company_resolution") or {}).get("action")
        inn = ((template.get("card") or {}).get("company") or {}).get("inn")
        if action != "create" or not isinstance(inn, str) or not re.fullmatch(r"(?:[0-9]{10}|[0-9]{12})", inn):
            return False
        try:
            found = self.target.checked_query(self.target.instance_ref, "company-find",
                                              {"schema_version": 3, "inn": inn, "name": None, "cursor": None, "limit": 1})
        except Exception:
            return False
        if not (isinstance(found, dict) and found.get("items")):
            return False
        # The position itself may already be on the server (an earlier write, another writer): the server then answers
        # «existing» or a conflict by position id whatever the company, and that answer is the operator's to read.
        try:
            self.writer._show(template)
        except DefiniteRejection as error:
            return error.code == "not_found"
        except Exception:
            return False
        return False

    def _forget_company_decision(self, task_id, position_id):
        """Drop the stored decision: the next send resolves the company anew and finds the existing one."""
        with self.store.transaction() as db:
            db.execute("DELETE FROM company_resolutions WHERE task_id=? AND position_id=?", (task_id, position_id))

    def _fresh(self, task_id, snapshot, item, pid):
        with self.store.connect() as db:
            self.store.task(db, task_id, snapshot["task_revision"])
            sources, files = compile_sources(db, self.store, snapshot, pid)
            orders = freeze_source_orders(db, self.store, (source_id for source_id, _ in sources))
        if [[k, v] for k, v in sources] != item["sources"] or [[k, v] for k, v in files] != item["files"]:
            raise Fault(409, "snapshot_changed")
        if orders != item.get("source_orders", {}):
            raise Fault(409, "snapshot_changed")

    def _compare(self, task_id, snapshot, item, pid, show, created, source_map, file_map):
        approved = position(snapshot, pid)
        sources = dict(item["sources"])
        attachments = {stage["attachment_version_id"]: (source_id, stage) for source_id, stage in item["files"]}
        mapping = {"installation_namespace": item["template"]["installation_namespace"], "target_instance_ref": self.target.instance_ref,
                   "sources": [], "files": []}
        for source in approved["sources"]:
            local = source["local_source_version_id"]
            remote = source_map[local]
            mapping["sources"].append({"local_source_version_id": local, "source_fingerprint": source["source_fingerprint"],
                "raw_event_sha256": sources[local]["event"]["raw_sha256"], "observation_id": remote["observation_id"],
                "server_source_version_id": remote["source_version_id"], "server_revision": remote["revision"]})
        for aid, remote in file_map.items():
            source_id, stage = attachments[aid]
            mapping["files"].append({"local_source_version_id": source_id, "local_attachment_version_id": aid,
                "server_source_version_id": source_map[source_id]["source_version_id"], "server_attachment_version_id": aid,
                "sha256": stage["sha256"], "size": stage["size"], "state": remote["state"],
                "attachment_revision": remote["revision"], "blob_id": remote["blob_id"]})
        try:
            self._fresh(task_id, snapshot, item, pid)
            revision = approved["draft_revision"]
        except (Fault, OSError):
            revision = None
        valid = validate_v3("server", "response_position-show-v3", show) and validate_v3("server", "response_position-confirm-v3", created)
        result = compare_position(snapshot, pid, mapping, show, current_target_instance=self.target.instance_ref,
                                  current_position_revision=revision, readback_ref=pid, creation_result=created, schema_validated=valid)
        result.pop("readback_ref", None)
        return result

    def _save(self, submission_id, task_id, result, results):
        with self.store.transaction() as db:
            if result['state'] == 'saved':
                try:
                    from .recovery import record_l4_receipt
                    record_l4_receipt(db, task_id, submission_id, result)
                except (AttributeError, KeyError, TypeError, ValueError, Fault):
                    # Ordinary saving still works; recovery requires a receipt.
                    pass
            db.execute("UPDATE submissions SET result=? WHERE id=?", (self.store.encode(results), submission_id))
            row = db.execute("SELECT data FROM drafts WHERE task_id=? AND id=?", (task_id, result["position_id"])).fetchone()
            if row is not None:
                draft = json.loads(row["data"])
                if draft["status"] not in ("submitting", "unknown", "partial"):
                    return
                state = result["state"]
                draft["status"] = ("saved" if state == "saved" else "needs_review" if state == "rejected"
                                   else "unknown" if state == "unknown" else "partial")
                db.execute("UPDATE drafts SET data=? WHERE task_id=? AND id=?",
                           (self.store.encode(draft), task_id, result["position_id"]))
