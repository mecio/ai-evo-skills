"""Real effect gate and identity store; only the native human client is simulated."""
import json
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from test_native_human_confirmation import Client
from ai_evo_skills.human_confirmation_mcp import HumanInputServer
from ai_evo_skills.remote_effects import RemoteEffectGate
from ai_evo_skills.conversation_models import ConversationError


def fixture(root):
    subprocess.run(['git', 'init', '-q', str(root)], check=True)
    subprocess.run(['git', '-C', str(root), 'config', 'user.email', 'alice@example.test'], check=True)
    (root / '.ai-evo').mkdir()
    work = root / '.ai-evo-work'
    issue = work / 'issue-4'
    (issue / 'attempt-01').mkdir(parents=True)
    (issue / 'issue-metadata.json').write_text(json.dumps({
        'schema_version': 1, 'issue': 4, 'repository': 'owner/repo', 'assignees': ['alice']}))
    private = work / 'conversations'; private.mkdir(mode=0o700)
    identities = private / 'identities.json'
    identities.write_text(json.dumps({'schema_version': 1, 'identities': [{
        'developer_id': 'alice', 'display_name': 'Alice', 'github_login': 'alice',
        'git_emails': ['alice@example.test'], 'git_names': ['Alice'],
        'external_accounts': [{'adapter': 'discord', 'external_user_id': '123'}],
        'role': 'developer', 'enabled': True, 'can_create_issue': True,
        'repository_allowlist': ['owner/repo']}]})); identities.chmod(0o600)
    gate = RemoteEffectGate(root, work, 4)
    request = gate.request('attempt-01', 'issue_implementation_plan',
                           'owner/repo:issue/4/implementation-plan', 'a'*64)
    return gate, request


def confirm(root, request, adapter='claude', mode='accept', supported=True, mutate=None):
    class NativeClient(Client):
        def write(self, text):
            value = json.loads(text)
            if value.get('method') == 'elicitation/create' and mutate:
                mutate()
            return super().write(text)
    client = NativeClient(mode)
    server = HumanInputServer(root, adapter, client, client)
    server.handle({'id': 1, 'method': 'initialize', 'params': {
        'capabilities': {'elicitation': {'form': {}}} if supported else {}}})
    call = {'id': 2, 'method': 'tools/call', 'params': {'name': 'confirm_remote_effect',
             'arguments': {'issue': 4, 'request_id': request['request_id']}}}
    server.handle(call)
    return server, client, call


class NativeRemoteConfirmationTest(unittest.TestCase):
    def test_native_approval_consumes_real_gate_once_for_both_adapters(self):
        for adapter in ('claude', 'codex'):
            with self.subTest(adapter=adapter), tempfile.TemporaryDirectory() as directory:
                root = Path(directory); gate, request = fixture(root)
                with self.assertRaises(ConversationError):
                    gate.authorize(request['request_id'], request['attempt'], request['effect'], request['target'], request['resource_version'])
                server, client, call = confirm(root, request, adapter)
                self.assertEqual('approved', gate.status()['status'])
                server.handle({'id': 5, 'method': 'tools/list'})
                tool = next(t for t in client.messages[-1]['result']['tools'] if t['name'] == 'confirm_remote_effect')
                from jsonschema import validate
                validate(next(m['result']['structuredContent'] for m in client.messages if m.get('id') == 2), tool['outputSchema'])
                self.assertIn('@'+adapter+':'+server.session+':local:', gate.status()['approved_by'])
                question = next(m for m in client.messages if m.get('method') == 'elicitation/create')
                self.assertIn(request['resource_version'], question['params']['message'])
                args = (request['request_id'], request['attempt'], request['effect'], request['target'], request['resource_version'])
                gate.authorize(*args); gate.complete(*args)
                server.handle(call)
                self.assertEqual('completed', gate.status()['status'])
                self.assertEqual(1, sum(m.get('method') == 'elicitation/create' for m in client.messages))
                with self.assertRaises(ConversationError): gate.authorize(*args)

    def test_decline_disconnect_foreign_numeric_and_unsupported_stay_pending(self):
        for mode, supported in [('decline',True), ('eof',True), ('foreign',True), ('numeric',True), ('accept',False)]:
            with self.subTest(mode=mode,supported=supported), tempfile.TemporaryDirectory() as directory:
                root=Path(directory); gate, request=fixture(root)
                confirm(root,request,mode=mode,supported=supported)
                self.assertEqual('pending',gate.status()['status'])

    def test_changed_request_expiry_attempt_and_assignee_block_native_answer(self):
        for change in ('version','expiry','attempt','assignee','identity'):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as directory:
                root=Path(directory);gate,request=fixture(root)
                def mutate():
                    if change in ('version','expiry'):
                        value=json.loads(gate.path.read_text())
                        value['resource_version' if change=='version' else 'expires_at'] = (
                            'b'*64 if change=='version' else (datetime.now(timezone.utc)-timedelta(seconds=1)).isoformat())
                        gate.path.write_text(json.dumps(value))
                    elif change=='attempt': (root/'.ai-evo-work/issue-4/attempt-02').mkdir()
                    elif change=='assignee':
                        p=root/'.ai-evo-work/issue-4/issue-metadata.json';v=json.loads(p.read_text());v['assignees']=['bob'];p.write_text(json.dumps(v))
                    else: subprocess.run(['git','-C',str(root),'config','user.email','bob@example.test'],check=True)
                _,client,_=confirm(root,request,mutate=mutate)
                self.assertTrue(client.messages[-1]['result']['isError'])
                self.assertEqual('pending',json.loads(gate.path.read_text())['status'])

    def test_tool_rejects_model_consent_and_stale_reference(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);gate,request=fixture(root)
            server,client,call=confirm(root,{**request,'request_id':'0'*24})
            self.assertTrue(client.messages[-1]['result']['isError'])
            call['id']=3;call['params']['arguments']['confirm']=True
            with self.assertRaises(ValueError): server.handle(call)
            self.assertEqual('pending',gate.status()['status'])
