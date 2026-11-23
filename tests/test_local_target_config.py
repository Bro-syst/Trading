"""Target and server mapping tests use synthetic Agent responses only."""
import json
import unittest
from uuid import uuid4

from local_analysis.submission import AgentTarget, DefiniteRejection, canonical
from local_analysis.target_config import TargetClient, from_environment


class TargetConfigTest(unittest.TestCase):
    def setUp(self):
        self.instance = str(uuid4())
        self.commands = []
        self.current = None
        self.writes = []
        self.saved = {}
        self.client = TargetClient(AgentTarget('https://example.invalid', self.instance, 'x' * 48, transport=self.transport))

    def transport(self, mode, raw, key):
        body = json.loads(raw)
        command, data = body['command'], body['payload']
        self.commands.append(command)
        if command == 'capabilities':
            result = {'schema_version': 3, 'instance_ref': self.instance, 'commands': [
                {'command': 'source-mapping-list', 'versions': [1]},
                {'command': 'source-mapping-set', 'versions': [1]}]}
        elif command == 'status':
            result = {'chats': [{'id': 3, 'name': 'Synthetic chat', 'platform': 'telegram'},
                                {'id': 4, 'name': 'Other chat', 'platform': 'whatsapp'}]}
        elif command == 'entity-version':
            result = {'entity': 'chat', 'id': data['id'], 'version': 'v1'}
        elif command == 'source-mapping-list':
            result = {'schema_version': 1, 'items': [self.current] if self.current else []}
        elif command == 'source-mapping-set':
            from hashlib import sha256
            self.writes.append((raw, key))
            self.current = {'chat_id': data['chat_id'], 'revision': '1', 'active': True}
            result = {'schema_version': 1, 'chat_id': data['chat_id'], 'revision': '1'}
            self.saved[key] = {'found': True, 'payload_hash': sha256(raw).hexdigest(), 'result': result}
        elif command == 'operation-status':
            result = self.saved.get(data['idempotency_key'], {'found': False})
        else:
            self.fail(command)
        return 200, canonical(result)

    def test_chats_and_mapping_are_verified_and_recovered(self):
        namespace = str(uuid4())
        page = self.client.chats('chat', None, 1)
        self.assertEqual(page['items'][0]['id'], 3)
        self.assertIsNotNone(page['next_cursor'])
        self.assertEqual(self.client.chats('chat', page['next_cursor'], 1)['items'][0]['id'], 4)
        with self.assertRaises(ValueError):
            self.client.chats('different', page['next_cursor'], 1)
        self.assertEqual(self.client.chat(3)['revision'], 'v1')
        self.assertEqual(self.client.set_mapping(namespace, '-100', 3, None, 'test', 'local-key'), '1')
        self.assertEqual(self.client.set_mapping(namespace, '-100', 3, None, 'test', 'local-key'), '1')
        self.assertEqual(len(self.writes), 1)
        self.assertNotIn('x' * 48, self.writes[0][0].decode())
        self.assertEqual(len(self.writes[0][1]), 64)
        with self.assertRaises(DefiniteRejection):
            self.client.set_mapping(namespace, '-100', 4, None, 'test', 'another-key')
        self.assertEqual(len(self.writes), 1)

    def test_loopback_config_is_explicit_and_blocks_remote_http(self):
        base = {'AGENT_INSTANCE_REF': self.instance, 'AGENT_API_KEY': 'x' * 48,
                'AGENT_API_URL': 'http://127.0.0.1:7777', 'AGENT_API_LOCAL_PROXY_HOST': 'test.invalid'}
        self.assertEqual(from_environment(base).agent.origin, 'http://127.0.0.1:7777')
        for changes in ({'AGENT_API_URL': 'http://192.0.2.1:7777'},
                        {'AGENT_API_URL': 'http://localhost:7777'},
                        {'AGENT_API_LOCAL_PROXY_HOST': None},
                        {'AGENT_API_LOCAL_PROXY_HOST': 'evil.example.com'}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                from_environment({**base, **changes})

    def test_capability_identity_mismatch_prevents_mapping(self):
        self.client.agent.instance_ref = str(uuid4())
        # Transport still represents the configured original server identity.
        original = self.instance
        def transport(mode, raw, key):
            return 200, canonical({'schema_version': 3, 'instance_ref': original, 'commands': []})
        self.client.agent._transport = transport
        with self.assertRaises(DefiniteRejection):
            self.client.set_mapping(str(uuid4()), '-100', 3, None, 'test', 'local-key')
