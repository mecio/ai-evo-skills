"""Human WIP confirmation bypasses AI and preserves owner/assignee gates."""
import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch
from ai_evo_skills.conversation_binding import IssueBinding
from ai_evo_skills.conversation_models import ChannelRef, InboundMessage, ConversationError, OutboundMessage
from ai_evo_skills.conversation_service import ConversationConfig, ConversationService
from ai_evo_skills.conversation_store import IssueConversationStore
from ai_evo_skills.conversation_router import parse_command
from ai_evo_skills.discord_channel import discord_command_text, DiscordConversationSink
from ai_evo_skills.conversation_wip_adoption import wip_adoption

class WipAdoptionTest(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);self.root=Path(temp.name)
        (self.root/'issue-321').mkdir();self.store=IssueConversationStore(self.root,321);self.store.initialize_owner('discord')
        self.binding=IssueBinding(321,self.root/'issue-321','discord','thread-321')
        self.service=ConversationService(self.root,self.root/'identities.json',ConversationConfig('chat','supervise','codex'),Mock(),
            SimpleNamespace(project=self.root,bound_issue=lambda issue:{'coordinator_root':str(self.root)}, evidence=lambda issue:{'status':'ready'}))
        self.preview={'schema_version':1,'issue':321,'attempt':1,'status':'ready','request_sha256':'a'*64,
            'wip_sha256':'b'*64,'assignment_id':'run-002','branch':'feature/issue/321','worktree':'/work/tree','files':[' M file.php']}

    def message(self,text,adapter='discord'):
        return InboundMessage(ChannelRef(adapter,'thread-321'),'message','user-1',text,datetime.now(timezone.utc).isoformat(),language='it')

    def handle(self,text,actor='alice',adapter='discord'):
        identities=Mock();identities.assignee.return_value=actor=='alice'
        return self.service._handle_authorized(self.store,self.binding,self.message(text,adapter),
            {'repository':'owner/repo','assignees':['alice']},identities,SimpleNamespace(developer_id=actor))

    def test_preview_confirmation_and_free_text_do_not_run_ai(self):
        with patch('ai_evo_skills.human_confirmation.wip_adoption',return_value=self.preview) as handoff, patch.object(self.service,'_supervise') as ai:
            preview=self.handle('adottarli');request=self.store.human_confirmation()
            self.assertEqual('!confirm-wip '+request['id']+' yes',preview.actions[0]['command'])
            self.assertIn('file.php',preview.text);self.assertNotIn('/adopt-wip',preview.text)
            handoff.return_value={'status':'adopted'}
            done=self.handle('sì');self.assertIn('adottato',done.text)
            self.assertEqual(('a'*64,'alice'),handoff.call_args.args[3:])
            self.assertEqual('discord',handoff.call_args.kwargs['origin']['adapter'])
            self.assertIsNone(self.store.human_confirmation());ai.assert_not_called()

    def test_observer_wrong_owner_and_stale_confirmation_cannot_adopt(self):
        with patch('ai_evo_skills.human_confirmation.wip_adoption',return_value=self.preview) as handoff:
            self.assertEqual('error',self.handle('/adopt-wip',actor='bob').kind)
            self.assertEqual('error',self.handle('/adopt-wip',adapter='cli').kind)
            handoff.assert_not_called()
            self.handle('adottarli');request=self.store.human_confirmation()
            with self.assertRaises(ConversationError):self.handle('/confirm-wip '+'0'*32+' yes')
            handoff.side_effect=ConversationError('WIP changed')
            with self.assertRaisesRegex(ConversationError,'WIP changed'):self.handle('yes')
            self.assertIsNone(self.store.snapshot()['active_work'])
            self.assertIsNone(self.store.human_confirmation())

    def test_cli_answer_and_decline_use_the_same_terminal(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup);root=Path(temp.name);(root/'issue-321').mkdir()
        self.store=IssueConversationStore(root,321);self.store.initialize_owner('cli')
        with patch('ai_evo_skills.human_confirmation.wip_adoption',return_value=self.preview) as handoff:
            result=self.handle('adottarli',adapter='cli');self.assertEqual((),result.actions)
            self.assertIn('Sì oppure No',result.text);self.assertNotIn('/adopt-wip',result.text)
            self.assertIn('annullata',self.handle('no',adapter='cli').text);self.assertEqual(1,handoff.call_count)

    def test_supervisor_adoption_question_is_presented_without_navigation_command(self):
        decision={'question':'Adopt WIP?', 'options':[
            {'id':'adopt-wip','label':'Adopt','description':'Adopt exact changes'},
            {'id':'preserve-wip','label':'Keep','description':'Leave untouched'}]}
        with patch.object(self.service,'_run',return_value={'issue':321,'profile':'supervised-local',
                'status':'handoff-required','reason':'WIP needs consent','decision_request':decision}), patch(
                'ai_evo_skills.human_confirmation.wip_adoption',return_value=self.preview):
            result=self.service._supervise(self.store,self.binding,self.message('continue'),'alice','supervised-local')
        self.assertIn('Confermi',result.text);self.assertTrue(result.actions)
        self.assertIsNotNone(self.store.human_confirmation())

    def test_parser_discord_buttons_and_gateway_accept_only_pending_question_ids(self):
        from ai_evo_skills.discord_gateway import _decision_interaction_raw
        self.assertEqual('adopt-wip',parse_command(discord_command_text('!adopt-wip')).name)
        command='!confirm-wip '+'a'*32+' yes'
        self.assertEqual('confirm-wip',parse_command(discord_command_text(command)).name)
        for invalid in ['/confirm-wip yes','/confirm-wip '+'A'*32+' yes','/confirm-wip '+'a'*32+' maybe']:
            with self.assertRaises(ConversationError):parse_command(invalid)
        client=Mock();client.find_message.return_value=None;client.send_message.return_value='1'
        channel=DiscordConversationSink(client)
        outbound=OutboundMessage(ChannelRef('discord','12345678901234567'),'input_request',
            'Review WIP','turn-wip','wip-confirmation',actions=({'label':'Sì','command':command},))
        channel.send(outbound)
        custom_id=client.send_message.call_args.kwargs['components'][0]['components'][0]['custom_id']
        self.assertEqual('ai-evo:command:'+command,custom_id)
        interaction=SimpleNamespace(data={'custom_id':custom_id},message=SimpleNamespace(author=SimpleNamespace(id=900)),
            channel=SimpleNamespace(id=300,parent_id=200),guild=SimpleNamespace(id=100),id=400,
            user=SimpleNamespace(id=500,bot=False),created_at=datetime.now(timezone.utc))
        self.assertEqual(command,_decision_interaction_raw(interaction,parent_id='200',bot_user_id='900')['content'])
        self.assertIsNone(_decision_interaction_raw(interaction,parent_id='201',bot_user_id='900'))

    def test_project_handoff_validates_result_identity_and_digest(self):
        with patch('ai_evo_skills.conversation_wip_adoption.local_handoff_script',return_value=Path('/helper')) as resolver, patch('ai_evo_skills.conversation_wip_adoption._call',return_value=self.preview) as call:
            self.assertEqual(self.preview,wip_adoption(self.root,self.root,321))
            self.assertEqual('wip_adoption',resolver.call_args.args[2])
            call.return_value={'schema_version':1,'issue':321,'attempt':1,'status':'adopted','request_sha256':'a'*64,'checkpoint':'/receipt'}
            wip_adoption(self.root,self.root,321,'a'*64,'alice')
            self.assertEqual(['approve','--issue','321','--expected-sha256','a'*64,'--actor','alice'],call.call_args.args[2])
            call.return_value['request_sha256']='b'*64
            with self.assertRaises(ConversationError):wip_adoption(self.root,self.root,321,'a'*64,'alice')
            call.return_value={**self.preview,'issue':999}
            with self.assertRaises(ConversationError):wip_adoption(self.root,self.root,321)
