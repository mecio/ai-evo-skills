import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock
from ai_evo_skills import catalog_confirmation as c
from ai_evo_skills.conversation_models import ConversationError
from ai_evo_skills.human_confirmation_mcp import HumanInputServer


class CatalogConfirmationTest(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);self.root=Path(temp.name)
        (self.root/'.ai-evo-work/issue-1').mkdir(parents=True)
        (self.root/'.ai-evo').mkdir()
        self.semantic={'command':'example-cmd-adopt','issue':1,'question':'Approve exact snapshot?',
            'options':[{'id':'yes','label':'Yes','description':'Adopt'},{'id':'no','label':'No','description':'Stop'}],
            'snapshot':{'head':'a'*40}}

    def test_cli_accepts_ai_commands_but_not_recipes_or_unknown_skills(self):
        from ai_evo_skills import cli
        from types import SimpleNamespace
        command = SimpleNamespace(kind='command', script_execution=None, execution_definition={'kind':'ai'})
        context = SimpleNamespace(registry={self.semantic['command']:command})
        with mock.patch.object(cli,'validated_context',return_value=context), \
             mock.patch.object(cli.sys,'stdin',io.StringIO(json.dumps(self.semantic))), \
             mock.patch.object(cli.Path,'cwd',return_value=self.root), \
             mock.patch.object(cli.sys,'stdout',io.StringIO()) as output:
            cli.cmd_human_input(SimpleNamespace(human_input_command='request'))
            self.assertEqual('pending',json.loads(output.getvalue())['status'])
        for skill in (None, SimpleNamespace(kind='recipe',execution_definition={'kind':'ai'})):
            with mock.patch.object(cli,'validated_context',return_value=SimpleNamespace(registry={self.semantic['command']:skill})), \
                 mock.patch.object(cli.sys,'stdin',io.StringIO(json.dumps(self.semantic))):
                with self.assertRaises(cli.EvoError):cli.cmd_human_input(SimpleNamespace(human_input_command='request'))

    def test_exact_snapshot_origin_and_single_answer(self):
        value=c.request(self.root,self.semantic)
        c.present(self.root,1,value['id'],adapter='cli',session='terminal',actor='alice')
        for origin in ({'adapter':'discord','session':'terminal','actor':'alice'},
                       {'adapter':'cli','session':'other','actor':'alice'},
                       {'adapter':'cli','session':'terminal','actor':'bob'}):
            with self.assertRaises(ConversationError):c.answer(self.root,1,value['id'],'yes',**origin)
        c.answer(self.root,1,value['id'],'yes',adapter='cli',session='terminal',actor='alice')
        self.assertEqual('yes',c.request(self.root,self.semantic)['choice'])
        with self.assertRaises(ConversationError):c.answer(self.root,1,value['id'],'yes',adapter='cli',session='terminal',actor='alice')
        changed={**self.semantic,'snapshot':{'head':'b'*40}}
        fresh=c.request(self.root,changed);self.assertEqual('pending',fresh['status']);self.assertNotEqual(value['id'],fresh['id'])

    def test_declined_expired_and_predating_answers(self):
        value=c.request(self.root,self.semantic)
        c.present(self.root,1,value['id'],adapter='cli',session='s',actor='a')
        with self.assertRaises(ConversationError):c.answer(self.root,1,value['id'],'yes',adapter='cli',session='s',actor='a',received_at='2000-01-01T00:00:00+00:00')
        result=c.answer(self.root,1,value['id'],'no',adapter='cli',session='s',actor='a');self.assertEqual('no',result['choice'])
        store=c.store_for(self.root,1);value=c._read(store);value['expires_at']='2000-01-01T00:00:00+00:00';c._write_json(c._path(store),value)
        self.assertIsNone(c.pending(self.root,1));self.assertEqual('pending',c.request(self.root,self.semantic)['status'])

    def test_native_form_has_choices_and_rejects_unrelated_or_cancelled_answer(self):
        with mock.patch.dict('os.environ',{'AI_EVO_HUMAN_ADAPTER':'codex'}):value=c.request(self.root,self.semantic)
        server=HumanInputServer(self.root,'codex',io.StringIO(),io.StringIO())
        request=c.present(self.root,1,value['id'],adapter='codex',session=server.session,actor=server.actor)
        server.reader=io.StringIO(json.dumps({'jsonrpc':'2.0','id':'unrelated','result':{'action':'accept','content':{'choice':'yes'}}})+'\n'+
            json.dumps({'jsonrpc':'2.0','id':'human-'+value['id'],'result':{'action':'cancel'}})+'\n')
        self.assertIsNone(server.ask_catalog('call',request))
        self.assertEqual('pending',c.pending(self.root,1)['status'])
        form=json.loads(server.writer.getvalue())['params']['requestedSchema'];self.assertEqual(['yes','no'],form['properties']['choice']['enum'])

    def test_discord_binding_and_button_routing(self):
        from ai_evo_skills.conversation_router import parse_command
        with mock.patch.dict('os.environ',{'AI_EVO_CONVERSATION_REQUIRED':'1'}):value=c.request(self.root,self.semantic)
        with self.assertRaises(ConversationError):c.present(self.root,1,value['id'],adapter='codex',session='wrong')
        c.present(self.root,1,value['id'],adapter='discord',session='thread')
        command=parse_command('/confirm-catalog '+value['id']+' yes');self.assertEqual('confirm-catalog',command.name)
        self.assertEqual('answered',c.answer(self.root,1,value['id'],'yes',adapter='discord',session='thread',actor='assignee')['status'])

    def test_native_command_wrapper_collects_choice_and_reexecutes_without_model_consent(self):
        from test_native_human_confirmation import Client
        class ChoiceClient(Client):
            def write(self,text):
                value=json.loads(text);self.messages.append(value)
                if value.get('method')=='elicitation/create':
                    self.queue.append({'jsonrpc':'2.0','id':value['id'],'result':{'action':'accept','content':{'choice':'yes'}}})
                return len(text)
        for adapter in ('codex','claude'):
            with self.subTest(adapter=adapter),mock.patch.dict('os.environ',{'AI_EVO_HUMAN_ADAPTER':adapter}):
                semantic={**self.semantic,'snapshot':{'adapter_fixture':adapter}}
                value=c.request(self.root,semantic);client=ChoiceClient();server=HumanInputServer(self.root,adapter,client,client)
                server.handle({'jsonrpc':'2.0','id':1,'method':'initialize','params':{'capabilities':{'elicitation':{'form':{}}}}})
                pause={'status':'input-required','human_request':{k:value[k] for k in ('kind','id','issue','request_sha256')}}
                with mock.patch('ai_evo_skills.native_catalog.execute_command',side_effect=[(pause,'Question'),({'origin':'pre-existing'},'Adopted')]) as run:
                    server.handle({'jsonrpc':'2.0','id':2,'method':'tools/call','params':{'name':'execute_catalog_command','arguments':{'command':semantic['command'],'inputs':{}}}})
                    self.assertEqual(2,run.call_count)
                self.assertEqual('yes',c.request(self.root,semantic)['choice'])
                self.assertEqual('Adopted',client.messages[-1]['result']['content'][0]['text'])

    def test_native_script_command_registers_catalog_question_before_presentation(self):
        from ai_evo_skills.native_catalog import execute_command
        from subprocess import CompletedProcess
        from unittest.mock import patch
        semantic = {**self.semantic, 'command': 'epic-verification-choice'}
        plan = {'application': {'script_execution': {'kind': 'script'}}}
        def fake_run(argv, **kwargs):
            if 'plan' in argv:
                return CompletedProcess(argv, 0, json.dumps(plan), '')
            artifacts = Path(argv[argv.index('--artifacts-dir') + 1])
            artifacts.mkdir(parents=True)
            (artifacts / 'output.json').write_text(json.dumps({
                'status': 'input-required', 'human_request': semantic}))
            return CompletedProcess(argv, 3, '', '')
        with patch.dict('os.environ', {'AI_EVO_HUMAN_ADAPTER': ''}), \
             patch('ai_evo_skills.native_catalog.subprocess.run', side_effect=fake_run):
            result, _ = execute_command(self.root, 'claude', 'native-1', semantic['command'], {'issue': '1'})
        request = result['human_request']
        self.assertEqual('catalog-choice', request['kind'])
        self.assertEqual(request['id'], c.pending(self.root, 1)['id'])
        self.assertEqual('claude', c.pending(self.root, 1)['delivery_adapter'])
        c.present(self.root, 1, request['id'], adapter='claude', session='native-1', actor='human')
        c.answer(self.root, 1, request['id'], 'yes', adapter='claude', session='native-1', actor='human')
        self.assertEqual('yes', c.recorded(self.root, 1)['choice'])

    def test_interactive_cli_registers_raw_catalog_question(self):
        class Terminal:
            def __enter__(self): return self
            def __exit__(self, *_): return False
            def write(self, _): return None
            def flush(self): return None
            def readline(self): return 'yes\n'
        with mock.patch('builtins.open', return_value=Terminal()), \
             mock.patch.dict('os.environ', {'AI_EVO_HUMAN_ADAPTER': 'cli'}):
            self.assertTrue(c.terminal_answer(self.root, {'status': 'input-required',
                                                           'human_request': self.semantic}))
        self.assertEqual('yes', c.recorded(self.root, 1)['choice'])

    def test_conversation_answer_preserves_assignee_and_owner_gates(self):
        from test_conversation_wip_adoption import WipAdoptionTest
        f=WipAdoptionTest();f.setUp();self.addCleanup(f.doCleanups)
        with mock.patch('ai_evo_skills.catalog_confirmation.answer') as answer:
            identity='a'*32
            self.assertEqual('error',f.handle('/confirm-catalog '+identity+' yes',actor='bob').kind)
            self.assertEqual('error',f.handle('/confirm-catalog '+identity+' yes',adapter='cli').kind)
            answer.assert_not_called()
            self.assertEqual('command_result',f.handle('/confirm-catalog '+identity+' yes').kind)
            self.assertEqual('alice',answer.call_args.kwargs['actor'])
            self.assertEqual('thread-321',answer.call_args.kwargs['session'])

    def test_draft_scope_and_existing_creation_consent_are_distinct(self):
        semantic={**self.semantic,'issue':0,'snapshot':{'title':'Title','body':'Body'}}
        value=c.request(self.root,semantic)
        c.present(self.root,0,value['id'],adapter='cli',session='terminal',actor='human')
        c.answer(self.root,0,value['id'],'yes',adapter='cli',session='terminal',actor='human')
        self.assertEqual('yes',c.request(self.root,semantic)['choice'])
        draft={'schema_version':1,'title':'Title','body':'Body','assignees':['alice'],'creation_authorized':True}
        with self.assertRaises(ConversationError):c.creation_authorization(self.root,draft,'example/repo','a'*32)
        directory=self.root/'.ai-evo-work/conversations/creation';directory.mkdir(parents=True,exist_ok=True)
        state={'draft_id':'a'*32,'repository':'example/repo','actor':'alice','last_event':'human-event','status':'creating',
               'context':{'stage':'ready','text_approved':True,**{k:draft[k] for k in ('title','body','assignees')}}}
        path=directory/'dialogue.json';c._write_json(path,state)
        self.assertTrue(c.creation_authorization(self.root,draft,'example/repo','a'*32)['authorized'])
        with self.assertRaises(ConversationError):c.creation_authorization(self.root,{**draft,'body':'changed'},'example/repo','a'*32)
        with self.assertRaises(ConversationError):c.creation_authorization(self.root,draft,'other/repo','a'*32)
        state['status']='dialogue';c._write_json(path,state)
        with self.assertRaises(ConversationError):c.creation_authorization(self.root,draft,'example/repo','a'*32)
