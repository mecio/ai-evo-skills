"""Mapped refinement uses the existing issue command path and trust boundaries."""
from dataclasses import replace
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from ai_evo_skills.conversation_binding import IssueBinding
from ai_evo_skills.conversation_models import ChannelRef, InboundMessage, ConversationError
from ai_evo_skills.conversation_router import parse_command
from ai_evo_skills.conversation_service import ConversationConfig, ConversationService
from ai_evo_skills.conversation_store import IssueConversationStore, _write_json
from ai_evo_skills.discord_channel import discord_command_text


class ConversationRefineTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.project = Path(temp.name)
        self.skills = self.project/'.ai-evo-prj/skills'
        self.name = 'demo-recipe-edit-issue'
        recipe = self.skills/'catalog/recipes'/self.name
        recipe.mkdir(parents=True)
        (recipe/'SKILL.md').write_text(f'---\nname: {self.name}\ndescription: Refine\nmetadata: {{ai-evo-kind: recipe, ai-evo-version: "1.0"}}\n---\n')
        self.index = self.skills/'config/conversation-routing.yaml'
        self.index.parent.mkdir()
        self.mapping()
        self.work = self.project/'.ai-evo-work'
        issue = self.work/'issue-42'
        issue.mkdir(parents=True)
        _write_json(issue/'issue-metadata.json', {'schema_version':1,'issue':42,'repository':'owner/repo','assignees':['alice']})
        identities = self.work/'conversations/identities.json'
        identities.parent.mkdir(mode=0o700)
        _write_json(identities, {'schema_version':1,'identities':[
            {'developer_id':name,'display_name':name,'github_login':name,'git_emails':[name+'@example.invalid'], 'git_names':[],
             'external_accounts':[{'adapter':adapter,'external_user_id':name} for adapter in ('discord','cli')],
             'role':'developer','enabled':True,'can_create_issue':False,'repository_allowlist':['owner/repo']}
            for name in ('alice','bob')]})
        self.agent = Mock()
        self.agent.invoke_skill.return_value = {'output':'Refinement completed'}
        self.contexts = SimpleNamespace(project=self.project, bound_issue=lambda _: {'coordinator_root':str(self.project)})
        self.service = ConversationService(self.work, identities, ConversationConfig('chat','supervise','codex'), self.agent, self.contexts)
        self.store = IssueConversationStore(self.work,42)
        self.sequence = 0

    def mapping(self, kind='recipe', name=None):
        self.index.write_text(f'schema_version: 1\nhandoffs:\n  issue_refinement: {{kind: {kind}, name: {name or self.name}}}\n')

    def send(self, command, *, adapter='discord', user='alice', conversation='thread-42', event=None,
             received_at='2026-12-16T12:00:00+00:00'):
        self.sequence += 1
        message = InboundMessage(ChannelRef(adapter, conversation), event or str(self.sequence), user+'@example.invalid' if adapter == 'cli' else user,
                                 discord_command_text(command) if adapter=='discord' else command,
                                 received_at)
        return self.service.handle(IssueBinding(42,self.work/'issue-42',adapter,conversation),message)[0]

    def test_discord_refine_is_mapped_and_replay_does_not_repeat(self):
        reply = self.send('!refine',event='same')
        self.assertEqual(reply.kind,'workflow_result')
        self.assertEqual(self.agent.invoke_skill.call_args.args[1:5],(self.name,'recipe',42,'codex'))
        self.assertEqual(self.agent.invoke_skill.call_args.kwargs['project_root'],self.project)
        self.assertNotIn('inputs',self.agent.invoke_skill.call_args.kwargs)
        self.assertEqual(self.send('!refine',event='same').text,reply.text)
        self.assertEqual(self.agent.invoke_skill.call_count,1)
        self.agent.run.assert_not_called()

    def test_cli_new_attempt_passes_only_explicit_reason(self):
        reply = self.send('/refine --new-attempt Changed scope for renewal',adapter='cli')
        self.assertEqual(reply.kind,'workflow_result')
        self.assertEqual(self.agent.invoke_skill.call_args.kwargs['inputs'],
                         {'new_workflow_attempt':'true','reason':'Changed scope for renewal'})
        self.assertFalse((self.work/'issue-42/attempt-02').exists())
        for invalid in ('/refine 99','/refine --new-attempt','/refine --new-attempt   ','/refine --new-attempt x\ny'):
            with self.assertRaises(ConversationError): parse_command(invalid)

    def test_missing_mapping_and_context_fail_without_execution(self):
        self.index.unlink()
        self.assertEqual(self.send('!refine').kind,'error')
        self.mapping(name='demo-recipe-missing')
        self.assertEqual(self.send('!refine').kind,'error')
        self.mapping()
        self.contexts.bound_issue = lambda _: None
        self.contexts.candidates = lambda: []
        self.assertEqual(self.send('!refine').kind,'input_request')
        self.agent.invoke_skill.assert_not_called()

    def test_non_assignee_other_channel_and_pending_question_cannot_refine(self):
        self.assertEqual(self.send('!refine',user='bob').kind,'error')
        self.store.initialize_owner('discord')
        self.assertEqual(self.send('/refine',adapter='cli',conversation='cli-42').kind,'error')
        with patch.object(IssueConversationStore,'get_pending',return_value={'kind':'supervisor_input'}):
            self.assertEqual(self.send('!refine').kind,'error')
        self.agent.invoke_skill.assert_not_called()

    def test_active_work_blocks_refinement(self):
        self.store.initialize_owner('discord')
        self.store.start_work('discord', 'alice', 'existing-turn')
        self.assertEqual(self.send('!refine').kind, 'error')
        self.assertEqual(self.store.snapshot()['active_work']['turn_id'], 'existing-turn')
        self.agent.invoke_skill.assert_not_called()

    def test_help_and_toolbar_expose_refine_without_running_it(self):
        help_reply = self.send('!refine --help')
        self.assertIn('--new-attempt',help_reply.text)
        toolbar = self.send('!toolbar plan')
        self.assertTrue(any(action['command'] == '!refine' for action in toolbar.actions))
        self.assertLessEqual(len(toolbar.actions),25)
        self.agent.invoke_skill.assert_not_called()

    def test_acme_maps_refinement_to_an_existing_recipe(self):
        root = Path(__file__).resolve().parents[1]
        import yaml
        mapping = yaml.safe_load((root/'examples/acme/conversation-routing.example.yaml').read_text())['handoffs']['issue_refinement']
        self.assertEqual(mapping['kind'],'recipe')
        self.assertTrue((root/'examples/acme/catalog/recipes'/mapping['name']/'recipe.yaml').is_file())

    def check_base_answer(self, adapter):
        from ai_evo_skills.catalog_confirmation import request, present
        (self.project / '.ai-evo').mkdir()
        source_turn = 'original-refinement'
        source = self.store.state_dir / 'artifacts' / source_turn
        source.mkdir(parents=True)
        (source / 'plan.json').write_text(json.dumps({'profile': {'adapter': 'codex'}}))
        semantic = {'command': 'demo-cmd-base', 'issue': 42, 'question': 'Use this exact base?',
                    'options': [{'id': 'yes', 'label': 'Use base', 'description': 'Record it'},
                                {'id': 'no', 'label': 'Wait', 'description': 'Leave it'}],
                    'snapshot': {'oid': 'a' * 40}}
        conversation = 'thread-42' if adapter == 'discord' else 'cli-42'
        with patch.dict(os.environ, {'AI_EVO_HUMAN_ADAPTER': adapter}):
            receipt = request(self.project, semantic)
        present(self.project, 42, receipt['id'], adapter=adapter, session=conversation, actor='alice')
        session = 'issue-42/attempt-01/01-refine-attempt-01'
        self.store.set_pending({'schema_version': 1, 'kind': 'recipe_suffix', 'issue': 42,
            'recipe': self.name, 'source_turn_id': source_turn, 'session': session,
            'attempt': 'attempt-01', 'request_id': receipt['id'], 'adapter': adapter,
            'conversation_id': conversation, 'actor': 'alice'})
        current = datetime.now(timezone.utc).isoformat()
        with patch('ai_evo_skills.recipe_suffix_resume.load', return_value=({'profile': {'adapter': 'codex'}}, [], session)) as checked:
            prefix = '!' if adapter == 'discord' else '/'
            reply = self.send(f"{prefix}confirm-catalog {receipt['id']} yes", adapter=adapter,
                              conversation=conversation, received_at=current)
        self.assertEqual('workflow_result', reply.kind, reply.text)
        self.assertIsNone(self.store.get_pending())
        self.assertEqual({'artifacts': str(source), 'issue': 42},
                         self.agent.invoke_skill.call_args.kwargs['resume_source'])
        checked.assert_called_once()
        self.assertEqual('error', self.send(prefix + 'resume-base', adapter=adapter,
                                            conversation=conversation).kind)

    def test_base_answer_resumes_mapped_recipe_in_discord(self):
        self.check_base_answer('discord')

    def test_base_answer_resumes_mapped_recipe_in_cli(self):
        self.check_base_answer('cli')

    def test_open_question_resumes_in_same_attempt_and_original_adapter(self):
        calls = []
        def invoke(turn_id, name, kind, issue, adapter, artifacts, **kwargs):
            calls.append(kwargs.get('inputs'))
            artifacts.mkdir(parents=True)
            if len(calls) == 1:
                question = {'status':'user-decision-required', 'questions':[{'question':'Which date applies?'}]}
                _write_json(artifacts/'plan.json', {'recipe':self.name, 'execution':{'steps':[
                    {'id':'verify', 'with':{'worklog_session_name':'issue-42/attempt-01/01-refine-attempt-01'}},
                    {'id':'refine', 'with':{'issue':'42'}}]}})
                pause = artifacts/'step-002'; pause.mkdir()
                _write_json(pause/'pause.json', question)
                return {'output':json.dumps({'status':'paused','step':'refine','output':question})}
            checkpoint = self.work/'issue-42/attempt-01/01-refine-attempt-01/session.json'
            checkpoint.parent.mkdir(parents=True, exist_ok=True)
            _write_json(checkpoint, {'schema_version':1})
            return {'output':'Refinement completed'}
        self.agent.invoke_skill.side_effect = invoke
        first = self.send('!refine')
        self.assertEqual('input_request', first.kind, first.text)
        self.assertIn('Which date applies?', first.text)
        pending = self.store.get_pending()
        self.assertEqual('attempt-01', pending['attempt'])
        self.assertEqual('error', self.send('!refine').kind)
        self.assertEqual('error', self.send('/refine --answer 2027-01-01', adapter='cli',conversation='cli-42').kind)
        second = self.send('!refine --answer 2027-01-01')
        self.assertEqual('workflow_result', second.kind, second.text)
        payload = json.loads(calls[1]['developer_instructions'])
        self.assertEqual('refinement-answer',payload['kind'])
        self.assertEqual('2027-01-01',payload['developer_reply'])
        self.assertEqual(pending['worklog_session_name'],payload['worklog_session_name'])
        self.assertIsNone(self.store.get_pending())
        self.assertEqual('error', self.send('!refine --answer replay').kind)

    def test_refine_answer_parser_and_plain_text_reply(self):
        self.assertEqual('refine-answer', parse_command('/refine --answer 2027-01-01').name)
        for invalid in ('/refine --answer', '/refine --answer ', '/refine --answer x\ny'):
            with self.assertRaises(ConversationError): parse_command(invalid)
        self.store.initialize_owner('discord')
        self.contexts.evidence = lambda _: {'status':'verified'}
        self.store.set_pending({'schema_version':1,'issue':42,'kind':'refinement_input',
            'question':'Which date applies?','question_at':'2026-12-16T12:00:00+00:00',
            'source_turn_id':'a'*32,'pause_sha256':'b'*64,
            'worklog_session_name':'issue-42/attempt-01/01-refine-attempt-01',
            'attempt':'attempt-01','adapter':'discord','conversation_id':'thread-42','actor':'alice'})
        status = self.send('!status')
        self.assertIn('Which date applies?',status.text)
        checkpoint = self.work/'issue-42/attempt-01/01-refine-attempt-01/session.json'
        checkpoint.parent.mkdir(parents=True, exist_ok=True)
        _write_json(checkpoint, {'schema_version':1})
        reply = self.send('2027-01-01')
        self.assertEqual('workflow_result',reply.kind,reply.text)
        instructions = json.loads(self.agent.invoke_skill.call_args.kwargs['inputs']['developer_instructions'])
        self.assertEqual('2027-01-01',instructions['developer_reply'])

    def test_answer_without_checkpoint_cannot_claim_completion(self):
        self.store.initialize_owner('discord')
        self.store.set_pending({'schema_version':1,'issue':42,'kind':'refinement_input',
            'question':'Which date applies?','question_at':'2026-12-16T12:00:00+00:00',
            'source_turn_id':'a'*32,'pause_sha256':'b'*64,
            'worklog_session_name':'issue-42/attempt-01/01-refine-attempt-01',
            'attempt':'attempt-01','adapter':'discord','conversation_id':'thread-42','actor':'alice'})
        reply = self.send('!refine --answer 2027-01-01')
        self.assertEqual('error',reply.kind)
        self.assertIn('checkpoint',reply.text)
        self.assertIsNotNone(self.store.get_pending())
