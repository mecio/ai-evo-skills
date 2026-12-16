import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ai_evo_skills.conversation_models import ChannelRef, InboundMessage, ConversationError
from ai_evo_skills.conversation_store import _private_directory, _write_json
from ai_evo_skills.project_issue_import import ProjectIssueImportService
from test_discord_publisher import FakeDiscord


class ProjectIssueImportTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.parent = "12345678901234567"
        self.client = FakeDiscord()
        identities = self.root / "identities.json"
        _write_json(identities, {"schema_version": 1, "identities": [{
            "developer_id": "alice", "display_name": "Alice", "github_login": "alice-gh",
            "git_emails": [], "git_names": [],
            "external_accounts": [{"adapter": "discord", "external_user_id": "user-1"}],
            "role": "developer", "enabled": True, "can_create_issue": True,
            "repository_allowlist": ["owner/repo"],
        }]})
        config_dir = self.root / "integrations/connectors/discord"
        config_dir.mkdir(parents=True, mode=0o700)
        _write_json(config_dir / "config.json", {"schema_version": 1, "enabled": True,
                                                 "channel_id": self.parent})
        self.service = ProjectIssueImportService(self.root, "owner/repo", identities,
                                                 self.parent, self.client)
        self.issue = {"number": 51, "title": "Fix parser", "body": "Details", "state": "OPEN",
                      "url": "https://github.com/owner/repo/issues/51",
                      "assignees": [{"login": "alice-gh"}], "milestone": None}

    def message(self, number, text):
        return InboundMessage(ChannelRef("discord", "98765432109876543", "11111111111111111",
                                         self.parent), str(number), "user-1", text,
                              "2026-12-03T12:00:00+00:00")

    def test_preview_then_import_creates_worklog_and_one_thread(self):
        with patch("ai_evo_skills.project_issue_import.subprocess.run") as run:
            run.return_value = SimpleNamespace(returncode=0, stdout=json.dumps(self.issue))
            preview = self.service.handle(self.message(1, "/issue 51"))[0].text
            self.assertIn("Fix parser", preview)
            self.assertIn("!import-issue 51", preview)
            self.assertFalse((self.root / "issue-51").exists())
            imported = self.service.handle(self.message(2, "/import-issue 51"))[0].text
            self.assertIn("https://discord.com/channels/11111111111111111/", imported)
            metadata = json.loads((self.root / "issue-51/issue-metadata.json").read_text())
            self.assertEqual("owner/repo", metadata["repository"])
            self.assertEqual(["alice-gh"], metadata["assignees"])
            self.assertEqual(1, len([call for call in self.client.calls if call[0] == "create_thread"]))
            again = self.service.handle(self.message(3, "/import-issue 51"))[0].text
            self.assertIn("https://discord.com/channels/11111111111111111/", again)
            self.assertEqual(1, len([call for call in self.client.calls if call[0] == "create_thread"]))
            command = run.call_args.args[0]
            self.assertEqual("owner/repo", command[command.index("--repo") + 1])

    def test_import_keeps_issue_sections_and_lists_in_thread_starter(self):
        self.issue["body"] = ("Checkout problem.\n\n## Scope\n- Login\n- Payment\n\n"
                              "## Acceptance criteria\n- Tests pass.")
        with patch("ai_evo_skills.project_issue_import.subprocess.run") as run:
            run.return_value = SimpleNamespace(returncode=0, stdout=json.dumps(self.issue))
            self.service.handle(self.message(1, "/import-issue 51"))

        starter = next(call[3] for call in self.client.calls if call[0] == "create_thread")
        self.assertIn("\n\n" + self.issue["body"] + "\n\nIssue: `#51`", starter)

    def test_existing_worklog_metadata_is_preserved(self):
        path = self.root / "issue-51"
        _private_directory(path)
        original = {"schema_version": 1, "issue": 51, "repository": "owner/repo",
                    "assignees": ["alice-gh"], "milestone": "release-1"}
        _write_json(path / "issue-metadata.json", original)
        with patch("ai_evo_skills.project_issue_import.subprocess.run") as run:
            run.return_value = SimpleNamespace(returncode=0, stdout=json.dumps(self.issue))
            self.service.handle(self.message(1, "/import-issue 51"))
        self.assertEqual(original, json.loads((path / "issue-metadata.json").read_text()))
        self.assertTrue((path / "discord/state.json").exists())

    def test_existing_worklog_fills_only_missing_publisher_metadata(self):
        path = self.root / "issue-51"
        _private_directory(path)
        _write_json(path / "issue-metadata.json", {
            "schema_version": 1, "issue": 51, "repository": "owner/repo"})
        with patch("ai_evo_skills.project_issue_import.subprocess.run") as run:
            run.return_value = SimpleNamespace(returncode=0, stdout=json.dumps(self.issue))
            self.service.handle(self.message(1, "/import-issue 51"))
        metadata = json.loads((path / "issue-metadata.json").read_text())
        self.assertEqual(["alice-gh"], metadata["assignees"])
        self.assertIsNone(metadata["milestone"])
        self.assertTrue((path / "discord/state.json").exists())

    def test_archived_worklog_is_not_imported(self):
        (self.root / "archive/issue-51").mkdir(parents=True)
        with patch("ai_evo_skills.project_issue_import.subprocess.run") as run:
            run.return_value = SimpleNamespace(returncode=0, stdout=json.dumps(self.issue))
            with self.assertRaisesRegex(ConversationError, "archived"):
                self.service.handle(self.message(1, "/import-issue 51"))
        self.assertFalse((self.root / "issue-51").exists())

    def test_preview_template_button_routes_to_existing_import_and_revalidates_identity(self):
        from dataclasses import replace
        from unittest.mock import Mock
        from ai_evo_skills.discord_channel import DiscordConversationSink, discord_command_text
        from ai_evo_skills.discord_gateway import _decision_interaction_raw
        self.issue['body'] = 'Description ${number} with !import-issue 999 and "quotes".'
        with patch('ai_evo_skills.project_issue_import._github_issue', return_value=self.issue):
            preview = self.service.handle(replace(self.message(1, '/issue 51'), language='it'))[0]
        self.assertIn('Assegnatari:', preview.text)
        self.assertIn('${number}', preview.text)
        self.assertEqual(preview.actions, ({'label': '!import-issue 51', 'command': '!import-issue 51'},))
        self.assertFalse((self.root/'issue-51').exists())
        client = Mock()
        client.find_message.return_value = None
        client.send_message.return_value = '500'
        DiscordConversationSink(client).send(preview)
        button = client.send_message.call_args.kwargs['components'][0]['components'][0]
        self.assertEqual(button['custom_id'], 'ai-evo:command:!import-issue 51')
        channel_id = preview.channel.conversation_id
        interaction = SimpleNamespace(
            data={'custom_id': button['custom_id']},
            message=SimpleNamespace(author=SimpleNamespace(id='bot')),
            channel=SimpleNamespace(id=channel_id, parent_id=self.parent),
            guild=SimpleNamespace(id=preview.channel.workspace_id), id='click-1',
            user=SimpleNamespace(id='user-1', bot=False),
            created_at=SimpleNamespace(isoformat=lambda: '2026-12-03T12:00:00+00:00'))
        def raw():
            return _decision_interaction_raw(interaction, parent_id=self.parent,
                                             bot_user_id='bot', project_thread_id=channel_id)
        command = raw()['content']
        with patch('ai_evo_skills.project_issue_import._github_issue', return_value=self.issue):
            reply = self.service.handle(self.message(2, discord_command_text(command)))[0]
        self.assertIn('linked to Discord thread', reply.text)
        interaction.channel.id = 'other-thread'
        self.assertIsNone(raw())
        interaction.channel.id = channel_id
        interaction.message.author.id = 'foreign-bot'
        self.assertIsNone(raw())
        interaction.message.author.id = 'bot'
        for invalid in ('!import-issue 0', '!import-issue -1', '!import-issue 51 extra', '!import-issue 51\n', '!import-issue 9999999999999999999'):
            interaction.data['custom_id'] = 'ai-evo:command:'+invalid
            self.assertIsNone(raw(), invalid)

        identities = self.root/'identities.json'
        value = json.loads(identities.read_text())
        value['identities'][0]['role'] = 'observer'
        _write_json(identities, value)
        with patch('ai_evo_skills.project_issue_import._github_issue', return_value=self.issue) as lookup:
            with self.assertRaisesRegex(ConversationError, 'mapped developer'):
                self.service.handle(self.message(3, '/import-issue 51'))
            lookup.assert_not_called()
            observer = self.service.handle(self.message(4, '/issue 51'))[0]
        self.assertEqual(observer.actions, ())
        self.assertNotIn('Use !import-issue', observer.text)

    def test_discord_sink_rejects_malformed_import_action(self):
        from unittest.mock import Mock
        from ai_evo_skills.discord_channel import DiscordConversationSink
        sink = DiscordConversationSink(Mock())
        for command in ('!import-issue 0', '!import-issue 51\n', '!import-issue 51; echo x'):
            reply = self.service._reply(self.message(1, '/issue 51'), 'preview',
                                        actions=({'label': 'Import', 'command': command},))
            with self.assertRaisesRegex(ConversationError, 'invalid Discord decision action'):
                sink.send(reply)
        sink.client.send_message.assert_not_called()
