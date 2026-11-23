"""Synthetic transport and durable state checks for local publication."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from hashlib import sha256
from uuid import uuid4

from local_analysis.store import LocalStore
from local_analysis.submission import AgentTarget, DefiniteRejection, PositionWriter, StepJournal, canonical


class JournalTest(TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.store = LocalStore(root / "private/state.sqlite3", SimpleNamespace(root=root / "archive", namespace="test"))
        self.instance = "test-target"
        self.journal = StepJournal(self.store)

    def target(self, transport):
        return AgentTarget("https://server.invalid", self.instance, "x" * 48, transport=transport)

    def test_lost_response_recovers_prior_commit_without_a_second_write(self):
        writes = []

        def transport(mode, raw, key):
            body = json.loads(raw)
            if mode == "execute":
                writes.append((key, raw))
                raise TimeoutError()
            if body["command"] == "capabilities":
                result = {"schema_version": 3, "instance_ref": self.instance,
                          "commands": [{"command": "position-confirm", "versions": [3]}]}
            else:
                self.assertEqual(body, {"command": "operation-status", "payload": {"idempotency_key": writes[0][0]}})
                result = {"found": True, "payload_hash": sha256(writes[0][1]).hexdigest(), "result": {"saved": True}}
            return 200, canonical(result)

        target = self.target(transport)
        step = self.journal.prepare("submit-A", "position-A", "position", target, "position-confirm", {"schema_version": 3})
        validate = lambda result: result == {"saved": True}
        self.assertEqual(self.journal.send(step.id, target, validate).state, "unknown")
        restored = StepJournal(self.store)
        restored.interrupted()
        result = restored.reconcile(step.id, target, validate)
        self.assertEqual((result.state, result.response), ("confirmed", {"saved": True}))
        self.assertEqual(len(writes), 1)
        with self.assertRaisesRegex(DefiniteRejection, "idempotency_conflict"):
            restored.prepare("submit-A", "position-A", "position", target, "position-confirm", {"schema_version": 3, "other": True})

    def test_restart_keeps_prepared_and_unknown_separate(self):
        target = self.target(self.fail)
        prepared = self.journal.prepare("sub", "A", "position", target, "position-confirm", {})
        sending = self.journal.prepare("sub", "B", "position", target, "position-confirm", {})
        self.journal._transition(sending, "sending")
        self.journal.interrupted()
        self.assertEqual(self.journal.load(prepared.id).state, "prepared")
        self.assertEqual(self.journal.load(sending.id).state, "unknown")

    def test_source_order_reconciles_a_lost_receipt_and_rejects_an_unseen_edit(self):
        observation = {"archive_namespace": str(uuid4()), "telegram_chat_id": "-1", "message_id": "4"}
        registered = {"observation_id": str(uuid4()), "source_version_id": str(uuid4()), "revision": "2"}
        order = {"reason": "Synthetic choice", "chosen_update_id": "6", "events": {"5": "a"*64, "6": "b"*64}}
        other_id = str(uuid4())
        writes = []
        unexpected = False

        def transport(mode, raw, key):
            body = json.loads(raw)
            if mode == "execute":
                self.assertEqual(body["command"], "source-order-decide")
                self.assertEqual(body["payload"]["expected_revision"], "2")
                writes.append((raw, key))
                raise TimeoutError()
            if body["command"] == "capabilities":
                return 200, canonical({"schema_version": 3, "instance_ref": self.instance,
                                       "commands": [{"command": "source-order-decide", "versions": [1]}]})
            if body["command"] == "operation-status":
                self.assertEqual(body["payload"]["idempotency_key"], writes[0][1])
                return 200, canonical({"found": True, "payload_hash": sha256(writes[0][0]).hexdigest(),
                    "result": {"schema_version": 1, "observation_id": registered["observation_id"],
                               "chosen_version_id": registered["source_version_id"], "revision": "2"}})
            self.assertEqual(body["command"], "source-find")
            entries = [
                {"source_version_id": other_id, "revision": "1", "current": "no" if writes else "uncertain",
                 "text": "synthetic", "attachments": [], "update_id": "5", "raw_sha256": "a"*64},
                {"source_version_id": registered["source_version_id"], "revision": "2",
                 "current": "yes" if writes else "uncertain", "text": "synthetic", "attachments": [],
                 "update_id": "6", "raw_sha256": "c"*64 if unexpected else "b"*64},
            ]
            return 200, canonical({"schema_version": 1, "found": True, "observation_id": registered["observation_id"],
                                   "observation": observation, "versions": entries, "next_cursor": None})

        args = ("submission", "position", "source", observation, registered, order)
        target = self.target(transport)
        writer = PositionWriter(self.journal, target)
        first = writer._apply_source_order(*args, False, None, False)
        self.assertEqual(first["state"], "unknown")
        restored = PositionWriter(StepJournal(self.store), target)
        self.assertIsNone(restored._apply_source_order(*args, True, None, False))
        self.assertEqual(len(writes), 1)
        unexpected = True
        with self.assertRaisesRegex(DefiniteRejection, "position_conflict"):
            restored._apply_source_order(*args, True, None, False)
        self.assertEqual(len(writes), 1)

    def test_missing_status_does_not_retry_until_exact_action_is_repeated(self):
        writes = []

        def transport(mode, raw, key):
            if mode == "execute":
                writes.append((raw, key))
                if len(writes) == 1:
                    raise TimeoutError()
                return 200, canonical({"saved": True})
            command = json.loads(raw)["command"]
            if command == "operation-status":
                return 200, canonical({"found": False})
            return 200, canonical({"schema_version": 3, "instance_ref": self.instance,
                                   "commands": [{"command": "position-confirm", "versions": [3]}]})

        target = self.target(transport)
        step = self.journal.prepare("sub", "A", "position", target, "position-confirm", {"schema_version": 3})
        valid = lambda result: result == {"saved": True}
        self.assertEqual(self.journal.send(step.id, target, valid).state, "unknown")
        self.assertEqual(self.journal.reconcile(step.id, target, valid).state, "unknown")
        self.assertEqual(len(writes), 1)
        self.assertEqual(self.journal.send(step.id, target, valid, retry_unknown=True).state, "confirmed")
        self.assertEqual(writes[0], writes[1])

    def test_project_error_envelope_requires_matching_version_status_and_shape(self):
        good = {"schema_version": 3, "error": {"code": "position_conflict", "message": "conflict", "fields": None, "request_id": "request"}}
        cases = [(409, {**good, "schema_version": 99}), (422, good),
                 (409, {"schema_version": 3, "error": {"code": "position_conflict"}}),
                 (409, {**good, "extra": True}), (401, {"error": "denied"})]
        for i, (status, reply) in enumerate(cases):
            with self.subTest(reply=reply, status=status):
                writes = []
                def transport(mode, raw, key):
                    if mode == "execute":
                        writes.append((raw, key))
                        return status, canonical(reply)
                    if json.loads(raw)["command"] == "operation-status":
                        return 200, canonical({"found": False})
                    return 200, canonical({"schema_version": 3, "instance_ref": self.instance,
                                           "commands": [{"command": "position-confirm", "versions": [3]}]})
                target = self.target(transport)
                step = self.journal.prepare("error-" + str(i), "p", "position", target, "position-confirm", {"schema_version": 3})
                self.assertEqual(self.journal.send(step.id, target, lambda _: True).state, "unknown")
                restored = StepJournal(self.store)
                restored.interrupted()
                self.assertEqual(restored.reconcile(step.id, target, lambda _: True).state, "unknown")
                self.assertEqual((restored.load(step.id).body, restored.load(step.id).key), writes[0])
                self.assertEqual(len(writes), 1)
        target = self.target(lambda mode, raw, key: (409, canonical(good)))
        with self.assertRaisesRegex(DefiniteRejection, "position_conflict"):
            target.execute(canonical({"command": "position-confirm", "payload": {"schema_version": 3}}), "key")
        legacy = self.target(lambda mode, raw, key: (404, canonical({"error": "legacy"})))
        with self.assertRaisesRegex(DefiniteRejection, "not_found"):
            legacy.query("operation-status", {"idempotency_key": "key"})

    def test_incomplete_success_dtos_leave_step_unknown_after_restart(self):
        from unittest.mock import patch
        source_id, attachment, blob = (str(uuid4()) for _ in range(3))
        good = {
            "source-event-register": {"schema_version": 1, "observation_id": str(uuid4()), "event_id": str(uuid4()), "source_version_id": source_id, "revision": "1", "current": "yes"},
            "source-file-stage": {"schema_version": 1, "blob_id": blob, "state": "verified", "sha256": "a" * 64, "size": 1},
            "source-file-publish": {"schema_version": 1, "blob_id": blob, "attachment_version_id": attachment, "state": "published", "revision": "1"},
        }
        for boundary, missing in (("source-event-register", "event_id"), ("source-file-stage", "blob_id"), ("source-file-publish", "revision")):
            with self.subTest(boundary=boundary):
                writes = []
                def transport(mode, raw, key):
                    command = json.loads(raw)["command"]
                    if mode == "execute":
                        writes.append((command, raw, key))
                        result = dict(good[command])
                        if command == boundary:
                            # Missing source event ID was previously accepted; other
                            # boundaries exercise strict rejection of unknown fields.
                            if boundary == "source-event-register":
                                del result[missing]
                            else:
                                result["unexpected"] = True
                        return 200, canonical(result)
                    if command == "operation-status":
                        return 200, canonical({"found": False})
                    return 200, canonical({"schema_version": 3, "instance_ref": self.instance,
                        "commands": [{"command": name, "versions": [version]} for name, version in
                            (("position-confirm", 3), ("position-show", 3), ("source-event-register", 1),
                             ("source-file-stage", 1), ("source-file-publish", 1))]})
                target = self.target(transport)
                confirmation = {"position_id": "p"}
                sources = [("local", {"schema_version": 1})]
                files = [("local", {"schema_version": 1, "attachment_version_id": attachment, "sha256": "a" * 64, "size": 1})]
                with patch.object(PositionWriter, "_validate_inputs"):
                    result = PositionWriter(self.journal, target).write(boundary, confirmation, sources, files, compare=None)
                    self.assertEqual(result["state"], "unknown")
                    step = self.journal.load(result["step"])
                    self.assertEqual((step.body, step.key), writes[-1][1:])
                    restored = StepJournal(self.store)
                    restored.interrupted()
                    self.assertEqual(restored.reconcile(step.id, target, lambda _: False).state, "unknown")
                    self.assertEqual(len(writes), list(good).index(boundary) + 1)
