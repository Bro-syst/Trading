"""Submission-side transport and journal for immutable agent requests."""
from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import json
import re
from urllib.error import HTTPError
from urllib.request import Request, build_opener, ProxyHandler
from urllib.parse import urlsplit
from uuid import uuid4

from agent_client import NoRedirect, endpoint


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


class UnknownReply(Exception):
    """A remote call may have executed and needs reconciliation."""


class DefiniteRejection(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


REQUIRED_POSITION_COMMANDS = (
    ("position-confirm", 3), ("position-show", 3), ("position-update", 3), ("position-links-update", 3),
    ("position-text-save", 3), ("position-enrichment-history", 3), ("company-find", 3),
    ("company-dadata-lookup", 3), ("position-decisions-list", 2), ("position-provenance-history", 2),
    ("position-confirm", 2), ("position-show", 2), ("position-update", 2),
    ("position-links-update", 2), ("position-text-save", 2),
)
REQUIRED_POSITION_FEATURES = ("operator-decisions-v2", "company-enrichment-v3")


# Only these command/version pairs use the project error envelope. Legacy
# operation-status and errors before dispatch retain their existing contract.
_PROJECT_COMMANDS = {
    "query": {1: {"source-mapping-list", "source-event-find", "source-find", "source-file-find", "source-file-read"},
              2: {"capabilities", "position-show", "position-decisions-list", "position-provenance-history"},
              3: {"capabilities", "company-find", "company-dadata-lookup", "company-dadata-suggest", "company-dadata-details", "prior-card-find", "position-show", "position-enrichment-history"}},
    "execute": {1: {"source-mapping-set", "source-event-register", "source-order-decide", "source-file-stage", "source-file-publish"},
                2: {"position-confirm", "position-text-save", "position-update", "position-links-update"},
                3: {"position-confirm", "position-text-save", "position-update", "position-links-update"}},
}
_ERROR_STATUS = {400: {"bad_request", "invalid_input"}, 401: {"authentication"},
                 403: {"forbidden"}, 404: {"not_found"},
                 409: {"stale_revision", "idempotency_conflict", "position_conflict", "source_uncertain", "unsupported_position_version"},
                 413: {"file_too_large", "result_too_large"},
                 422: {"invalid_input", "missing_bank", "ambiguous_link", "file_not_ready"}}


class AgentTarget:
    """A configured agent origin and independently confirmed server instance."""

    def __init__(self, origin, instance_ref, key, *, transport=None, local_proxy_host=None,
                 access_headers=None, enforce_position_contract=False):
        if local_proxy_host is not None:
            parsed = urlsplit(origin)
            if (parsed.scheme != "http" or parsed.hostname not in ("127.0.0.1", "::1")
                    or not parsed.port or parsed.username or parsed.password or parsed.path not in ("", "/")
                    or parsed.query or parsed.fragment
                    or not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.invalid", local_proxy_host)):
                raise ValueError("invalid local agent endpoint")
            self.origin = origin.rstrip("/")
        else:
            self.origin = endpoint(origin)
        self._local_proxy_host = local_proxy_host
        self._access_headers = dict(access_headers or {})
        self.enforce_position_contract = enforce_position_contract
        self.instance_ref = instance_ref
        if not re.fullmatch(r"[A-Za-z0-9_-]{43,128}", key):
            raise ValueError("invalid agent key")
        self._key = key
        self._default_transport = transport is None
        self._transport = transport or self._request

    def _request(self, mode, body, idempotency_key, *, max_response_bytes=1_000_000):
        headers = {"Authorization": "Bearer " + self._key, "Accept": "application/json",
                   "Content-Type": "application/json"}
        headers.update(self._access_headers)
        if self._local_proxy_host is not None:
            headers["Host"] = self._local_proxy_host
        if idempotency_key is not None:
            headers["Idempotency-Key"] = idempotency_key
        request = Request(self.origin + "/agent/v1/" + mode, data=body, headers=headers, method="POST")
        try:
            with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=30) as response:
                return response.status, response.read(max_response_bytes + 1)
        except HTTPError as response:
            with response:
                return response.code, response.read(max_response_bytes + 1)

    def _call(self, mode, body, key=None):
        try:
            status, raw = self._transport(mode, body, key)
            if not raw or len(raw) > 1_000_000:
                raise UnknownReply()
            def unique_pairs(pairs):
                result = {}
                for name, item in pairs:
                    if name in result:
                        raise ValueError("duplicate JSON key")
                    result[name] = item
                return result

            def invalid_constant(_):
                raise ValueError("invalid JSON constant")

            value = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_pairs,
                               parse_constant=invalid_constant)
            if not isinstance(value, dict):
                raise UnknownReply()
        except (OSError, ValueError, RecursionError) as error:
            raise UnknownReply() from error
        if 200 <= status < 300:
            return value
        if mode == "query" and status == 401 and value == {"error": "Доступ к API агента не разрешён"}:
            # Authorization precedes dispatch. Preserve the existing read-only
            # status without using a legacy error to classify a write outcome.
            raise DefiniteRejection("authentication")
        envelope = json.loads(body)
        version = envelope.get("payload", {}).get("schema_version")
        command = envelope.get("command")
        project = type(version) is int and command in _PROJECT_COMMANDS.get(mode, {}).get(version, ())
        if project:
            from .readback import validate_v3
            definition = {1: "Error", 2: "ErrorV2", 3: "ErrorV3"}[version]
            if (status not in _ERROR_STATUS or not validate_v3("server", definition, value)
                    or value["error"]["code"] not in _ERROR_STATUS[status]):
                raise UnknownReply()
            raise DefiniteRejection(value["error"]["code"])
        if status in (400, 401, 403, 404, 409, 413, 422):
            error = value.get("error")
            code = error.get("code") if isinstance(error, dict) else None
            if not isinstance(code, str) or not re.fullmatch(r"[a-z_]{1,80}", code):
                code = {401: "authentication", 403: "forbidden", 404: "not_found"}.get(status, "invalid_input")
            raise DefiniteRejection(code)
        raise UnknownReply()

    def query(self, command, payload):
        return self._call("query", canonical({"command": command, "payload": payload}))

    def verify(self, commands=(), *, features=()):
        capabilities = self.query("capabilities", {"schema_version": 3})
        if capabilities.get("schema_version") != 3 or capabilities.get("instance_ref") != self.instance_ref:
            raise DefiniteRejection("target_changed")
        supported = capabilities.get("commands")
        if not isinstance(supported, list):
            raise UnknownReply()
        versions = {}
        for record in supported:
            if (not isinstance(record, dict) or not isinstance(record.get("command"), str)
                    or not isinstance(record.get("versions"), list) or record["command"] in versions):
                raise UnknownReply()
            versions[record["command"]] = record["versions"]
        if any(version not in versions.get(command, ()) for command, version in commands):
            raise DefiniteRejection("unsupported_capability")
        if features:
            from .readback import validate_v3
            if (not validate_v3("server", "response_capabilities-v3", capabilities)
                    or not set(features).issubset(capabilities["features"])):
                raise DefiniteRejection("unsupported_capability")

    def verify_publication(self, commands=()):
        if self.enforce_position_contract:
            self.verify((*commands, *REQUIRED_POSITION_COMMANDS), features=REQUIRED_POSITION_FEATURES)
        else:
            self.verify(commands)

    def checked_query(self, instance_ref, command, payload):
        if instance_ref != self.instance_ref:
            raise DefiniteRejection("target_changed")
        self.verify(((command, payload["schema_version"]),))
        return self.query(command, payload)

    def execute(self, body, key):
        return self._call("execute", body, key)


@dataclass(frozen=True)
class Step:
    id: str
    submission_id: str
    position_id: str
    name: str
    key: str
    target_origin: str
    target_instance: str
    body: bytes
    body_sha256: str
    state: str
    response: dict | None
    error: str | None
    protocol: str = 'legacy'


class StepJournal:
    """Persist outgoing bytes and transitions in the same private SQLite store."""

    def __init__(self, store):
        self.store = store
        with store.transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS submission_steps (
                id TEXT PRIMARY KEY, submission_id TEXT NOT NULL, position_id TEXT NOT NULL,
                name TEXT NOT NULL, key TEXT NOT NULL UNIQUE, target_origin TEXT NOT NULL,
                target_instance TEXT NOT NULL, body BLOB NOT NULL, body_sha256 TEXT NOT NULL,
                state TEXT NOT NULL, response TEXT, error TEXT,
                UNIQUE(submission_id, position_id, name)
            )""")
            if 'protocol' not in {r['name'] for r in db.execute('PRAGMA table_info(submission_steps)')}:
                db.execute("ALTER TABLE submission_steps ADD COLUMN protocol TEXT NOT NULL DEFAULT 'legacy'")
            db.execute('''CREATE TABLE IF NOT EXISTS position_v4_evidence(
                id INTEGER PRIMARY KEY AUTOINCREMENT, step_id TEXT NOT NULL, stage TEXT NOT NULL, data TEXT NOT NULL)''')

    @staticmethod
    def _row(row):
        if row is None:
            raise LookupError("unknown step")
        values = dict(row)
        if values["response"] is not None:
            values["response"] = json.loads(values["response"])
        return Step(**values)

    def load(self, step_id):
        with self.store.connect() as db:
            return self._row(db.execute("SELECT * FROM submission_steps WHERE id=?", (step_id,)).fetchone())

    def find(self, submission_id, position_id, name):
        with self.store.connect() as db:
            row = db.execute("SELECT * FROM submission_steps WHERE submission_id=? AND position_id=? AND name=?",
                             (submission_id, position_id, name)).fetchone()
        return self._row(row) if row else None

    def prepare(self, submission_id, position_id, name, target, command, payload):
        body = canonical({"command": command, "payload": payload})
        digest = sha256(body).hexdigest()
        with self.store.transaction() as db:
            db.execute("""INSERT INTO submission_steps
                (id,submission_id,position_id,name,key,target_origin,target_instance,body,body_sha256,state,response,error)
                VALUES (?,?,?,?,?,?,?,?,?,'prepared',NULL,NULL)
                ON CONFLICT(submission_id,position_id,name) DO NOTHING""",
                (str(uuid4()), submission_id, position_id, name, uuid4().hex,
                 target.origin, target.instance_ref, body, digest))
            step = self._row(db.execute("""SELECT * FROM submission_steps
                WHERE submission_id=? AND position_id=? AND name=?""",
                (submission_id, position_id, name)).fetchone())
            if (step.body != body or step.body_sha256 != digest or
                    (step.target_origin, step.target_instance) != (target.origin, target.instance_ref)):
                raise DefiniteRejection("idempotency_conflict")
            return step

    def record_v4_evidence(self, step_id, stage, value):
        if stage not in ('execute','lookup','show'): raise ValueError('invalid evidence stage')
        with self.store.transaction() as db:
            step=db.execute('SELECT protocol FROM submission_steps WHERE id=?',(step_id,)).fetchone()
            if not step or step['protocol'] != 'position-v4': raise DefiniteRejection('snapshot_changed')
            db.execute('INSERT INTO position_v4_evidence(step_id,stage,data) VALUES (?,?,?)',(step_id,stage,canonical(value).decode()))

    def prepare_position_v4(self, submission_id, position_id, name, target, command, payload):
        """Persist header-only UUID and exact v4 bytes without altering v1–v3 steps."""
        from .whatsapp_position import validate_position_schema
        if command not in ('position-confirm','position-update','position-links-update','position-text-save'):
            raise DefiniteRejection('invalid_input')
        body = canonical({'command':command,'payload':payload})
        if payload.get('schema_version') != 4 or payload.get('position_id') != position_id or payload.get('instance_ref') != target.instance_ref or not validate_position_schema('request_'+command+'-v3',json.loads(body)):
            raise DefiniteRejection('invalid_input')
        digest = sha256(body).hexdigest()
        with self.store.transaction() as db:
            db.execute("""INSERT INTO submission_steps
                (id,submission_id,position_id,name,key,target_origin,target_instance,body,body_sha256,state,response,error,protocol)
                VALUES (?,?,?,?,?,?,?,?,?,'prepared',NULL,NULL,'position-v4')
                ON CONFLICT(submission_id,position_id,name) DO NOTHING""",
                (str(uuid4()),submission_id,position_id,name,str(uuid4()),target.origin,target.instance_ref,body,digest))
            step=self._row(db.execute('SELECT * FROM submission_steps WHERE submission_id=? AND position_id=? AND name=?',(submission_id,position_id,name)).fetchone())
            if step.protocol != 'position-v4' or step.body != body or step.body_sha256 != digest or (step.target_origin,step.target_instance) != (target.origin,target.instance_ref):
                raise DefiniteRejection('idempotency_conflict')
            return step

    def interrupted(self):
        # Invoke once on startup while there is no active sender in the local process.
        with self.store.transaction() as db:
            db.execute("UPDATE submission_steps SET state='unknown' WHERE state='sending'")

    def _transition(self, step, state, *, response=None, error=None):
        with self.store.transaction() as db:
            result = db.execute("""UPDATE submission_steps SET state=?,response=?,error=?
                WHERE id=? AND state=?""",
                (state, canonical(response).decode() if response is not None else None, error, step.id, step.state))
            if result.rowcount != 1:
                raise DefiniteRejection("step_changed")
        return self.load(step.id)

    @staticmethod
    def _verified(step, target):
        if step.protocol != 'legacy':
            raise DefiniteRejection('unsupported_capability')
        if (step.target_origin, step.target_instance) != (target.origin, target.instance_ref):
            raise DefiniteRejection("target_changed")
        if sha256(step.body).hexdigest() != step.body_sha256:
            raise DefiniteRejection("hash_mismatch")
        envelope = json.loads(step.body)
        version = envelope["payload"].get("schema_version", 1)
        target.verify(((envelope["command"], version),))

    def send(self, step_id, target, validate_response, *, retry_unknown=False):
        step = self.load(step_id)
        if step.state in ("confirmed", "rejected"):
            return step
        if step.state != "prepared" and not (step.state == "unknown" and retry_unknown):
            return step
        self._verified(step, target)
        step = self._transition(step, "sending")
        try:
            response = target.execute(step.body, step.key)
            if not validate_response(response):
                raise UnknownReply()
        except UnknownReply:
            return self._transition(step, "unknown", error="transport")
        except DefiniteRejection as rejection:
            if retry_unknown:
                return self._transition(step, "unknown", error=rejection.code)
            return self._transition(step, "rejected", error=rejection.code)
        return self._transition(step, "confirmed", response=response)

    def verify_confirmed(self, step_id, target, validate_response):
        step = self.load(step_id)
        if step.state != "confirmed":
            return step
        self._verified(step, target)
        try:
            status = target.query("operation-status", {"idempotency_key": step.key})
        except (DefiniteRejection, UnknownReply):
            status = None
        if (status is None or status.get("found") is not True or status.get("payload_hash") != step.body_sha256
                or not validate_response(status.get("result")) or status["result"] != step.response):
            # Preserve the historical response as evidence while marking it unverified.
            with self.store.transaction() as db:
                changed = db.execute("UPDATE submission_steps SET state='unknown',error='restore_unverified' "
                                     "WHERE id=? AND state='confirmed'", (step.id,))
                if changed.rowcount != 1:
                    raise DefiniteRejection("step_changed")
            return self.load(step.id)
        return step

    def reconcile(self, step_id, target, validate_response):
        step = self.load(step_id)
        if step.state != "unknown":
            return step
        self._verified(step, target)
        try:
            status = target.query("operation-status", {"idempotency_key": step.key})
        except (DefiniteRejection, UnknownReply):
            return step
        if (status.get("found") is not True or status.get("payload_hash") != step.body_sha256
                or not validate_response(status.get("result"))
                or step.response is not None and status.get("result") != step.response):
            return step
        return self._transition(step, "confirmed", response=status["result"])


class PositionWriter:
    """Replay an approved position's server steps in order, then read it back."""

    def __init__(self, journal, target):
        self.journal = journal
        self.target = target

    def _step(self, submission_id, position_id, name, command, payload, accept, reconcile, before_write, retry_unknown):
        step = self.journal.prepare(submission_id, position_id, name, self.target, command, payload)
        if reconcile:
            if step.state == "confirmed":
                return self.journal.verify_confirmed(step.id, self.target, accept)
            if step.state == "unknown":
                return self.journal.reconcile(step.id, self.target, accept)
            return step
        if step.state == "confirmed" and retry_unknown:
            step = self.journal.verify_confirmed(step.id, self.target, accept)
            if step.state != "confirmed":
                return step
        if step.state == "unknown" and retry_unknown:
            step = self.journal.reconcile(step.id, self.target, accept)
        if (step.state == "prepared" or step.state == "unknown" and retry_unknown) and before_write is not None:
            before_write()
        return self.journal.send(step.id, self.target, accept, retry_unknown=retry_unknown)

    def _source_order_status(self, observation, registered, order):
        from .readback import validate_v3

        cursor, previous_revision, chosen, current_count = None, 0, None, 0
        seen_updates = set()
        while True:
            response = self.target.query("source-find", {
                "schema_version": 1, **observation, "cursor": cursor, "limit": 50,
            })
            if (not validate_v3("server", "response_source-find", response)
                    or not response["found"] or response["observation"] != observation
                    or response["observation_id"] != registered["observation_id"] or not response["versions"]):
                raise UnknownReply()
            for version in response["versions"]:
                revision = version["revision"]
                update = version.get("update_id")
                digest = version.get("raw_sha256")
                if (not revision.isascii() or not revision.isdecimal() or len(revision) > 20
                        or int(revision) != previous_revision + 1 or update in seen_updates):
                    raise UnknownReply()
                if update not in order["events"] or digest != order["events"][update]:
                    raise DefiniteRejection("position_conflict")
                seen_updates.add(update)
                previous_revision = int(revision)
                current_count += version["current"] == "yes"
                if version["source_version_id"] == registered["source_version_id"]:
                    if revision != registered["revision"] or update != order["chosen_update_id"]:
                        raise UnknownReply()
                    chosen = version["current"]
            cursor = response["next_cursor"]
            if not cursor:
                break
            if len(seen_updates) >= len(order["events"]):
                raise DefiniteRejection("position_conflict")
        if chosen is None:
            raise UnknownReply()
        if current_count != (1 if chosen == "yes" else 0):
            raise DefiniteRejection("position_conflict")
        return chosen, str(previous_revision)

    def _apply_source_order(self, submission_id, position_id, local_id, observation, registered,
                            order, reconcile, before_write, retry_unknown):
        from .readback import validate_v3

        name = "order:" + local_id
        previous = self.journal.find(submission_id, position_id, name)
        if previous:
            payload = json.loads(previous.body)["payload"]
        else:
            current, revision = self._source_order_status(observation, registered, order)
            if current == "yes":
                return None
            if current != "uncertain":
                raise DefiniteRejection("position_conflict")
            payload = {"schema_version": 1, "observation_id": registered["observation_id"],
                       "expected_revision": revision, "chosen_version_id": registered["source_version_id"],
                       "reason": order["reason"]}
        if not validate_v3("server", "request_source-order-decide", {"command": "source-order-decide", "payload": payload}):
            raise UnknownReply()
        if (payload["observation_id"] != registered["observation_id"]
                or payload["chosen_version_id"] != registered["source_version_id"] or payload["reason"] != order["reason"]):
            raise DefiniteRejection("idempotency_conflict")

        def accepts(value):
            return validate_v3("server", "response_source-order-decide", value) and value["revision"] == payload["expected_revision"] and all(
                value[key] == payload[key] for key in ("observation_id", "chosen_version_id")
            )

        step = self._step(submission_id, position_id, name, "source-order-decide", payload,
                          accepts, reconcile, before_write, retry_unknown)
        if step.state != "confirmed":
            return {"state": step.state, "step": step.id}
        current, revision = self._source_order_status(observation, registered, order)
        if current != "yes" or revision != payload["expected_revision"]:
            raise DefiniteRejection("position_conflict")
        return None

    def write(self, submission_id, confirmation, sources, files, *, compare, reconcile=False,
              before_write=None, retry_unknown=False, source_orders=None):
        """Use fresh checks from the caller before entering the write boundary.

        `sources` pairs each local version ID with an immutable registration payload.
        `files` pairs each local source ID with a stage payload including verified bytes.
        `confirmation` contains the frozen server-shaped position with local source IDs.
        The sole substitution is the mapping established by confirmed earlier steps.
        """
        position_id = confirmation["position_id"]
        source_orders = source_orders or {}
        required = [("position-confirm", 3), ("position-show", 3)]
        if sources:
            required.append(("source-event-register", 1))
        if files:
            required.extend((("source-file-stage", 1), ("source-file-publish", 1)))
        if source_orders:
            required.extend((("source-find", 1), ("source-order-decide", 1)))
        if reconcile:
            self.target.verify(required)
        else:
            self.target.verify_publication(required)
        self._validate_inputs(confirmation, sources, files)
        from .readback import validate_v3
        source_map = {}
        file_map = {}
        for local_id, payload in sources:
            order = source_orders.get(local_id)
            step = self._step(
                submission_id, position_id, "source:" + local_id, "source-event-register", payload,
                lambda value: validate_v3("server", "response_source-event-register", value)
                and value.get("current") in (("yes", "no", "uncertain") if order else ("yes",))
                and (not order or isinstance(value.get("observation_id"), str))
                and isinstance(value.get("source_version_id"), str)
                and isinstance(value.get("revision"), str),
                reconcile, before_write, retry_unknown,
            )
            if step.state != "confirmed":
                return {"state": step.state, "step": step.id}
            if order:
                waiting = self._apply_source_order(submission_id, position_id, local_id, payload["observation"],
                                                   step.response, order, reconcile, before_write, retry_unknown)
                if waiting:
                    return waiting
            source_map[local_id] = step.response
        for local_source_id, staged in files:
            attachment = staged["attachment_version_id"]
            stage = {**staged, "source_version_id": source_map[local_source_id]["source_version_id"]}
            step = self._step(
                submission_id, position_id, "stage:" + attachment, "source-file-stage", stage,
                lambda value: validate_v3("server", "response_source-file-stage", value)
                and value.get("state") == "verified" and value.get("sha256") == stage["sha256"]
                and value.get("size") == stage["size"] and isinstance(value.get("blob_id"), str),
                reconcile, before_write, retry_unknown,
            )
            if step.state != "confirmed":
                return {"state": step.state, "step": step.id}
            publish = {"schema_version": 1, "blob_id": step.response["blob_id"],
                       "attachment_version_id": attachment, "source_version_id": stage["source_version_id"],
                       "expected_sha256": stage["sha256"]}
            step = self._step(
                submission_id, position_id, "publish:" + attachment, "source-file-publish", publish,
                lambda value: validate_v3("server", "response_source-file-publish", value)
                and value.get("state") == "published" and value.get("attachment_version_id") == attachment
                and value.get("blob_id") == publish["blob_id"] and isinstance(value.get("revision"), str),
                reconcile, before_write, retry_unknown,
            )
            if step.state != "confirmed":
                return {"state": step.state, "step": step.id}
            file_map[attachment] = step.response
        mapped = self._apply_mapping(confirmation, source_map, file_map)
        from .readback import validate_v3
        if not validate_v3("server", "request_position-confirm-v3", {"command": "position-confirm", "payload": mapped}):
            raise DefiniteRejection("invalid_input")

        def accepts_position(value):
            if not validate_v3("server", "response_position-confirm-v3", value):
                return False
            if value.get("outcome") == "existing":
                value = value.get("creation_result")
            return (isinstance(value, dict) and value.get("outcome") == "created"
                    and value.get("position_id") == position_id
                    and isinstance(value.get("creation_fingerprint"), str))

        step = self._step(submission_id, position_id, "position", "position-confirm", mapped,
                          accepts_position, reconcile, before_write, retry_unknown)
        if step.state == "rejected" and step.error == "position_conflict":
            return self._observe_conflict(mapped, step.id)
        if step.state != "confirmed":
            return {"state": step.state, "step": step.id}
        try:
            result = self._show(mapped)
        except (DefiniteRejection, UnknownReply):
            return {"state": "readback_unavailable", "step": step.id}
        if not validate_v3("server", "response_position-show-v3", result):
            return {"state": "readback_unavailable", "step": step.id}
        diff = compare(mapped, result, step.response, source_map, file_map)
        return {"state": "saved" if diff == "match" else "readback_" + diff, "step": step.id,
                "readback": result, "creation": step.response}

    def _show(self, confirmation):
        self.target.verify((("position-show", 3),))
        return self.target.query("position-show", {
            "schema_version": 3, "installation_namespace": confirmation["installation_namespace"],
            "position_id": confirmation["position_id"],
        })

    def _observe_conflict(self, confirmation, step_id):
        from datetime import datetime, timezone
        from .readback import validate_v3

        try:
            current = self._show(confirmation)
        except UnknownReply:
            observation = {"state": "unavailable", "current": None, "reason": "unavailable"}
        except DefiniteRejection as error:
            reason = {"not_found": "not_found", "forbidden": "forbidden",
                      "target_changed": "target_unverified"}.get(error.code, "unavailable")
            observation = {"state": "unavailable", "current": None, "reason": reason}
        else:
            if (validate_v3("server", "response_position-show-v3", current)
                    and current["position"]["summary"]["position_id"] == confirmation["position_id"]
                    and current["position"]["summary"]["revision"] == current["revision"]):
                observation = {"state": "observed", "current": current["position"], "revision": current["revision"],
                               "observed_at": datetime.now(timezone.utc).isoformat()}
            else:
                observation = {"state": "unavailable", "current": None, "reason": "invalid_response"}
        return {"state": "position_conflict", "step": step_id, "position_conflict": observation}

    @staticmethod
    def _validate_inputs(confirmation, sources, files):
        expected_sources = {link["source_version_id"] for link in confirmation["source_links"]}
        source_ids = {key for key, _ in sources}
        if len(sources) != len(source_ids) or expected_sources != source_ids:
            raise DefiniteRejection("mapping_incomplete")
        declarations = {item["attachment_version_id"]: (key, item)
                        for key, reg in sources for item in reg["event"]["attachments"]}
        expected_files = {item["attachment_version_id"]: item for item in confirmation["documents"]}
        if len(expected_files) != len(files) or {file["attachment_version_id"] for _, file in files} != set(expected_files):
            raise DefiniteRejection("mapping_incomplete")
        for source_id, file in files:
            identifier = file["attachment_version_id"]
            doc = expected_files[identifier]
            declared = declarations.get(identifier)
            if declared is None or source_id != declared[0] or source_id != doc["source_version_id"]:
                raise DefiniteRejection("mapping_incomplete")
            if file["sha256"] != doc["sha256"] or any(file[key] != declared[1][key] for key in ("sha256", "name", "size")):
                raise DefiniteRejection("hash_mismatch")

    @staticmethod
    def _apply_mapping(confirmation, source_map, file_map):
        # Copy the approved payload. Never persist a translated version over the local source IDs.
        mapped = json.loads(canonical(confirmation))

        def translate(value):
            if isinstance(value, list):
                for member in value:
                    translate(member)
            elif isinstance(value, dict):
                if "source_version_id" in value and value["source_version_id"] is not None:
                    source = source_map[value["source_version_id"]]
                    value["source_version_id"] = source["source_version_id"]
                    if "expected_revision" in value:
                        value["expected_revision"] = source["revision"]
                if value.get("type") in ("message", "file") and "reference_id" in value:
                    old = value["reference_id"]
                    if value["type"] == "message":
                        value["reference_id"] = source_map[old]["source_version_id"]
                    elif old not in file_map:
                        raise DefiniteRejection("mapping_incomplete")
                for member in value.values():
                    translate(member)

        translate(mapped)
        for doc in mapped["documents"]:
            attachment = file_map[doc["attachment_version_id"]]
            doc["attachment_revision"] = attachment["revision"]
            doc["blob_id"] = attachment["blob_id"]
        return mapped


def confirm_template(snapshot, position_id, namespace, confirmed_at):
    """Turn the approved local position into its wire form before ID translation."""
    position = next(item for item in snapshot["positions"] if item["position_id"] == position_id)
    card = deepcopy(position["card"])
    identity = position["enrichment"]["company"]
    if any(card["company"][key] != identity[key] for key in ("name", "inn", "kpp", "ogrn")):
        raise DefiniteRejection("company_mismatch")
    for key in ("kpp", "ogrn"):
        del card["company"][key]
    for assertion in card["provenance"]:
        source = assertion["source"]
        source_id = source.pop("local_source_version_id")
        file_id = source.pop("local_attachment_version_id")
        source["reference_id"] = {"message": source_id, "file": file_id, "user": source["decision_id"]}[source["type"]]
        if source["reference_id"] is None:
            raise DefiniteRejection("mapping_incomplete")
    sources = [{
        "source_version_id": item["local_source_version_id"], "role": item["role"], "basis": item["basis"],
        "decision_id": item["decision_id"], "expected_revision": None,
    } for item in position["sources"]]
    documents = [{
        "attachment_version_id": item["local_attachment_version_id"], "source_version_id": item["source_version_id"],
        "attachment_revision": None, "blob_id": None, "sha256": item["sha256"], "role": item["role"],
        "basis": item["basis"], "decision_id": item["decision_id"],
    } for item in position["files"] if item["attach"]]
    client = position["client_text"]
    return {
        "schema_version": 3, "installation_namespace": str(namespace), "position_id": position_id,
        "target": {"chat_id": snapshot["target"]["target_chat_id"], "mapping_revision": snapshot["target"]["mapping_revision"]},
        "confirmation": {"snapshot_id": snapshot["id"], "snapshot_hash": snapshot["hash"],
                         "confirmed_at": confirmed_at, "actor_ref": "local-operator"},
        "source_links": sources, "card": card, "documents": documents,
        "client_text": None if client is None else {"text": client, "expected_revision": None},
        "decisions": deepcopy(position["decisions"]), "enrichment": deepcopy(position["enrichment"]),
    }
