"""A changed archive message can be removed without carrying its decisions into a new snapshot."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4

from local_analysis.app import create_app
from tests.local_analysis.test_http import call


class SourceReselectionTest(unittest.IsolatedAsyncioTestCase):
    async def test_unlink_historical_version_then_select_current_version(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            events = root / "archive" / "_события"
            events.mkdir(parents=True)
            (events / "1.json").write_text(json.dumps({
                "received_at": "2026-11-22T10:00:00Z",
                "update": {"update_id": 1, "message": {"message_id": 10, "chat": {"id": 20},
                                                        "date": 1700000000, "text": "Старый текст"}},
            }))
            app = create_app(root / "archive", root / "local.sqlite", namespace=str(uuid4()),
                             password="synthetic", origin="http://127.0.0.1:8769")
            _, headers, session = await call(app, "POST", "/local/v1/login", {"password": "synthetic"},
                                                [("origin", "http://127.0.0.1:8769")])
            auth = [("origin", "http://127.0.0.1:8769"), ("x-csrf-token", session["csrf_token"]),
                    ("cookie", headers[b"set-cookie"].decode().split(";")[0])]

            async def request(method, path, body=None, status=200):
                actual, _, result = await call(app, method, "/local/v1" + path, body,
                    auth + ([("idempotency-key", str(uuid4()))] if method != "GET" else []))
                self.assertEqual(actual, status, result)
                return result

            chat = (await request("GET", "/chats"))["items"][0]["id"]
            feed = f"/chats/{chat}/messages"
            version = (await request("GET", feed))["items"][0]["source_version_id"]
            scope = {"kind": "selected_sources", "source_version_ids": [version], "position_ids": []}
            base = {"message_versions": [version], "file_versions": [], "instruction_scope": scope,
                    "kind": None, "source_rate": None, "final_rate": None, "markup_pp": None,
                    "instruction": None, "title": None}
            task = (await request("POST", "/tasks", {"chat_id": chat, **base}))["task"]
            path = "/tasks/" + task["id"]
            draft = await request("POST", path + "/drafts", {"source_version_id": version, "reason": None,
                                                           "expected_revision": task["revision"]})
            change = {"link_id": None, "expected_link_revision": None, "position_id": draft["draft"]["position_id"],
                      "source_version_id": version, "attachment_version_id": None, "action": "confirm",
                      "basis": "user", "reason": None, "role": "primary"}

            async def apply(revision, change):
                preview = await request("POST", path + "/links/preview", {"expected_revision": revision, "changes": [change]})
                return await request("POST", path + "/links/apply",
                    {"expected_revision": revision, "preview_id": preview["preview_id"], "preview_hash": preview["preview_hash"]})

            linked = await apply(draft["task_revision"], change)
            link = (await request("GET", path))["links"][0]
            (events / "2.json").write_text(json.dumps({
                "received_at": "2026-11-22T10:01:00Z",
                "update": {"update_id": 2, "edited_message": {"message_id": 10, "chat": {"id": 20},
                    "date": 1700000000, "edit_date": 1700000060, "text": "Исправленный текст"}},
            }))
            current = next(x["source_version_id"] for x in (await request("GET", feed))["items"]
                           if x["text"] == "Исправленный текст")
            revised_base = {**base, "message_versions": [current],
                            "instruction_scope": {**scope, "source_version_ids": [current]}}
            await request("PATCH", path + "/selection", {"expected_revision": linked["task_revision"], **revised_base}, 422)
            detached = await apply(linked["task_revision"], {**change, "link_id": link["link_id"],
                "expected_link_revision": link["revision"], "action": "unlink", "reason": "Выбирается новая версия"})
            revised = await request("PATCH", path + "/selection", {"expected_revision": detached["task_revision"], **revised_base})
            await apply(revised["task"]["revision"], {**change, "source_version_id": current})
            detail = await request("GET", path)
            self.assertEqual(detail["task"]["message_versions"], [current])
            self.assertEqual([item["source_version_id"] for item in detail["links"]], [current])
            history = (await request("GET", path + "/links/history"))["items"]
            self.assertEqual([item["action"] for item in history], ["confirm", "unlink", "confirm"])
