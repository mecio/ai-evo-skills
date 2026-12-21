"""Protocol-level tests for native Codex/Claude human elicitation and configuration."""
import io
import json
from pathlib import Path
import tempfile
import tomllib
import unittest
from unittest.mock import patch
from ai_evo_skills.human_confirmation_mcp import HumanInputServer
from ai_evo_skills.human_confirmation_setup import install
from ai_evo_skills.conversation_models import ConversationError
from ai_evo_skills.human_confirmation import prepare_wip, resolve_wip
from datetime import datetime, timedelta, timezone

PREVIEW = {'schema_version':1,'status':'ready','issue':321,'attempt':1,'request_sha256':'a'*64,
           'wip_sha256':'b'*64,'assignment_id':'run-002','branch':'feature/issue/321',
           'worktree':'/work/tree','files':[' M file.php']}

class Client(io.StringIO):
    def __init__(self, mode='accept'):
        super().__init__();self.queue=[];self.messages=[];self.mode=mode
    def write(self, text):
        value=json.loads(text);self.messages.append(value)
        if value.get('method') == 'elicitation/create':
            if self.mode == 'foreign':
                self.queue.append({'jsonrpc':'2.0','id':'another-request','result':{'action':'accept','content':{'confirm':True}}})
            if self.mode != 'eof':
                self.queue.append({'jsonrpc':'2.0','id':value['id'],'result':{
                    'action':'accept' if self.mode in {'accept','false','numeric'} else 'decline',
                    'content':{'confirm': True if self.mode=='accept' else 1 if self.mode=='numeric' else False}}})
        return len(text)
    def readline(self, limit=-1):
        return json.dumps(self.queue.pop(0))+'\n' if self.queue else ''
    def flush(self): pass

class NativeHumanConfirmationTest(unittest.TestCase):
    def server(self, adapter='codex', mode='accept', supported=True):
        client=Client(mode);server=HumanInputServer('/work',adapter,client,client)
        server.handle({'jsonrpc':'2.0','id':1,'method':'initialize','params':{
            'protocolVersion':'2025-11-25','capabilities':{'elicitation':{'form':{}}} if supported else {}}})
        return server,client

    def test_native_refinement_requires_human_text_and_rejects_model_answer(self):
        for adapter in ('codex','claude'):
            with self.subTest(adapter=adapter), \
                 patch('ai_evo_skills.native_refinement_answer.existing',return_value=None), \
                 patch('ai_evo_skills.native_refinement_answer.prepare',
                       return_value={'issue':321,'question':'Which date applies?'}) as prepare, \
                 patch('ai_evo_skills.native_refinement_answer.record') as record:
                server,client=self.server(adapter,mode='decline')
                server.handle({'id':2,'method':'tools/call','params':{
                    'name':'answer_refinement_question',
                    'arguments':{'issue':321,'artifacts_dir':'.ai-evo-work/issue-321/native-refinement/run'}}})
                question=next(m for m in client.messages if m.get('method')=='elicitation/create')
                self.assertIn('Which date applies?',question['params']['message'])
                self.assertEqual('declined',client.messages[-1]['result']['structuredContent']['status'])
                record.assert_not_called()
                prepare.assert_called_once()
                with self.assertRaises(ValueError):
                    server.handle({'id':3,'method':'tools/call','params':{
                        'name':'answer_refinement_question',
                        'arguments':{'issue':321,'artifacts_dir':'run','answer':'model supplied'}}})

    def test_native_refinement_cannot_take_a_discord_question(self):
        from ai_evo_skills.conversation_store import IssueConversationStore
        from ai_evo_skills.native_refinement_answer import prepare
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);work=root/'.ai-evo-work'
            (root/'.ai-evo').mkdir()
            (work/'issue-321').mkdir(parents=True)
            IssueConversationStore(work,321).initialize_owner('discord')
            with self.assertRaisesRegex(ConversationError,'owning conversation adapter'):
                prepare(root,321,str(work/'issue-321/native-refinement/run'),adapter='claude')

    def test_investigated_error_uses_native_confirmation_without_model_consent(self):
        preview = {'id': 'preview', 'status': 'ready', 'issue': 321, 'attempt': 1,
                   'summary': 'Correct a stale plan', 'base_branch': 'main', 'base_oid': 'a'*40,
                   'snapshot_id': 'b'*64,
                   'changes': [{'field': 'risks', 'old': 'Missing fixture', 'new': 'Fixture integrated'}]}
        for adapter in ('codex', 'claude'):
            with self.subTest(adapter=adapter), \
                 patch('ai_evo_skills.native_investigation_resolution.prepare', return_value=preview), \
                 patch('ai_evo_skills.native_investigation_resolution.resolve',
                       return_value={'schema_version': 1, 'issue': 321, 'status': 'applied'}) as resolve:
                server, client = self.server(adapter)
                server.handle({'id': 2, 'method': 'tools/call', 'params': {
                    'name': 'resolve_investigated_error', 'arguments': {'issue': 321}}})
                question = next(m for m in client.messages if m.get('method') == 'elicitation/create')
                self.assertIn('Missing fixture', question['params']['message'])
                self.assertIn('Fixture integrated', question['params']['message'])
                self.assertFalse(question['params']['requestedSchema']['properties']['confirm']['default'])
                self.assertTrue(resolve.call_args.args[-1])
                self.assertEqual('applied', client.messages[-1]['result']['structuredContent']['status'])

    def test_native_investigation_rechecks_snapshot_after_human_answer(self):
        from ai_evo_skills.native_investigation_resolution import resolve
        preview = {'snapshot_id': 'a'*64}
        with patch('ai_evo_skills.native_investigation_resolution.prepare',
                   return_value={'snapshot_id': 'b'*64}), \
             patch('ai_evo_skills.native_investigation_resolution.investigation_resolution') as apply:
            with self.assertRaisesRegex(ConversationError, 'changed while awaiting confirmation'):
                resolve(Path('/work'), 321, preview, True)
            apply.assert_not_called()
            self.assertEqual('declined', resolve(Path('/work'), 321, preview, False)['status'])

    def test_codex_and_claude_receive_native_question_and_only_client_answer_authorizes(self):
        for adapter in ('codex','claude'):
            with self.subTest(adapter=adapter), patch('ai_evo_skills.human_confirmation.wip_adoption',side_effect=[PREVIEW,{'status':'adopted'}]) as handoff:
                server,client=self.server(adapter)
                call={'jsonrpc':'2.0','id':2,'method':'tools/call','params':{'name':'confirm_wip_adoption','arguments':{'issue':321}}}
                server.handle(call)
                question=next(m for m in client.messages if m.get('method')=='elicitation/create')
                self.assertIn('file.php',question['params']['message'])
                self.assertFalse(question['params']['requestedSchema']['properties']['confirm']['default'])
                self.assertEqual(adapter,handoff.call_args.kwargs['origin']['adapter'])
                self.assertEqual(question['id'].removeprefix('human-'),handoff.call_args.kwargs['origin']['request_id'])
                self.assertTrue(handoff.call_args.args[4].startswith('local:'))
                count=len(client.messages);server.handle(call)
                self.assertEqual(2,handoff.call_count);self.assertEqual(count+1,len(client.messages))

    def test_catalog_wrapper_routes_structured_question_then_returns_formatted_result(self):
        semantic = {'kind':'wip-adoption','issue':321,'request_sha256':'a'*64,
                    'question':'Catalog question','options':[{'id':'yes','label':'Yes','description':'Adopt'}, {'id':'no','label':'No','description':'Keep'}]}
        with patch('ai_evo_skills.native_catalog.execute_command', side_effect=[
                ({'status':'input-required','human_request':semantic}, 'Pending'),
                ({'status':'adopted'}, '# Adopted')]) as execute, patch(
                'ai_evo_skills.human_confirmation.wip_adoption', side_effect=[
                    {**PREVIEW,'human_request':semantic},{'status':'adopted'}]):
            server,client=self.server()
            server.handle({'id':2,'method':'tools/call','params':{'name':'execute_catalog_command',
                'arguments':{'command':'project-cmd-adopt','inputs':{'issue':'321'}}}})
            self.assertEqual(2,execute.call_count)
            question=next(m for m in client.messages if m.get('method')=='elicitation/create')
            self.assertIn('Catalog question',question['params']['message'])
            self.assertEqual('# Adopted',client.messages[-1]['result']['content'][0]['text'])
            self.assertEqual({'status':'adopted'},client.messages[-1]['result']['structuredContent'])

    def test_decline_false_eof_foreign_id_and_numeric_boolean_do_not_authorize(self):
        for mode in ('decline','false','eof','foreign','numeric'):
            with self.subTest(mode=mode),patch('ai_evo_skills.human_confirmation.wip_adoption',return_value=PREVIEW) as handoff:
                server,client=self.server(mode=mode)
                server.handle({'id':2,'method':'tools/call','params':{'name':'confirm_wip_adoption','arguments':{'issue':321}}})
                self.assertEqual(1,handoff.call_count)
                self.assertIn('declined',client.messages[-1]['result']['content'][0]['text'])

    def test_unsupported_client_and_model_supplied_consent_block(self):
        with patch('ai_evo_skills.human_confirmation.wip_adoption') as handoff:
            server,client=self.server(supported=False)
            server.handle({'id':2,'method':'tools/call','params':{'name':'confirm_wip_adoption','arguments':{'issue':321}}})
            self.assertTrue(client.messages[-1]['result']['isError']);handoff.assert_not_called()
            server,client=self.server()
            with self.assertRaises(ValueError):
                server.handle({'id':2,'method':'tools/call','params':{'name':'confirm_wip_adoption','arguments':{'issue':321,'confirm':True}}})
            handoff.assert_not_called()

    def test_adapter_session_actor_expiration_and_stale_wip_are_bound(self):
        with patch('ai_evo_skills.human_confirmation.wip_adoption',return_value=PREVIEW) as handoff:
            request=prepare_wip(Path('/work'),Path('/work'),321,'alice','codex','session')
            args={'actor':'alice','adapter':'codex','session':'session','request_id':request['id'],'accepted':True}
            for change in ({'actor':'bob'},{'adapter':'claude'},{'session':'other'},{'request_id':'0'*32},
                           {'received_at':(datetime.now(timezone.utc)-timedelta(days=1)).isoformat()}):
                with self.assertRaises(ConversationError):resolve_wip(Path('/work'),Path('/work'),request,**{**args,**change})
            self.assertEqual(1,handoff.call_count)
            handoff.side_effect=ConversationError('WIP changed')
            with self.assertRaisesRegex(ConversationError,'WIP changed'):resolve_wip(Path('/work'),Path('/work'),request,**args)

    def test_configs_preserve_existing_servers_are_idempotent_and_reject_symlinks(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);(root/'.ai-evo/bin').mkdir(parents=True);(root/'.ai-evo/bin/ai-evo-skills').touch()
            (root/'.codex').mkdir();(root/'.codex/config.toml').write_text('model = "fixture"\n[mcp_servers.other]\ncommand = "existing"\n')
            (root/'.mcp.json').write_text(json.dumps({'mcpServers':{'other':{'command':'existing'}}}))
            self.assertEqual(2,len(install(root)));self.assertEqual([],install(root))
            codex=tomllib.loads((root/'.codex/config.toml').read_text());claude=json.loads((root/'.mcp.json').read_text())
            self.assertEqual('existing',codex['mcp_servers']['other']['command']);self.assertEqual('fixture',codex['model'])
            self.assertEqual('existing',claude['mcpServers']['other']['command'])
            for adapter,config in [('codex',codex['mcp_servers']),('claude',claude['mcpServers'])]:
                self.assertEqual(adapter,config['ai-evo-human-input']['args'][-1])
            (root/'.mcp.json').unlink();(root/'.mcp.json').symlink_to(root/'outside')
            with self.assertRaises(ConversationError):install(root)

    def test_setup_sync_prerequisites_register_enabled_adapters(self):
        from ai_evo_skills.setup_sync import _prerequisites
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);(root/'.ai-evo/bin').mkdir(parents=True);(root/'.ai-evo/bin/ai-evo-skills').touch()
            config=root/'.ai-evo-prj/skills/config';config.mkdir(parents=True)
            (root/'.ai-evo-prj/setup.yaml').write_text('{}')
            (root/'.ai-evo-skills.yaml').write_text('targets: [{adapter: codex, enabled: true}, {adapter: claude, enabled: true}]')
            (config/'conversation-routing.yaml').write_text('schema_version: 1\nhandoffs: {wip_adoption: {kind: local-script, path: scripts/human-input, protocol: 1}}')
            (config/'progression.yaml').write_text('{}')
            with patch('ai_evo_skills.setup_sync.load_progression'):
                results=_prerequisites(root)
            self.assertEqual('fixed',next(r for r in results if r.id=='human-input').status)
            self.assertTrue((root/'.mcp.json').is_file());self.assertTrue((root/'.codex/config.toml').is_file())
