"""Missing context is a scoped human choice, never an implicit workflow start."""
from datetime import datetime, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import test_conversation_refine as fixtures
from ai_evo_skills.conversation_store import _read_json, _write_json
from ai_evo_skills.discord_gateway import _decision_interaction_raw


class ContextSelectionTest(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.ConversationRefineTest()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.selected = None
        self.choices = [dict(context_id='php8', trunk_ref='refs/heads/php8', coordinator_root=str(self.f.project))]
        self.f.contexts.bound_issue = lambda _: self.selected
        self.f.contexts.candidates = lambda: self.choices
        def choose(*args):
            self.selected = dict(self.choices[0])
            return self.selected
        self.f.contexts.choose_issue = Mock(side_effect=choose)

    def test_run_choice_continues_exact_profile_only_on_explicit_click(self):
        with patch.object(self.f.service, '_supervise', side_effect=lambda store, binding, message, actor, profile: self.f.service._reply(message, 'command_result', 'started')) as run, patch.object(self.f.service, '_plan_completion_required', return_value=False):
            reply = self.f.send('!run supervised-draft-prs')
            self.assertEqual(reply.kind, 'input_request')
            self.assertEqual(reply.actions[0]['label'], 'php8')
            run.assert_not_called()
            selected = self.f.send(reply.actions[0]['command'], event='click')
            self.assertEqual(selected.actions[0]['command'], '!run supervised-draft-prs')
            run.assert_not_called()
            self.assertEqual(self.f.send(reply.actions[0]['command'], event='click').actions, selected.actions)
            self.f.contexts.choose_issue.assert_called_once()
            self.assertEqual(self.f.send(selected.actions[0]['command']).text, 'started')
            run.assert_called_once()

    def test_refine_and_cli_offer_selection_without_execution(self):
        reply = self.f.send('!refine')
        self.assertEqual(reply.kind, 'input_request')
        selected = self.f.send(reply.actions[0]['command'])
        self.assertEqual(selected.actions[0]['command'], '!refine')
        self.f.agent.invoke_skill.assert_not_called()

    def test_stale_changed_and_unauthorized_choices_do_not_bind(self):
        reply = self.f.send('!run supervised-local')
        command = reply.actions[0]['command']
        self.assertEqual(self.f.send(command, user='bob').kind, 'error')
        self.assertEqual(self.f.send(command, conversation='other-thread').kind, 'error')
        self.choices[0]['coordinator_root'] += '-changed'
        self.assertEqual(self.f.send(command).kind, 'error')
        self.f.contexts.choose_issue.assert_not_called()

    def test_expired_superseded_and_consumed_buttons_are_rejected(self):
        old = self.f.send('!context').actions[0]['command']
        new = self.f.send('!context').actions[0]['command']
        self.assertEqual(self.f.send(old).kind, 'error')
        path = self.f.store.state_dir/'context-selection.json'
        request = _read_json(path)
        _write_json(path, {**request, 'expires_at':'2000-01-01T00:00:00+00:00'})
        self.assertEqual(self.f.send(new).kind, 'error')
        latest = self.f.send('!context').actions[0]['command']
        self.assertEqual(self.f.send(latest).kind, 'command_result')
        self.assertEqual(self.f.send(latest).kind, 'error')
        self.f.contexts.choose_issue.assert_called_once()

    def test_empty_choices_and_active_work(self):
        self.choices = []
        reply = self.f.send('!run supervised-local')
        self.assertEqual(reply.kind, 'input_request')
        self.assertFalse(reply.actions)
        self.f.store.start_work('discord', 'alice', 'busy')
        self.assertEqual(self.f.send('!context').kind, 'error')

    def test_cli_and_mode_menu(self):
        reply = self.f.send('/run supervised-branch-only', adapter='cli')
        self.assertEqual(reply.kind, 'input_request')
        self.assertIn('/context <id>', reply.text)
        self.assertFalse(reply.actions)
        selected = self.f.send('/context php8', adapter='cli')
        self.assertEqual(selected.kind, 'command_result')

    def test_gateway_accepts_only_bot_context_buttons_in_issue_threads(self):
        command = self.f.send('!context').actions[0]['command']
        interaction = SimpleNamespace(data={'custom_id':'ai-evo:command:'+command},
            message=SimpleNamespace(author=SimpleNamespace(id='bot')),
            channel=SimpleNamespace(id='issue', parent_id='parent'), guild=SimpleNamespace(id='guild'),
            id='click', user=SimpleNamespace(id='alice',bot=False), created_at=datetime.now(timezone.utc))
        def route():
            return _decision_interaction_raw(interaction, parent_id='parent', bot_user_id='bot', project_thread_id='project')
        self.assertEqual(route()['content'], command)
        interaction.channel.id = 'project'
        self.assertIsNone(route())
        interaction.channel.id = 'issue'
        interaction.message.author.id = 'other-bot'
        self.assertIsNone(route())

    def test_sink_renders_context_buttons(self):
        from ai_evo_skills.discord_channel import DiscordConversationSink
        client = Mock()
        client.find_message.return_value = None
        client.send_message.return_value = 'sent'
        reply = self.f.send('!context')
        DiscordConversationSink(client).send(reply)
        buttons = client.send_message.call_args.kwargs['components'][0]['components']
        self.assertEqual(buttons[0]['custom_id'], 'ai-evo:command:'+reply.actions[0]['command'])
