"""Chromium acceptance against the local app and the real Agent API."""
import asyncio
from hashlib import sha256
import json
import os
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import text

from local_analysis.app import create_app
from local_analysis.target_config import from_environment
import platform_pg_agent_operations
import platform_pg_api
from tests import test_pg_sources_v1
from tests.test_local_publication_postgres import loopback_server


class FrontendBrowserTest(test_pg_sources_v1.SourcePostgresTests):
    async def test_browser_writes_card_and_file_without_model(self):
        if not os.environ.get("LOCAL_BROWSER_NODE_PATH"):
            self.skipTest("set LOCAL_BROWSER_NODE_PATH to installed Playwright node_modules")
        import pymupdf

        archive = self.root / "synthetic-archive"
        events = archive / "_события"
        files = archive / "_состояние" / "файлы"
        events.mkdir(parents=True)
        files.mkdir(parents=True)
        with pymupdf.open() as pdf:
            pdf.new_page().insert_text((42, 72), "SYNTHETIC BIK 123456789 ACCOUNT 40700000000000000007")
            content = pdf.tobytes()
        digest = sha256(content).hexdigest()
        (archive / "bank.pdf").write_bytes(content)
        (files / "4.json").write_text(json.dumps({"state": "saved", "path": "bank.pdf", "sha256": digest,
                                                "expected_size": len(content), "original_name": "реквизиты.pdf"}))
        messages = (
            'Условия источника <img src=x onerror="window.fixtureXss = true">',
            "Срок выдачи",
            "Назначение платежа",
            None,
        )
        for index, value in enumerate(messages, 1):
            message = {"message_id": index, "date": 1700000000 + index,
                       "chat": {"id": -100001, "title": "Вымышленный чат"},
                       "from": {"first_name": "Тестовый источник"}}
            if value is None:
                message["document"] = {"file_id": "synthetic", "file_name": "реквизиты.pdf",
                                       "mime_type": "application/pdf", "file_size": len(content)}
            else:
                message["text"] = value
            update = {"update_id": index, "message": message}
            (events / f"{index}.json").write_text(json.dumps({"received_at": "2026-11-22T10:00:00Z", "update": update}))
        (events / "5.json").write_text(json.dumps({"received_at": "2026-11-22T10:01:00Z", "update": {
            "update_id": 5, "message": {"message_id": 5, "date": 1700000005,
                "chat": {"id": -100002, "title": "Другой вымышленный чат"}, "text": "Чужой исходник"}}}))

        namespace = str(uuid4())
        source_root = self.root / "synthetic-server-files"
        source_root.mkdir()
        await platform_pg_agent_operations.execute(
            self.sessions, "chat", {"name": "Вымышленный серверный чат", "platform": "telegram"},
            "synthetic-browser-chat", source_root=source_root,
        )
        async with self.sessions() as db:
            instance = str(await db.scalar(text("SELECT instance_ref FROM platform_instance")))
        settings = {"TRADING_S1_EXPERIMENTAL": "1", "AGENT_API_KEY": "x" * 48,
                    "AGENT_API_PROXY_HOST": "agent-test.invalid"}
        with patch.dict(os.environ, settings):
            remote = platform_pg_api.create_app(self.sessions, source_root=source_root)
            async with loopback_server(remote) as agent_url:
                client = from_environment({**settings, "AGENT_API_URL": agent_url,
                                           "AGENT_INSTANCE_REF": instance,
                                           "AGENT_API_LOCAL_PROXY_HOST": "agent-test.invalid"})

                def build(origin):
                    return create_app(
                        archive, self.root / "local/state.sqlite", namespace=namespace,
                        password="synthetic", origin=origin, ledger_path=self.root / "local/ledger.sqlite",
                        target_client=client,
                    )

                async with loopback_server(build, factory=True) as origin:
                    cli = Path(__file__).with_name("local_frontend_browser.cjs")
                    env = {**os.environ, "LOCAL_BROWSER_ORIGIN": origin,
                           "NODE_PATH": os.environ["LOCAL_BROWSER_NODE_PATH"]}
                    env.pop("OPENROUTER_API_KEY", None)
                    env.pop("DADATA_API_KEY", None)
                    child = await asyncio.create_subprocess_exec(
                        "node", str(cli), env=env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                    )
                    try:
                        output, errors = await asyncio.wait_for(child.communicate(), timeout=80)
                    finally:
                        if child.returncode is None:
                            child.kill()
                            await child.wait()
                    self.assertEqual(child.returncode, 0, (output + errors).decode(errors="replace"))

        async with self.sessions() as db:
            self.assertEqual(await db.scalar(text("SELECT count(*) FROM offers")), 1)
            self.assertEqual(await db.scalar(text("SELECT count(*) FROM s1_source_event")), 4)
            self.assertEqual(await db.scalar(text("SELECT count(*) FROM s1_position_document")), 1)
            row = (await db.execute(text("SELECT snapshot FROM s1_position"))).one()
            position = json.loads(row.snapshot)
            self.assertEqual(position["card"]["bank"]["bik"], "123456789")
            self.assertEqual(position["card"]["bank"]["account"], "40700000000000000007")
            self.assertEqual(position["documents"][0]["link"]["sha256"], digest)
            self.assertEqual(position["card"]["terms"]["source_rate"], "3.5")
            self.assertEqual(position["card"]["terms"]["final_rate"], "4.5")
            self.assertEqual(position["enrichment"]["company"]["kpp"], "001234567")
            self.assertEqual(position["enrichment"]["company"]["ogrn"], "0012345678906")
