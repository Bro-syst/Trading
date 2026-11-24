"""Run the local writer against the actual agent routes and disposable PostgreSQL."""
import asyncio
from contextlib import asynccontextmanager, nullcontext
import base64
from copy import deepcopy
from hashlib import sha256
import json
import os
import socket
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import text

from local_analysis.readback import compare_position, validate_v3
from local_analysis.store import LocalStore
from local_analysis.submission import AgentTarget, DefiniteRejection, PositionWriter, StepJournal, canonical
from tests import test_pg_sources_v1
import platform_pg_agent_operations as operations
import platform_pg_api as api
import platform_pg_positions as positions


async def call(app, mode, raw, key):
    path = "/agent/v1/" + mode
    headers = [(b"host", b"agent-test.invalid"), (b"authorization", b"Bearer " + b"x" * 48),
               (b"content-length", str(len(raw)).encode()), (b"content-type", b"application/json")]
    if key:
        headers.append((b"idempotency-key", key.encode()))
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST",
             "scheme": "https", "path": path, "raw_path": path.encode(), "query_string": b"",
             "headers": headers, "client": ("127.0.0.1", 1234), "server": ("agent-test.invalid", 443)}
    sent = []

    async def receive():
        return {"type": "http.request", "body": raw, "more_body": False}

    async def send(message):
        sent.append(message)

    await app(scope, receive, send)
    return sent[0]["status"], b"".join(msg.get("body", b"") for msg in sent)


@asynccontextmanager
async def loopback_server(app, *, factory=False):
    from uvicorn import Config, Server

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        if factory:
            app = app(f"http://127.0.0.1:{port}")
        server = Server(Config(app, access_log=False, log_level="error", ws="none"))
        serving = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            async with asyncio.timeout(10):
                while not server.started:
                    if serving.done():
                        await serving
                        raise RuntimeError("loopback server stopped during startup")
                    await asyncio.sleep(.01)
            yield f"http://127.0.0.1:{port}"
        finally:
            server.should_exit = True
            await asyncio.wait_for(serving, timeout=10)


class PublicationTest(test_pg_sources_v1.SourcePostgresTests):
    async def test_two_positions_from_one_source_with_one_document_and_lost_reply(self):
        chat = await operations.execute(self.sessions, "chat", {"name": "Synthetic A/B", "platform": "telegram"},
                                        "syntheticChat00001", source_root=self.root)
        event = test_pg_sources_v1.sample()
        obs = event["observation"]
        event["mapping"]["chat_id"] = chat["chat_id"]
        event_body = event["event"]
        local_source = str(uuid4())
        company, bik, account = "Пример", "123456789", "40700000000000000007"
        original = f"{company} {bik} {account}"
        event_body["text"] = original
        raw_event = event_body["raw_event"]
        raw_event["message"]["caption"] = original
        event_body["raw_sha256"] = sha256(canonical(raw_event)).hexdigest()
        file_bytes = b"%PDF-1.4\nsynthetic publication payload\n"
        attachment = event_body["attachments"][0]
        attachment.update(size=len(file_bytes), sha256=sha256(file_bytes).hexdigest())
        aid = attachment["attachment_version_id"]
        await operations.execute(self.sessions, "source-mapping-set", {
            "schema_version": 1, "archive_namespace": obs["archive_namespace"],
            "telegram_chat_id": obs["telegram_chat_id"], "chat_id": chat["chat_id"],
            "expected_revision": None, "reason": "synthetic",
        }, "syntheticMapping01", source_root=self.root)
        async with self.sessions() as session:
            instance = str(await session.scalar(text("SELECT instance_ref FROM platform_instance")))

        cases = json.loads((positions._SCHEMA_ROOT / "серверный-api-v3.примеры.json").read_text())
        confirmed = deepcopy(cases[0]["value"]["payload"])
        confirmed.update(installation_namespace=obs["archive_namespace"], position_id=str(uuid4()),
                         source_links=[{"source_version_id": local_source, "role": "primary",
                                        "basis": "telegram", "decision_id": None, "expected_revision": None}])
        confirmed["target"] = {"chat_id": chat["chat_id"], "mapping_revision": "1"}
        confirmed["card"]["bank"] = {"bik": bik, "account": account, "check": "valid", "decision": None}
        confirmed["card"]["company"]["name"] = company
        confirmed["enrichment"]["company"]["name"] = company
        confirmed["enrichment"]["position_id"] = confirmed["position_id"]
        assertions = []
        for field, value in (("company.name", company), ("bank.bik", bik), ("bank.account", account)):
            start = original.index(value)
            assertions.append({"assertion_id": str(uuid4()), "field": field, "value": value, "item_id": None,
                               "source": {"type": "message", "reference_id": local_source, "quote": value,
                                          "start": start, "end": start + len(value), "page": None, "region": None,
                                          "scope": [], "decision_id": None, "decided_at": None}})
        confirmed["card"]["provenance"] = assertions
        confirmed["decisions"] = []
        confirmed["documents"] = []
        second = deepcopy(confirmed)
        second["position_id"] = str(uuid4())
        second["enrichment"]["position_id"] = second["position_id"]
        decision = str(uuid4())
        confirmed["documents"] = [{"attachment_version_id": aid, "source_version_id": local_source,
                                   "attachment_revision": None, "blob_id": None, "sha256": attachment["sha256"],
                                   "role": "company", "basis": "user", "decision_id": decision}]
        confirmed["decisions"].append({
            "decision_id": decision, "position_id": confirmed["position_id"], "draft_revision": "r1",
            "actor_ref": "operator", "decided_at": "2026-11-22T10:00:00Z", "supersedes": None, "reason": "synthetic review",
            "subject": {"type": "document_link", "source_version_id": local_source, "attachment_version_id": aid,
                        "sha256": attachment["sha256"], "role": "company", "outcome": "confirm"},
        })
        stage = {"schema_version": 1, "name": attachment["name"], "attachment_version_id": aid,
                 "size": len(file_bytes), "sha256": attachment["sha256"], "data": base64.b64encode(file_bytes).decode()}

        def compare(mapped, result, created, source_map, file_map):
            self.assertTrue(validate_v3("server", "response_position-confirm-v3", created))
            self.assertTrue(validate_v3("server", "response_position-show-v3", result))
            local = deepcopy(confirmed if confirmed["position_id"] == mapped["position_id"] else second)
            card = local["card"]
            card["company"].update(kpp=None, ogrn=None)
            for claim in card["provenance"]:
                origin = claim["source"]
                origin.pop("reference_id")
                origin.update(local_source_version_id=local_source, local_attachment_version_id=None)
            position_id = mapped["position_id"]
            revision = local["enrichment"]["position_revision"]
            primary = source_map[local_source]
            raw_sha = event["event"]["raw_sha256"]
            snapshot = {"target": {"instance_ref": instance, "target_chat_id": chat["chat_id"], "mapping_revision": "1"},
                        "positions": [{"position_id": position_id, "draft_revision": revision, "card": card,
                                       "enrichment": local["enrichment"], "client_text": None, "decisions": local["decisions"],
                                       "sources": [{"local_source_version_id": local_source, "source_fingerprint": raw_sha,
                                                    "role": "primary", "basis": "telegram", "decision_id": None}],
                                       "files": [{"local_attachment_version_id": aid, "source_version_id": local_source,
                                                  "sha256": attachment["sha256"], "attach": True, "role": "company",
                                                  "basis": "user", "decision_id": decision}] if file_map else []}]}
            mapping = {"target_instance_ref": instance, "installation_namespace": obs["archive_namespace"],
                       "sources": [{"local_source_version_id": local_source, "source_fingerprint": raw_sha,
                                    "raw_event_sha256": raw_sha, "observation_id": primary["observation_id"],
                                    "server_source_version_id": primary["source_version_id"], "server_revision": primary["revision"]}],
                       "files": [{"local_attachment_version_id": aid, "local_source_version_id": local_source,
                                  "server_attachment_version_id": aid, "server_source_version_id": primary["source_version_id"],
                                  "sha256": stage["sha256"], "size": stage["size"], "state": "published",
                                  "attachment_revision": file_map[aid]["revision"], "blob_id": file_map[aid]["blob_id"]}]
                                if file_map else []}
            assessment = compare_position(snapshot, position_id, mapping, result, current_target_instance=instance,
                                          current_position_revision=revision, readback_ref="synthetic",
                                          creation_result=created, schema_validated=True)
            self.assertEqual(assessment["status"], "match", assessment)
            return assessment["status"]

        env = {"TRADING_S1_EXPERIMENTAL": "1", "AGENT_API_KEY": "x" * 48, "AGENT_API_PROXY_HOST": "agent-test.invalid"}
        with patch.dict("os.environ", env):
            app = api.create_app(self.sessions, source_root=self.root)
            async with loopback_server(app) as target_origin:
                store_path = self.root / "local/state.sqlite3"
                store = LocalStore(store_path, SimpleNamespace(root=self.root / "archive", namespace="test"))
                target = AgentTarget(target_origin, instance, "x" * 48, local_proxy_host="agent-test.invalid")
                submission_id = str(uuid4())
                recipe = self.root / "crash-recipe.json"
                recipe.write_bytes(canonical({
                    "origin": target_origin, "instance": instance, "state": str(store_path),
                    "archive": str(self.root / "archive"), "submission": submission_id,
                    "confirm": confirmed, "sources": [[local_source, event]], "files": [[local_source, stage]],
                }))
                # Use a distinct process and kill it immediately after the
                # actual agent server responds to the committed confirm.
                process = await asyncio.create_subprocess_exec(sys.executable, "-c", """
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from local_analysis.store import LocalStore
from local_analysis.submission import AgentTarget, PositionWriter, StepJournal

data = json.loads(Path(sys.argv[1]).read_bytes())
target = AgentTarget(data["origin"], data["instance"], "x" * 48, local_proxy_host="agent-test.invalid")
request = target._transport

def crash_after_commit(mode, body, key):
    status, response = request(mode, body, key)
    if mode == "execute" and json.loads(body)["command"] == "position-confirm" and status == 200:
        os._exit(77)
    return status, response

target._transport = crash_after_commit
store = LocalStore(data["state"], SimpleNamespace(root=Path(data["archive"]), namespace="test"))
PositionWriter(StepJournal(store), target).write(data["submission"], data["confirm"], data["sources"], data["files"],
                                                compare=lambda *args: "match")
""", str(recipe))
                try:
                    self.assertEqual(await asyncio.wait_for(process.wait(), timeout=20), 77)
                finally:
                    if process.returncode is None:
                        process.kill()
                        await process.wait()
                with store.connect() as db:
                    state = db.execute("SELECT state FROM submission_steps WHERE name='position'").fetchone()
                    self.assertEqual(state["state"], "sending")
                journal = StepJournal(store)
                journal.interrupted()
                writer = PositionWriter(journal, target)

                async def write(card, files, **kwargs):
                    return await asyncio.to_thread(writer.write, submission_id, card, [(local_source, event)], files,
                                                   compare=compare, **kwargs)

                saved_b = await write(second, [])
                self.assertEqual(saved_b["state"], "saved")
                saved_a = await write(confirmed, [(local_source, stage)], reconcile=True)
                self.assertEqual(saved_a["state"], "saved")

        async with self.sessions() as session:
            self.assertEqual(await session.scalar(text("SELECT count(*) FROM offers")), 2)
            self.assertEqual(await session.scalar(text("SELECT count(*) FROM s1_position_document")), 1)
            self.assertEqual(await session.scalar(text("SELECT count(*) FROM s1_source_event")), 1)
            self.assertNotEqual(saved_a["creation"]["offer_id"], saved_b["creation"]["offer_id"])

    async def test_local_http_prepare_submit_and_readback(self):
        await self._local_http_scenario(conflicting=False)

    async def test_local_http_conflict_reads_saved_snapshot_after_restart(self):
        await self._local_http_scenario(conflicting=True)
        async with self.sessions() as db:
            self.assertEqual(await db.scalar(text("SELECT count(*) FROM offers")), 1)
            self.assertEqual(await db.scalar(text("SELECT count(*) FROM s1_position_document")), 1)

    async def _local_http_scenario(self, *, conflicting):
        from functools import partial
        from shutil import which
        live_model = not conflicting and os.environ.get("TRADING_OPENROUTER_SMOKE") == "1"
        live_dadata = not conflicting and os.environ.get("TRADING_DADATA_SMOKE") == "1"
        resolve_tie = not live_model and not conflicting
        api_key = os.environ.get("OPENROUTER_API_KEY") if live_model else "synthetic"
        self.assertTrue(api_key, "TRADING_OPENROUTER_SMOKE requires OPENROUTER_API_KEY")
        try:
            import pymupdf
        except ImportError:
            self.skipTest("PyMuPDF required to generate the synthetic PDF")
        if not which("tesseract"):
            self.skipTest("Tesseract required")
        import platform_pg_company_queries as company_queries
        from local_analysis.app import create_app
        from local_analysis import backup as local_backup
        from local_analysis.analysis import _transport
        from local_analysis.frozen_sources import compile_sources, telegram_relations
        from local_analysis.submission import confirm_template
        from local_analysis.run_analysis import run_analysis
        from local_analysis.target_config import from_environment
        from tests.local_analysis.test_http import call as local_call

        chat = await operations.execute(self.sessions, "chat", {"name": "Synthetic UI contract", "platform": "telegram"},
                                        "syntheticChat00002", source_root=self.root)
        namespace = str(uuid4())
        async with self.sessions() as db:
            instance = str(await db.scalar(text("SELECT instance_ref FROM platform_instance")))

        archive = self.root / "archive"
        events = archive / "_события"
        events.mkdir(parents=True)
        doc = pymupdf.open()
        doc.new_page().insert_text((42, 72), "SYNTHETIC BIK 123456789 ACCOUNT 40700000000000000007", fontsize=16)
        pdf = doc.tobytes()
        doc.close()
        (archive / "test.pdf").write_bytes(pdf)
        states = archive / "_состояние" / "файлы"
        states.mkdir(parents=True)
        (states / "1.json").write_text(json.dumps({"state": "saved", "path": "test.pdf",
            "sha256": sha256(pdf).hexdigest(), "expected_size": len(pdf), "original_name": "test.pdf"}))
        for index in range(1, 4):
            raw = {"update_id": index, "message": {"message_id": index, "date": 1700000000 + index,
                   "chat": {"id": -100001}, "text": f"Synthetic message {index}"}}
            if live_model and index == 1:
                raw["message"]["text"] = "Одна вымышленная заявка на компанию. БИК и расчётный счёт указаны в PDF."
            if index == 1:
                raw["message"]["document"] = {"file_id": "synthetic", "file_name": "test.pdf",
                                              "mime_type": "application/pdf", "file_size": len(pdf)}
            (events / f"{index}.json").write_text(json.dumps({"received_at": "2026-11-22T10:00:00Z", "update": raw}))
        edit_time = 1700000100
        if resolve_tie:
            for uid, caption in ((4, "Synthetic chosen edit"), (5, "Synthetic previously registered edit")):
                update = {"update_id": uid, "edited_message": {
                    "message_id": 2, "date": 1700000002, "edit_date": edit_time,
                    "chat": {"id": -100001}, "text": caption,
                }}
                (events / f"{uid}.json").write_text(json.dumps({
                    "received_at": "2026-11-22T10:00:01Z", "update": update,
                }))
        model_requests = []
        def model_transport(body, key, timeout):
            wire = json.loads(body)
            model_requests.append(wire)
            if live_model:
                return _transport(body, key, timeout)
            selected = json.loads(wire["messages"][1]["content"][0]["text"])["selected_context"]
            source = selected["message_versions"][0]["source_version_id"]
            file_id = selected["file_versions"][0]["file_version_id"]
            values = [("bank.bik", "123456789"), ("bank.account", "40700000000000000007")]
            claims = [{"name": name, "value": value, "source_type": "file", "reference_id": file_id,
                       "excerpt": value, "page": 1, "uncertain": False, "dialogue_ids": []} for name, value in values]
            response = {"schema_version": 3, "task_id": selected["task_id"], "task_revision": selected["task_revision"],
                        "reply": "Synthetic extraction", "questions": [],
                        "positions": [{"position_id": None, "draft_ref": "a", "kind": "company", "fields": claims,
                                       "source_ids": [source], "file_ids": [file_id]},
                                      {"position_id": None, "draft_ref": "b", "kind": "company", "fields": [],
                                       "source_ids": [source], "file_ids": []}]}
            return 200, [canonical({"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(response)}}]})]

        origin = "http://127.0.0.1:8769"
        env = {"TRADING_S1_EXPERIMENTAL": "1", "AGENT_API_KEY": "x" * 48, "AGENT_API_PROXY_HOST": "agent-test.invalid"}
        if live_dadata:
            self.assertTrue(os.environ.get("DADATA_API_KEY"), "TRADING_DADATA_SMOKE requires DADATA_API_KEY")
        else:
            env["DADATA_API_KEY"] = "synthetic"
        requests_to_dadata = []
        def provider(inn, token):
            requests_to_dadata.append((inn, token))
            return canonical({"suggestions": [{"data": {"inn": inn, "kpp": None, "ogrn": None,
                                                         "name": {"full_with_opf": "Synthetic A"}}}]})

        lookup = partial(company_queries.lookup, read_provider=provider)
        lookup_context = nullcontext() if live_dadata else patch.object(company_queries, "lookup", lookup)
        with patch.dict("os.environ", env), lookup_context:
            remote = api.create_app(self.sessions, source_root=self.root)
            async with loopback_server(remote) as target_origin:
                configured = {"AGENT_API_URL": target_origin, "AGENT_INSTANCE_REF": instance,
                              "AGENT_API_KEY": "x" * 48, "AGENT_API_LOCAL_PROXY_HOST": "agent-test.invalid"}
                target = from_environment(configured)
                capabilities = await asyncio.to_thread(target.agent.query, "capabilities", {"schema_version": 3})
                self.assertTrue(validate_v3("server", "response_capabilities-v3", capabilities))
                v2_capabilities = await asyncio.to_thread(target.agent.query, "capabilities", {"schema_version": 2})
                self.assertTrue(validate_v3("server", "response_capabilities-v2", v2_capabilities))
                self.assertEqual(v2_capabilities["features"], ["operator-decisions-v2"])
                names = [item["command"] for item in capabilities["commands"]]
                self.assertEqual(len(names), len(set(names)))
                await asyncio.to_thread(target.agent.verify_publication)
                with self.assertRaisesRegex(DefiniteRejection, "target_changed"):
                    wrong = from_environment({**configured, "AGENT_INSTANCE_REF": str(uuid4())})
                    await asyncio.to_thread(wrong.agent.verify)
                with self.assertRaisesRegex(DefiniteRejection, "authentication"):
                    wrong = from_environment({**configured, "AGENT_API_KEY": "y" * 48})
                    await asyncio.to_thread(wrong.agent.verify)
                app = create_app(archive, self.root / "local/state.sqlite3", namespace=namespace, password="synthetic",
                                 origin=origin, ledger_path=self.root / "collector-ledger.db", target_client=target,
                                 analysis_hook=partial(run_analysis, api_key=api_key, transport=model_transport))
                async def local_request(method, path, body=None, headers=()):
                    # The consumer and the server are separate services. Use a
                    # separate loop so a local synchronous transaction cannot
                    # block the target server's loop in this integration test.
                    return await asyncio.to_thread(asyncio.run, local_call(app, method, path, body, headers))

                status, headers, session = await local_request("POST", "/local/v1/login", {"password": "synthetic"}, [("origin", origin)])
                self.assertEqual(status, 200)
                auth = [("origin", origin), ("x-csrf-token", session["csrf_token"]),
                        ("cookie", headers[b"set-cookie"].decode().split(";")[0])]

                async def request(method, path, body=None, key=None):
                    status, _, result = await local_request(method, "/local/v1" + path, body,
                                                       auth + ([("idempotency-key", key)] if key else []))
                    return status, result

                status, candidates = await request("GET", "/target-chats")
                self.assertEqual(status, 200, candidates)
                self.assertEqual(candidates["items"][0]["id"], chat["chat_id"])
                _, chats = await request("GET", "/chats")
                cid = chats["items"][0]["id"]
                _, messages = await request("GET", f"/chats/{cid}/messages")
                file_message = next(m for m in messages["items"] if m["attachments"])
                file_id = file_message["attachments"][0]["version_id"]
                mapping = {"archive_chat_id": cid, "target_chat_id": chat["chat_id"],
                           "expected_revision": None, "reason": "synthetic mapping"}
                status, mapped = await request("POST", "/mappings", mapping, "map-1")
                self.assertEqual(status, 200, mapped)
                self.assertEqual(mapped["mapping"]["revision"], "1")
                self.assertEqual(await request("POST", "/mappings", mapping, "map-1"), (status, mapped))
                status, _ = await request("POST", "/mappings", {**mapping, "expected_revision": "stale"}, "map-stale")
                self.assertEqual(status, 409)
                if resolve_tie:
                    import datetime as dt
                    raw = json.loads((events / "5.json").read_text())["update"]
                    msg = raw["edited_message"]
                    at = lambda value: dt.datetime.fromtimestamp(value, dt.timezone.utc).isoformat()
                    historical = {
                        "schema_version": 1, "observation": {"archive_namespace": namespace,
                            "telegram_chat_id": "-100001", "message_id": "2"},
                        "mapping": {"chat_id": chat["chat_id"], "revision": "1"},
                        "event": {"update_id": "5", "raw_event": raw, "raw_sha256": sha256(canonical(raw)).hexdigest(),
                            "relations": telegram_relations(msg, "edited_message", -100001), "kind": "edit",
                            "sent_at": at(msg["date"]), "edited_at": at(edit_time), "received_at": "2026-11-22T10:00:01Z",
                            "author": None, "text": msg["text"], "attachments": []},
                    }
                    await operations.execute(self.sessions, "source-event-register", historical,
                                             "syntheticPreviouslyRegistered", source_root=self.root)
                    chosen = next(m for m in messages["items"] if m["text"] == "Synthetic chosen edit")
                    self.assertTrue(chosen["order_candidate"])
                    status, chosen_result = await request("POST", f"/chats/{cid}/messages/{chosen['id']}/source-order", {
                        "expected_fingerprint": chosen["order_fingerprint"], "source_version_id": chosen["source_version_id"],
                        "reason": "Synthetic operator confirmation",
                    }, "choose-order")
                    self.assertEqual(status, 200, chosen_result)
                    _, messages = await request("GET", f"/chats/{cid}/messages")
                ids = [m["source_version_id"] for m in messages["items"] if m["is_current"]]
                self.assertEqual(len(ids), 3)
                status, created = await request("POST", "/tasks", {
                    "chat_id": cid, "title": "Synthetic request", "kind": "company", "instruction": None,
                    "instruction_scope": {"kind": "selected_sources", "source_version_ids": ids, "position_ids": []},
                    "source_rate": None, "final_rate": None, "markup_pp": None, "message_versions": ids, "file_versions": [file_id],
                }, "task-1")
                self.assertEqual(status, 200, created)
                task = created["task"]
                path = "/tasks/" + task["id"]
                status, run = await request("POST", path + "/analysis", {"expected_revision": task["revision"]}, "analysis-1")
                self.assertEqual(status, 200, run)
                async with asyncio.timeout(150 if live_model else 5):
                    while True:
                        await asyncio.sleep(.25 if live_model else .05)
                        status, run_result = await request("GET", path + "/analysis/" + run["run_id"])
                        if run_result["state"] not in ("queued", "running"):
                            break
                self.assertEqual(run_result["state"], "completed", run_result)
                self.assertEqual(len(model_requests), 1)
                materials = json.loads(model_requests[0]["messages"][1]["content"][0]["text"])
                self.assertIn("123456789", str(materials["ocr_documents"]))
                _, detail = await request("GET", path)
                self.assertEqual(len(detail["positions"]), 1 if live_model else 2)
                draft = {"draft": detail["positions"][0]}
                self.assertTrue({("bank.bik", "123456789"), ("bank.account", "40700000000000000007")} <= {
                    (claim["name"], claim["value"]) for claim in draft["draft"]["raw_claims"]
                    if claim["source_type"] == "file" and claim["reference_id"] == file_id and claim["page"] == 1
                })
                pid = draft["draft"]["position_id"]
                other_id = detail["positions"][1]["position_id"] if not live_model else None
                if not live_model:
                    hints = detail["link_candidates"]
                    self.assertIn({"position_id": pid, "source_version_id": file_message["source_version_id"],
                                   "attachment_version_id": file_id, "origin": "model", "reason": None}, hints)
                    self.assertFalse(any(h["position_id"] == other_id and h["attachment_version_id"] == file_id
                                         for h in hints))
                    self.assertEqual({h["position_id"] for h in hints if h["attachment_version_id"] is None},
                                     {pid, other_id})
                    self.assertEqual(detail["links"], [])
                company_name = "Synthetic A"
                identifiers = {"inn": "0012345673"}
                if live_dadata:
                    company_path = path + "/drafts/" + pid
                    identifiers = {"inn":"7707083893", "ogrn":"1027700132195", "kpp":"773601001"}
                    suggested_status, suggested = await request("POST", company_path + "/company-suggest", {
                        "expected_revision":draft["draft"]["revision"], "query":identifiers["inn"]})
                    self.assertEqual((suggested_status, suggested.get("state"), suggested.get("error_code")), (200,"ok",None))
                    self.assertTrue(any(r["inn"] == identifiers["inn"] for r in suggested["candidates"]))
                    probe = {"expected_revision":draft["draft"]["revision"],"identifiers":identifiers}
                    details_status, details = await request("POST", company_path + "/company-details", probe)
                    self.assertEqual((details_status, details.get("state"), details.get("error_code")), (200,"ok",None))
                    self.assertTrue(details["candidates"])
                    company_name = details["candidates"][0]["name"]
                    self.assertTrue(company_name)
                    saved_status, saved_details = await request("POST", company_path + "/company-details/saved", probe)
                    self.assertEqual(saved_status,200)
                    self.assertEqual(saved_details["items"][0]["snapshot"]["candidates"], details["candidates"])
                status, edited = await request("PATCH", path + "/drafts/" + pid, {
                    "expected_revision": draft["draft"]["revision"], "reason": "Create new synthetic company",
                    "changes": {"kind": "company", "provenance": [], "company": {"name": company_name, **identifiers, "existing_id": None,
                                "expected_version": None}, "bank": {"bik": "123456789", "account": "40700000000000000007"},
                                # The incoming rate is required before a position can be prepared (missing_source_rate).
                                "terms": {"source_rate": "7.5"}},
                }, "draft-2")
                self.assertEqual(status, 200, edited)
                _, detail = await request("GET", path)
                revision = detail["task"]["revision"]
                links = [{"link_id": None, "expected_link_revision": None, "position_id": pid, "source_version_id": source,
                          "attachment_version_id": None, "action": "confirm", "basis": "user", "reason": "synthetic relation",
                          "role": "primary" if index == 0 else "supporting"} for index, source in enumerate(ids)]
                links.append({"link_id": None, "expected_link_revision": None, "position_id": pid,
                              "source_version_id": file_message["source_version_id"], "attachment_version_id": file_id,
                              "action": "confirm", "basis": "user", "reason": "synthetic document", "role": "company"})
                status, preview = await request("POST", path + "/links/preview", {"expected_revision": revision, "changes": links}, "links-1")
                self.assertEqual(status, 200, preview)
                status, applied = await request("POST", path + "/links/apply", {"expected_revision": revision,
                                                "preview_id": preview["preview_id"], "preview_hash": preview["preview_hash"]}, "links-2")
                self.assertEqual(status, 200, applied)
                status, reviewed = await request("POST", path + "/files/" + file_id + "/review",
                    {"expected_revision": applied["task_revision"], "position_id": pid, "action": "reviewed"}, "file-1")
                self.assertEqual(status, 200, reviewed)
                _, detail = await request("GET", path)
                status, selected = await request("POST", path + "/files/" + file_id + "/attachment",
                    {"expected_revision": detail["task"]["revision"], "position_id": pid, "action": "select"}, "file-2")
                self.assertEqual(status, 200, selected)
                _, detail = await request("GET", path)
                dadata_revision = detail["positions"][0]["revision"]
                status, checked = await request("POST", path + "/drafts/" + pid + "/company-check",
                                                {"expected_revision": dadata_revision}, "company-check-1")
                self.assertEqual(status, 200, checked)
                self.assertEqual(checked["assessment"]["status"], "match")
                if live_dadata:
                    self.assertFalse(requests_to_dadata)
                else:
                    self.assertEqual(requests_to_dadata, [("0012345673", "synthetic")])
                _, detail = await request("GET", path)
                if other_id:
                    question = next(q for q in detail["questions"] if q["position_ids"] == [other_id])
                    self.assertEqual(question["blocking_issue"]["code"], "missing_bank")
                    self.assertTrue(question["blocking"])
                    self.assertFalse(any(q["blocking"] for q in detail["questions"] if q["position_ids"] == [pid]))
                    status, answered = await request("POST", path + "/questions/" + question["id"] + "/transition",
                        {"expected_revision": detail["task"]["revision"], "position_ids": [other_id],
                         "action": "answer", "reason": "Synthetic operator response"}, "answer-b")
                    self.assertEqual(status, 200, answered)
                    self.assertFalse(answered["question"]["blocking"])
                    _, detail = await request("GET", path)
                status, prepared = await request("POST", path + "/prepare", {"expected_revision": detail["task"]["revision"],
                                                 "position_ids": [pid]}, "prepare-1")
                self.assertEqual(status, 200, prepared)
                self.assertEqual(prepared["blocking"], [])
                snap = prepared["snapshot"]
                async with self.sessions() as db:
                    self.assertEqual(await db.scalar(text("SELECT count(*) FROM offers")), 0)
                    self.assertEqual(await db.scalar(text("SELECT count(*) FROM s1_source_event")), int(resolve_tie))
                if conflicting:
                    with app.state.store.connect() as db:
                        sources, files = compile_sources(db, app.state.store, snap, pid)
                    alternative = confirm_template(snap, pid, namespace, "2026-11-22T10:01:00Z")
                    alternative["client_text"] = {"text": "Synthetic server text", "expected_revision": None}
                    other_store = LocalStore(self.root / "local/another-writer.sqlite", app.state.archive)
                    writer = PositionWriter(StepJournal(other_store), target.agent)
                    written = await asyncio.to_thread(writer.write, str(uuid4()), alternative, sources, files,
                                                      compare=lambda *_: "match")
                    self.assertEqual(written["state"], "saved", written)
                sid = str(uuid4())
                body = {"submission_id": sid, "snapshot_id": snap["id"], "snapshot_hash": snap["hash"], "position_ids": [pid]}
                status, submission = await request("POST", "/submissions", {**body, "snapshot_hash": "0" * 64}, "submit-bad")
                self.assertEqual(status, 409, submission)
                status, submission = await request("POST", "/submissions", body, "submit-1")
                self.assertEqual(status, 200, submission)
                status, repeat = await request("POST", "/submissions", body, "submit-different-key")
                self.assertEqual(status, 409, repeat)
                for _ in range(120):
                    await asyncio.sleep(.05)
                    status, result = await request("GET", "/submissions/" + sid)
                    if result["submission"]["state"] not in ("queued", "running"):
                        break
                if conflicting:
                    self.assertEqual(result["submission"]["state"], "failed", result)
                    app = create_app(archive, self.root / "local/state.sqlite3", namespace=namespace,
                                     password="synthetic", origin=origin, ledger_path=self.root / "collector-ledger.db",
                                     target_client=target)
                    status, headers, session = await local_request("POST", "/local/v1/login",
                                                                 {"password": "synthetic"}, [("origin", origin)])
                    self.assertEqual(status, 200)
                    auth = [("origin", origin), ("x-csrf-token", session["csrf_token"]),
                            ("cookie", headers[b"set-cookie"].decode().split(";")[0])]
                    status, reloaded = await request("GET", "/submissions/" + sid)
                    self.assertEqual(status, 200)
                    self.assertTrue(validate_v3("local", "SubmissionResponse", reloaded))
                    position = reloaded["submission"]["positions"][0]
                    self.assertEqual(position["state"], "position_conflict")
                    self.assertIsNone(position["readback"])
                    conflict = position["position_conflict"]
                    self.assertEqual(conflict["state"], "observed")
                    self.assertEqual(conflict["confirmed"]["card"], snap["positions"][0]["card"])
                    self.assertIsNone(conflict["confirmed"]["client_text"])
                    self.assertEqual(conflict["current"]["client_text"]["text"], "Synthetic server text")
                    return
                self.assertEqual(result["submission"]["state"], "completed", result)
                self.assertTrue(validate_v3("local", "SubmissionResponse", result))
                self.assertEqual(result["submission"]["positions"][0]["reconciliation"]["comparison"]["status"], "match")
                self.assertEqual(result["submission"]["positions"][0]["markdown_state"], "not_updated")
                readback = result["submission"]["positions"][0]["readback"]
                self.assertEqual(readback["card"]["company"]["inn"], identifiers["inn"])
                self.assertTrue(readback["documents"])
                _, feed = await request("GET", f"/chats/{cid}/messages")
                for item in feed["items"]:
                    if not item["is_current"]:
                        continue
                    state = item["version_state"]
                    if other_id and item["source_version_id"] == ids[0]:
                        self.assertEqual(state["work_state"], "in_progress")
                        self.assertIsNone(state["disposition_basis"])
                        status, refused = await request("POST", f"/chats/{cid}/messages/disposition", {
                            "action": "mark_processed", "messages": [{"message_id": item["id"],
                            "expected_source_version_id": item["source_version_id"]}], "reason": None,
                        }, "mark-common")
                        self.assertEqual((status, refused["code"]), (422, "blocked"))
                    else:
                        self.assertEqual(state["disposition_basis"], "resolved_positions")

                copy_dir = self.root / "analysis-backup"
                restored = self.root / "analysis-restored"
                await asyncio.to_thread(local_backup.backup, archive, self.root / "local/state.sqlite3",
                                        self.root / "collector-ledger.db", copy_dir)
                await asyncio.to_thread(local_backup.restore, copy_dir, restored)
                app = create_app(restored / "archive", restored / "state.sqlite", namespace=namespace,
                                 password="synthetic", origin=origin, ledger_path=restored / "ledger.sqlite",
                                 target_client=target)
                status, headers, session = await local_request(
                    "POST", "/local/v1/login", {"password": "synthetic"}, [("origin", origin)])
                self.assertEqual(status, 200)
                auth = [("origin", origin), ("x-csrf-token", session["csrf_token"]),
                        ("cookie", headers[b"set-cookie"].decode().split(";")[0])]
                _, restored_submission = await request("GET", "/submissions/" + sid)
                self.assertEqual(restored_submission["submission"]["state"], "unknown")
                with self.assertRaisesRegex(ValueError, "incomplete"):
                    await asyncio.to_thread(local_backup.acknowledge, restored / "state.sqlite")
                status, restored_submission = await request("POST", "/submissions/" + sid + "/reconcile", {}, "restore-check")
                self.assertEqual(status, 200, restored_submission)
                for _ in range(100):
                    await asyncio.sleep(.05)
                    _, restored_submission = await request("GET", "/submissions/" + sid)
                    if restored_submission["submission"]["state"] == "completed":
                        break
                self.assertEqual(restored_submission["submission"]["state"], "completed", restored_submission)
                checked = restored_submission["submission"]["positions"][0]
                self.assertEqual(checked["reconciliation"]["comparison"]["status"], "match")
                self.assertEqual(checked["server_ids"], result["submission"]["positions"][0]["server_ids"])
                if other_id:
                    from local_analysis.recovery import identity_digest

                    # Simulate selective loss only in the detached, synthetic copy.
                    with app.state.store.transaction() as db:
                        evidence_id = db.execute("""SELECT id FROM events WHERE task_id=?
                            AND kind='position_origin' AND json_extract(data,'$.identity_digest')=?""",
                            (task["id"], identity_digest(other_id))).fetchone()[0]
                        for table in ("drafts", "position_candidates", "question_checks", "questions",
                                      "events", "operations", "runs", "dialogue", "links", "link_events",
                                      "previews", "decisions", "file_uses", "company_resolutions"):
                            for row in db.execute(f"SELECT rowid,* FROM {table}").fetchall():
                                if any(other_id in str(value) for value in tuple(row)[1:]):
                                    db.execute(f"DELETE FROM {table} WHERE rowid=?", (row[0],))
                    reconstructed = await asyncio.to_thread(local_backup.recover_position,
                        restored / "state.sqlite", task["id"], evidence_id)
                    _, recovered_detail = await request("GET", path)
                    recovered = next(item for item in recovered_detail["positions"]
                                     if item["position_id"] == reconstructed["position_id"])
                    self.assertEqual(recovered["prior_card_review_reason"], "lost_position_id")
                    self.assertTrue(recovered["prior_card_review_required"])
                await asyncio.to_thread(local_backup.acknowledge, restored / "state.sqlite")

        async with self.sessions() as db:
            self.assertEqual(await db.scalar(text("SELECT count(*) FROM offers")), 1)
            self.assertEqual(await db.scalar(text("SELECT count(*) FROM s1_source_event")), 3 + int(resolve_tie))
            self.assertEqual(await db.scalar(text("SELECT count(*) FROM s1_position_document")), 1)
            if resolve_tie:
                self.assertEqual(await db.scalar(text("SELECT count(*) FROM s1_source_order_history")), 1)
