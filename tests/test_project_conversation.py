import json
import hashlib
import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ai_evo_skills.conversation_models import ChannelRef, InboundMessage, ConversationError
from ai_evo_skills.conversation_service import ConversationConfig, ConversationService
from ai_evo_skills.conversation_model_routing import ModelRouting, default_value
from ai_evo_skills.project_conversation import ProjectBinding, ProjectConversationStore
from progression_fixture import write_progression


class ProjectConversationTest(unittest.TestCase):

    def test_discord_skill_help_keeps_input_blocks_together_across_messages(self):
        from ai_evo_skills.catalog_description import render_description
        from ai_evo_skills.discord_channel import render_parts
        from ai_evo_skills.conversation_models import OutboundMessage

        inputs = {f"field_{index}": {"required": True, "description": "Detail " + "word " * 24}
                  for index in range(20)}
        body = render_description("demo-recipe-long-help", "A long recipe.", inputs, {},
                                  format="discord", prefix="!")
        message = OutboundMessage(ChannelRef("discord", "123"), "command_result",
                                  body, "turn-help", "reply-help")
        parts = render_parts(message)
        self.assertGreater(len(parts), 1)
        for key in inputs:
            block = f"`{key}` — obbligatorio: {inputs[key]['description'].strip()}"
            self.assertTrue(any(block in content for content, _ in parts), key)

    def test_language_menu_buttons_render_route_and_persist_only_after_choice(self):
        from dataclasses import replace
        from ai_evo_skills.discord_channel import DiscordConversationSink, discord_command_text
        from ai_evo_skills.discord_gateway import _decision_interaction_raw
        self.service.config = replace(self.service.config, project_thread_id='123')
        channel = ChannelRef('discord', '123')
        binding = ProjectBinding('discord', '123')
        request = InboundMessage(channel, 'language-menu', 'user-1', '/language',
                                 '2026-12-02T12:00:00+00:00')
        store = ProjectConversationStore(self.root)
        menu = self.service.handle(binding, request)[0]
        self.assertEqual(menu.kind, 'command_result')
        self.assertEqual(store.language(channel), 'en')
        self.assertEqual(menu.actions, ({'label': 'Italiano', 'command': '!language it'},
                                        {'label': 'English', 'command': '!language en'}))
        self.assertEqual(menu.actions, self.service.handle(binding, request)[0].actions)
        client = Mock()
        client.find_message.return_value = None
        client.send_message.return_value = '500'
        DiscordConversationSink(client).send(menu)
        buttons = client.send_message.call_args.kwargs['components'][0]['components']
        interaction = SimpleNamespace(data={'custom_id': buttons[0]['custom_id']},
            message=SimpleNamespace(author=SimpleNamespace(id='bot')),
            channel=SimpleNamespace(id='123', parent_id='456'), guild=SimpleNamespace(id='789'),
            id='click', user=SimpleNamespace(id='user-1', bot=False),
            created_at=SimpleNamespace(isoformat=lambda: request.received_at))
        def raw():
            return _decision_interaction_raw(interaction, parent_id='456', bot_user_id='bot', project_thread_id='123')
        command = raw()['content']
        self.service.handle(binding, replace(request, message_id='chosen', text=discord_command_text(command)))
        self.assertEqual(store.language(channel), 'it')
        italian = self.service.handle(binding, replace(request, message_id='menu-again'))[0]
        self.assertIn('Scegli la lingua', italian.text)
        interaction.channel.id = 'issue-thread'
        self.assertEqual(raw()['content'], '!language it')
        interaction.data['custom_id'] = 'ai-evo:command:!language fr'
        self.assertIsNone(raw())
        cli = self.send('/language')
        self.assertIn('/language it', cli.text)
        self.assertEqual(cli.actions, ())
        self.agent.run.assert_not_called()

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.agent = Mock()
        self.agent.run.return_value = {"status": "answered", "response": "Project answer"}
        self.contexts = Mock()
        self.contexts.project = self.root
        self.contexts.candidates.return_value = [{"context_id": "dev", "trunk_ref": "refs/heads/dev",
                                                "coordinator_root": str(self.root)}]
        self.service = ConversationService(self.root, self.root / "identities.json",
            ConversationConfig("test-chat", "test-supervisor", "codex",
                               project_chat_command="test-project", project_repository="acme/repo"),
            self.agent, self.contexts)
        identities = patch("ai_evo_skills.project_conversation.IdentityDirectory.load").start()
        self.addCleanup(patch.stopall)
        self.identity = identities.return_value
        self.identity.resolve.return_value = SimpleNamespace(developer_id="alice", github_login="alice-gh")
        self.sequence = 0

    def send(self, text):
        self.sequence += 1
        message = InboundMessage(ChannelRef("cli", "issue-project"), str(self.sequence), "alice@example.org",
                                 text, "2026-12-02T12:00:00+00:00")
        return self.service.handle(ProjectBinding("cli", "issue-project"), message)[0]

    def test_project_turn_needs_context_and_never_passes_issue(self):
        self.assertEqual("error", self.send("Explain project").kind)
        self.agent.run.assert_not_called()
        self.assertEqual("command_result", self.send("/context dev").kind)
        self.assertEqual("Project answer", self.send("Explain project").text)
        args, kwargs = self.agent.run.call_args
        self.assertNotIn("issue", args[3])
        self.assertTrue(kwargs["read_only"])
        self.assertEqual(self.root, kwargs["project_root"])
        self.assertFalse((self.root / "issue-0").exists())

    def test_project_discussion_uses_role_model_and_reasoning(self):
        routing = default_value("codex")
        routing["routes"]["project_discussion"] = "gpt-project"
        routing["reasoning"]["project_discussion"] = "high"
        self.service.model_routing = ModelRouting("codex", routing["routes"], routing["reasoning"])
        self.send("/context dev")
        self.send("Explain project")
        options = self.agent.run.call_args.kwargs
        self.assertEqual("gpt-project", options["model"])
        self.assertEqual("high", options["reasoning"])

    def test_project_core_switch_controls_all_issue_turns(self):
        from ai_evo_skills.conversation_store import IssueConversationStore, project_ai_selection
        (self.root / "issue-42").mkdir()
        first = IssueConversationStore(self.root, 42)
        issue_channel = ChannelRef("cli", "issue-42")
        first.set_ai_adapter(issue_channel, "codex")  # Old channel selection is ignored by core routing.
        self.send("/context dev")
        self.send("First question")
        self.assertIn("claude", self.send("/switch-ai-core claude").text)
        self.assertEqual("claude", project_ai_selection(self.root, "codex")[0])
        issue_message = InboundMessage(issue_channel, "issue-check", "alice@example.org", "/status",
                                       "2026-12-02T12:00:00+00:00")
        self.assertEqual("claude", self.service._ai_selection(first, issue_message)[0])
        self.send("Second question")
        self.assertEqual("claude", self.agent.run.call_args.args[2])
        self.assertIn("First question", json.dumps(self.agent.run.call_args.args[3]["conversation_context"]))
        self.assertIn("AI: claude", self.send("/status").text)
        self.send("/switch-ai-core codex")
        self.assertEqual("codex", self.service._ai_selection(first, issue_message)[0])

    def test_project_core_and_catalog_ai_switches_are_independent(self):
        from ai_evo_skills.conversation_store import project_ai_selection, IssueConversationStore

        (self.root / "issue-42").mkdir()
        issue = IssueConversationStore(self.root, 42)
        channel = ChannelRef("cli", "issue-42")
        self.assertIn("claude", self.send("/switch-ai-catalog claude").text)
        self.assertEqual("codex", project_ai_selection(self.root, "codex")[0])
        catalog, revision = project_ai_selection(self.root, "codex", kind="catalog")
        self.assertEqual("claude", issue.ai_adapter(channel, catalog, revision=revision, kind="catalog"))
        issue.set_ai_adapter(channel, "codex", revision=revision, kind="catalog")
        self.assertEqual("codex", issue.ai_adapter(channel, catalog, revision=revision, kind="catalog"))
        self.send("/switch-ai-catalog codex")
        catalog, revision = project_ai_selection(self.root, "codex", kind="catalog")
        self.assertEqual("codex", issue.ai_adapter(channel, catalog, revision=revision, kind="catalog"))
        self.send("/switch-ai-catalog claude")
        catalog, revision = project_ai_selection(self.root, "codex", kind="catalog")
        self.assertEqual("claude", issue.ai_adapter(channel, catalog, revision=revision, kind="catalog"))
        self.send("/switch-ai-core claude")
        self.send("/switch-ai-core codex")
        self.assertEqual("codex", project_ai_selection(self.root, "codex")[0])
        self.assertEqual("claude", project_ai_selection(self.root, "codex", kind="catalog")[0])
        self.send("/context dev")
        self.send("Explain project")
        self.assertEqual("codex", self.agent.run.call_args.args[2])

    def test_switch_commands_without_argument_report_current_choice_and_help_paths(self):
        for kind in ("core", "catalog"):
            path = self.root / "conversations" / f"ai-adapter-{kind}.json"
            self.assertIn(f"Current project default {kind} AI: codex",
                          self.send(f"/switch-ai-{kind}").text)
            self.assertFalse(path.exists())
            help_text = self.send(f"/switch-ai-{kind} --help").text
            self.assertIn(".ai-evo-work/conversations/config.json", help_text)
            self.assertIn(f".ai-evo-work/conversations/ai-adapter-{kind}.json", help_text)
        self.assertIn(".ai-evo-work/issue-<number>/conversations/catalog-ai.json",
                      self.send("/switch-ai-catalog --help").text)
        self.assertNotIn("ai-adapters-core.json", self.send("/switch-ai-core --help").text)
        self.send("/switch-ai-core claude")
        self.assertIn("claude", self.send("/switch-ai-core").text)
        self.assertEqual("claude", json.loads((self.root / "conversations/ai-adapter-core.json").read_text())["adapter"])

    def test_legacy_ai_selection_remains_default_for_both_kinds(self):
        from ai_evo_skills.conversation_store import project_ai_selection, IssueConversationStore

        directory = self.root / "conversations"
        directory.mkdir(mode=0o700)
        (directory / "ai-adapter.json").write_text(json.dumps({
            "schema_version": 1, "adapter": "claude", "revision": "a" * 32}))
        (directory / "ai-adapter.json").chmod(0o600)
        (self.root / "issue-42").mkdir()
        issue = IssueConversationStore(self.root, 42)
        channel = ChannelRef("cli", "issue-42")
        legacy = issue.state_dir / "ai-adapters.json"
        legacy.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        legacy.write_text(json.dumps({"schema_version": 1, "channels": {
            issue._language_key(channel): {"adapter": "codex", "revision": "a" * 32}}}))
        legacy.chmod(0o600)
        for kind in ("core", "catalog"):
            selected, revision = project_ai_selection(self.root, "codex", kind=kind)
            self.assertEqual(("claude", "a" * 32), (selected, revision))
            self.assertEqual("codex", issue.ai_adapter(channel, selected, revision=revision, kind=kind))
        self.send("/switch-ai-core codex")
        self.assertEqual("claude", project_ai_selection(self.root, "codex", kind="catalog")[0])
        self.assertEqual("codex", issue.ai_adapter(channel, "claude", revision="a" * 32,
                                                    kind="catalog"))

    def test_assigned_issue_list_needs_no_checkout_and_uses_mapped_login(self):
        self.assertIn("/issues", self.send("/issues --help").text)
        with patch("ai_evo_skills.project_conversation.subprocess.run") as run:
            run.return_value = SimpleNamespace(returncode=0, stdout=(
                '[{"number":12,"title":"Fix login","url":"https://github.com/acme/repo/issues/12"}]'))
            reply = self.send("elenca le issue github aperte a me assegnate")
            self.assertEqual("command_result", reply.kind)
            self.assertIn("#12 Fix login", reply.text)
            self.assertIn("Issue aperte assegnate", reply.text)
            command = run.call_args.args[0]
            self.assertEqual("acme/repo", command[command.index("--repo") + 1])
            self.assertEqual("alice-gh", command[command.index("--assignee") + 1])
            self.assertEqual("open", command[command.index("--state") + 1])
            self.assertNotIn("GH_REPO", run.call_args.kwargs["env"])
            run.return_value = SimpleNamespace(returncode=0, stdout="[]")
            self.assertIn("No open issues", self.send("/issues").text)
        self.contexts.candidates.assert_not_called()
        self.agent.run.assert_not_called()

    def test_overview_shows_saved_state_progress_and_live_pid_without_context(self):
        write_progression(self.root, with_macro_areas=True)
        from ai_evo_skills.process_tree import _birth
        from ai_evo_skills.discord_channel import discord_command_text

        issue = self.root / "issue-42"
        run = issue / "supervisor/runs/run-001"
        run.mkdir(parents=True)
        (issue / "issue-metadata.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "repository": "acme/repo"}))
        (issue / "supervisor/state.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "current_assignment": "run-001",
            "status": "active", "profile": "supervised-draft-prs"}))
        (run / "assignment.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "assignment_id": "run-001",
            "status": "active", "profile": "supervised-draft-prs"}))
        (run / "run.json").write_text(json.dumps({
            "schema_version": 1, "assignment_id": "run-001", "status": "active"}))
        attempt = issue / "attempt-01/02-analyze-attempt-01"
        attempt.mkdir(parents=True)
        (attempt / "session.json").write_text(json.dumps({
            "schema_version": 1, "session_name": "issue-42/attempt-01/02-analyze-attempt-01",
            "status": "completed", "entries": [{"complete": True, "outcome": "succeeded"}]}))
        control = issue / "conversations/control.json"
        control.parent.mkdir()
        control.write_text(json.dumps({"issue": 42, "active_work": {
            "pid": os.getpid(), "start_ticks": int(_birth(os.getpid()))}}))
        reply = self.send("/overview")
        self.assertIn("🟡 #42 · active (run-001) · 14% · design · active (PID", reply.text)
        with patch("ai_evo_skills.project_conversation.current_plan_validation", return_value={
                "issue": 42, "attempt": 1, "validation": {"status": "approved"}}):
            self.assertIn("🟡 #42 · active (run-001) · 15%", self.send("/overview").text)
        self.agent.run.assert_not_called()
        control.write_text(json.dumps({"issue": 42, "active_work": {
            "pid": 99999999, "start_ticks": 1}}))
        self.assertIn("PID not active", self.send("/overview").text)
        self.assertEqual("/overview", discord_command_text("!overview"))
        self.assertIn("/overview", self.send("/overview --help").text)
        other = self.root / "issue-43"
        other.mkdir()
        (other / "issue-metadata.json").write_text(json.dumps({
            "schema_version": 1, "issue": 43, "repository": "other/repo"}))
        self.assertNotIn("#43", self.send("/overview").text)
        local = self.root / "issue-44"
        local.mkdir()
        (local / "issue-metadata.json").write_text(json.dumps({
            "schema_version": 1, "issue": 44, "repository": "acme/repo"}))
        self.assertIn("⚪ #44 · no run · — · no PID recorded", self.send("/overview").text)
        self.send("/language it")
        self.assertIn("🟡 #42 · attivo (run-001) · 14% · progettazione · PID non attivo", self.send("/overview").text)

    def test_overview_colors_other_saved_states_and_inconsistent_records(self):
        write_progression(self.root)
        for issue_number, status in ((1, "released"), (2, "completed"), (3, "interrupted")):
            issue = self.root / f"issue-{issue_number}"
            run = issue / "supervisor/runs/run-001"
            run.mkdir(parents=True)
            (issue / "issue-metadata.json").write_text(json.dumps({
                "schema_version": 1, "issue": issue_number, "repository": "acme/repo"}))
            (issue / "supervisor/state.json").write_text(json.dumps({
                "schema_version": 1, "issue": issue_number, "current_assignment": "run-001",
                "status": status}))
            (run / "assignment.json").write_text(json.dumps({
                "schema_version": 1, "issue": issue_number, "assignment_id": "run-001",
                "status": status}))
            (run / "run.json").write_text(json.dumps({
                "schema_version": 1, "assignment_id": "run-001", "status": status}))
        inconsistent = self.root / "issue-4"
        (inconsistent / "supervisor").mkdir(parents=True)
        (inconsistent / "issue-metadata.json").write_text(json.dumps({
            "schema_version": 1, "issue": 4, "repository": "acme/repo"}))
        (inconsistent / "supervisor/state.json").write_text(json.dumps({
            "schema_version": 1, "issue": 4, "current_assignment": "run-001",
            "status": "active"}))

        overview = self.send("/overview").text
        self.assertIn("🟣 #1 · paused (run-001)", overview)
        self.assertIn("🟢 #2 · completed (run-001)", overview)
        self.assertIn("🔴 #3 · interrupted (run-001)", overview)
        self.assertIn("🔴 #4 · inconsistent records", overview)

    def test_overview_shows_submitted_workflow_after_released_run(self):
        write_progression(self.root)
        issue = self.root / "issue-42"
        run = issue / "supervisor/runs/run-007"
        run.mkdir(parents=True)
        (issue / "issue-metadata.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "repository": "acme/repo"}))
        state_path = issue / "supervisor/state.json"
        state = {"schema_version": 1, "issue": 42, "current_assignment": "run-007",
                 "status": "released", "profile": "supervised-draft-prs",
                 "updated_at": "2026-12-08T12:01:38Z"}
        state_path.write_text(json.dumps(state))
        (run / "assignment.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "assignment_id": "run-007",
            "status": "released", "profile": "supervised-draft-prs"}))
        (run / "run.json").write_text(json.dumps({
            "schema_version": 1, "assignment_id": "run-007", "status": "released"}))
        attempt = issue / "attempt-01"
        for stage, name in ((2, "analyze"), (3, "breakdown"), (4, "implement"),
                            (5, "review"), (7, "push"), (8, "submit")):
            directory = attempt / f"{stage:02d}-{name}-attempt-01"
            directory.mkdir(parents=True)
            session_name = f"issue-42/attempt-01/{directory.name}"
            entries = [{"complete": True, "outcome": "succeeded"}]
            if stage == 8:
                output = json.dumps({"status": "submitted", "pull_requests": [
                    {"number": 12956, "draft": True, "verified": True}]})
                filename = "001-submit.json"
                entries[0].update(file=filename, output_sha256=hashlib.sha256(output.encode()).hexdigest())
                (directory / filename).write_text(json.dumps({
                    "schema_version": 1, "complete": True, "outcome": "succeeded", "output": output}))
            (directory / "session.json").write_text(json.dumps({
                "schema_version": 1, "session_name": session_name, "status": "completed",
                "updated_at": "2026-12-08T16:33:23Z", "entries": entries}))
            if stage == 3:
                (directory / "issue-42-breakdown.json").write_text(json.dumps({
                    "schema_version": 1, "mode": "single"}))

        overview = self.send("/overview").text
        self.assertIn("🟢 #42 · workflow completed (run-007 released) · 100%", overview)
        state["updated_at"] = "2026-12-09T00:00:00Z"
        state_path.write_text(json.dumps(state))
        self.assertIn("🟣 #42 · paused (run-007) · 100%", self.send("/overview").text)

    def test_assigned_issue_list_reports_remote_failure(self):
        with patch("ai_evo_skills.project_conversation.subprocess.run") as run:
            run.return_value = SimpleNamespace(returncode=1, stdout="", stderr="private diagnostic")
            reply = self.send("/issues")
        self.assertEqual("error", reply.kind)
        self.assertNotIn("private diagnostic", reply.text)

    def test_assigned_issues_filter_title_and_milestone_with_all_tags(self):
        issues = [
            {"number": 12, "title": "Parser login", "url": "https://github.com/acme/repo/issues/12",
             "milestone": {"title": "December Release"}},
            {"number": 13, "title": "Parser cache", "url": "https://github.com/acme/repo/issues/13",
             "milestone": None},
            {"number": 14, "title": "Login", "url": "https://github.com/acme/repo/issues/14",
             "milestone": {"title": "December Release"}},
        ]
        with patch("ai_evo_skills.project_conversation.subprocess.run") as run:
            run.return_value = SimpleNamespace(returncode=0, stdout=json.dumps(issues))
            reply = self.send('/issues PARSER "december release"').text
            self.assertIn("#12 Parser login", reply)
            self.assertIn("milestone: December Release", reply)
            self.assertNotIn("#13", reply)
            self.assertNotIn("#14", reply)
            self.assertIn("milestone", run.call_args.args[0][-1])
            comma_reply = self.send("/issues parser,cache").text
            self.assertIn("#13 Parser cache", comma_reply)
            self.assertNotIn("#12", comma_reply)
            milestone_reply = self.send("/issues release").text
            self.assertIn("#12", milestone_reply)
            self.assertIn("#14", milestone_reply)
            self.assertNotIn("#13", milestone_reply)
            self.assertIn("No open issues", self.send("/issues missing").text)
            self.assertEqual("error", self.send('/issues "unterminated').kind)

    def test_discord_issues_command_needs_no_context(self):
        from dataclasses import replace
        from ai_evo_skills.discord_channel import discord_command_text

        self.service.config = replace(self.service.config, project_thread_id="123")
        message = InboundMessage(ChannelRef("discord", "123"), "discord-issues", "user-1",
                                 discord_command_text("!issues"), "2026-12-02T12:00:00+00:00")
        with patch("ai_evo_skills.project_conversation.subprocess.run") as run:
            run.return_value = SimpleNamespace(returncode=0, stdout="[]")
            reply = self.service.handle(ProjectBinding("discord", "123"), message)[0]
        self.assertEqual("command_result", reply.kind)
        self.assertIn("No open issues", reply.text)
        self.contexts.candidates.assert_not_called()

    def test_usage_command_needs_no_checkout_or_ai_turn(self):
        from ai_evo_skills.discord_channel import discord_command_text

        self.assertEqual("/usage", discord_command_text("!usage"))
        with patch("ai_evo_skills.project_conversation.usage_status",
                   return_value="Codex: 77% usage remaining") as usage:
            reply = self.send("/usage")
        self.assertEqual("command_result", reply.kind)
        self.assertEqual("Codex: 77% usage remaining", reply.text)
        usage.assert_called_once_with("codex", italian=False)
        self.assertIn("/usage", self.send("/usage --help").text)
        self.agent.run.assert_not_called()
        self.contexts.candidates.assert_not_called()

    def test_discord_issues_with_tags_is_normalized_and_needs_no_context(self):
        from dataclasses import replace
        from ai_evo_skills.discord_channel import discord_command_text

        self.service.config = replace(self.service.config, project_thread_id="123")
        message = InboundMessage(ChannelRef("discord", "123"), "discord-filter", "user-1",
                                 discord_command_text('!issues parser "December Release"'),
                                 "2026-12-02T12:00:00+00:00")
        self.assertEqual('/issues parser "December Release"', message.text)
        with patch("ai_evo_skills.project_conversation.subprocess.run") as run:
            run.return_value = SimpleNamespace(returncode=0, stdout=(
                '[{"number":12,"title":"Parser login","url":"https://github.com/acme/repo/issues/12",'
                '"milestone":{"title":"December Release"}}]'))
            self.assertIn("#12 Parser login", self.service.handle(
                ProjectBinding("discord", "123"), message)[0].text)
        self.contexts.candidates.assert_not_called()

    def test_discord_issues_acknowledged_before_lookup(self):
        from dataclasses import replace
        from ai_evo_skills.discord_gateway import DiscordGatewayBridge

        self.service.config = replace(self.service.config, project_thread_id="123")
        bridge = DiscordGatewayBridge(self.root, "456", "789", Mock(), self.service)
        bridge.bot_user_id = "999"
        raw = {"id": "1000", "channel_id": "123", "guild_id": "789",
               "author": {"id": "111", "bot": False}, "content": "!issues",
               "timestamp": "2026-12-02T12:00:00+00:00", "attachments": []}
        acknowledgement = bridge.project_issues_acknowledgement(raw)
        self.assertIsNotNone(acknowledgement)
        self.assertIn("Request received", acknowledgement.text)
        self.assertEqual(acknowledgement.idempotency_key,
                         bridge.project_issues_acknowledgement(raw).idempotency_key)
        self.assertIsNotNone(bridge.project_issues_acknowledgement(
            {**raw, "content": "!issues parser release"}))
        self.assertIsNone(bridge.project_issues_acknowledgement({**raw, "channel_id": "456"}))
        self.identity.resolve.side_effect = ConversationError("denied")
        self.assertIsNone(bridge.project_issues_acknowledgement(raw))
        self.agent.run.assert_not_called()

    def test_workflow_commands_blocked_and_changed_checkout_rejected(self):
        self.send("/context dev")
        for command in ("/run", "/approve abc", "/some-catalog-skill", "/take"):
            self.assertEqual("error", self.send(command).kind)
        self.assertIn("not configured", self.send("/new-issue").text)
        self.contexts.candidates.return_value = []
        self.assertEqual("error", self.send("Explain project").kind)
        self.agent.run.assert_not_called()

    def test_command_help_available_without_context_or_workflow(self):
        from dataclasses import replace
        from ai_evo_skills.discord_channel import discord_command_text

        self.service.config = replace(self.service.config, project_thread_id="123")
        channel = ChannelRef("discord", "123")
        for index, content in enumerate(("!run --help", "!autopilot enable --help", "!approve --help",
                                         "!new-issue --help", "!issue --help", "!import-issue --help")):
            message = InboundMessage(channel, f"help-{index}", "user-1",
                                     discord_command_text(content), "2026-12-02T12:00:00+00:00")
            reply = self.service.handle(ProjectBinding("discord", "123"), message)[0]
            self.assertEqual("command_result", reply.kind)
            self.assertIn(content.split()[0], reply.text)
        self.assertIn("/run", self.send("/run --help").text)
        self.assertEqual("error", self.send("/unknown-command --help").kind)
        self.assertEqual("error", self.send("/run").kind)
        self.contexts.candidates.assert_not_called()
        self.agent.run.assert_not_called()

    def test_discord_project_help_omits_unmapped_creation_and_describes_import(self):
        from dataclasses import replace
        from ai_evo_skills.discord_channel import discord_command_text

        self.service.config = replace(self.service.config, project_thread_id="123")
        channel = ChannelRef("discord", "123")

        def send(number, content):
            message = InboundMessage(channel, str(number), "user-1",
                                     discord_command_text(content), "2026-12-02T12:00:00+00:00")
            return self.service.handle(ProjectBinding("discord", "123"), message)[0].text

        help_text = send(1, "!help")
        self.assertIn("!issues [tag ...] — Filter assigned issues", help_text)
        self.assertIn("!switch-ai-core [codex|claude] — Switch conversation and supervisor AI", help_text)
        self.assertIn("switch conversation and supervisor AI", send(6, "!switch-ai-core --help"))
        self.assertNotIn("!new-issue —", help_text)
        self.assertIn("!issue <number> — Show GitHub issue details", help_text)
        self.assertIn("!import-issue <number> — Import an existing issue", help_text)
        self.assertIn("!import-issue <number>", send(4, "!import-issue --help"))
        send(2, "!language it")
        italian = send(3, "!help")
        self.assertNotIn("!new-issue —", italian)
        self.assertIn("!issue <numero> — Mostra i dettagli", italian)
        self.assertIn("!import-issue <numero> — Importa una issue", italian)
        self.assertIn("!issues [tag ...] — Filtra le issue", italian)
        self.assertIn("!switch-ai-catalog [codex|claude] — Cambia IA predefinita", italian)
        self.assertIn("cambia l'IA predefinita", send(7, "!switch-ai-catalog --help"))
        self.assertIn("!import-issue <numero>", send(5, "!import-issue --help"))
        self.contexts.candidates.assert_not_called()
        self.agent.run.assert_not_called()

    def test_issue_toolbar_buttons_render_and_route(self):
        from ai_evo_skills.discord_channel import ISSUE_TOOLBAR_CATEGORIES, ISSUE_TOOLBAR_COMMANDS, ISSUE_TOOLBAR_NAVIGATION, DiscordConversationSink
        from ai_evo_skills.discord_gateway import _decision_interaction_raw
        from ai_evo_skills.conversation_models import OutboundMessage
        self.assertIn("!switch-ai-catalog", ISSUE_TOOLBAR_COMMANDS)
        self.assertIn("!refine", ISSUE_TOOLBAR_COMMANDS)
        self.assertNotIn("!switch-ai-catalog codex", ISSUE_TOOLBAR_COMMANDS)
        self.assertNotIn("!switch-ai-catalog claude", ISSUE_TOOLBAR_COMMANDS)
        self.assertNotIn("!queue", ISSUE_TOOLBAR_COMMANDS)
        self.assertEqual(27, len(ISSUE_TOOLBAR_COMMANDS))
        self.assertFalse(any(command.startswith("!switch-ai-core") for command in ISSUE_TOOLBAR_COMMANDS))
        client = Mock()
        client.find_message.return_value = None
        client.send_message.return_value = "500"
        actions = tuple({"label": command, "command": command, "style": 2}
                        for command in ISSUE_TOOLBAR_CATEGORIES['execution'][2])
        reply = OutboundMessage(ChannelRef("discord", "123"), "command_result",
                                "Choose a command", "toolbar", "toolbar", actions=actions)
        DiscordConversationSink(client).send(reply)
        rows = client.send_message.call_args.kwargs["components"]
        self.assertEqual(len(actions), sum(len(row["components"]) for row in rows))
        for command in (*ISSUE_TOOLBAR_COMMANDS, *ISSUE_TOOLBAR_NAVIGATION):
            interaction = SimpleNamespace(
                data={"custom_id": "ai-evo:command:" + command},
                message=SimpleNamespace(author=SimpleNamespace(id=999)),
                channel=SimpleNamespace(id=123, parent_id=456), guild=SimpleNamespace(id=789),
                id=600, user=SimpleNamespace(id=111, bot=False),
                created_at=SimpleNamespace(isoformat=lambda: "2026-12-02T12:00:00+00:00"))
            raw = _decision_interaction_raw(interaction, parent_id="456",
                                            bot_user_id="999", project_thread_id="124")
            self.assertEqual(command, raw["content"])
        interaction.data = {"custom_id": "ai-evo:command:!toolbar 2"}
        self.assertIsNone(_decision_interaction_raw(interaction, parent_id="456",
                                                    bot_user_id="999", project_thread_id="124"))

    def test_investigation_resolution_buttons_route_only_in_issue_thread(self):
        from ai_evo_skills.discord_channel import DiscordConversationSink
        from ai_evo_skills.discord_gateway import _decision_interaction_raw
        from ai_evo_skills.conversation_models import OutboundMessage
        token = 'a' * 24
        actions = ({'label': 'Confirm correction', 'command': f'!resolve-error {token} yes', 'style': 3},
                   {'label': 'Cancel', 'command': f'!resolve-error {token} no', 'style': 2})
        client = Mock(); client.find_message.return_value = None; client.send_message.return_value = '500'
        DiscordConversationSink(client).send(OutboundMessage(ChannelRef('discord', '123'),
            'approval_request', 'Exact correction', 'resolution', 'resolution', actions=actions))
        rows = client.send_message.call_args.kwargs['components']
        self.assertEqual([3, 2], [button['style'] for row in rows for button in row['components']])
        interaction = SimpleNamespace(data={'custom_id': 'ai-evo:command:' + actions[0]['command']},
            message=SimpleNamespace(author=SimpleNamespace(id=999)),
            channel=SimpleNamespace(id=123, parent_id=456), guild=SimpleNamespace(id=789),
            id=600, user=SimpleNamespace(id=111, bot=False),
            created_at=SimpleNamespace(isoformat=lambda: '2026-12-17T12:00:00+00:00'))
        self.assertEqual(actions[0]['command'], _decision_interaction_raw(
            interaction, parent_id='456', bot_user_id='999', project_thread_id='124')['content'])
        self.assertIsNone(_decision_interaction_raw(
            interaction, parent_id='456', bot_user_id='999', project_thread_id='123'))

    def test_digest_bound_creation_buttons_route_in_parent_and_project_only(self):
        from ai_evo_skills.discord_channel import DiscordConversationSink,discord_command_text
        from ai_evo_skills.discord_gateway import _decision_interaction_raw
        from ai_evo_skills.conversation_models import OutboundMessage
        digest='a'*64
        client=Mock();client.find_message.return_value=None;client.send_message.return_value='500'
        for stage,style in (('draft',1),('create',3)):
            command=f'!confirm-{stage} {digest}'
            self.assertLessEqual(len('ai-evo:command:'+command),100)
            reply=OutboundMessage(ChannelRef('discord','456'),'input_request',
                'Confirm exact draft',f'creation-{stage}',f'creation-{stage}',
                actions=({'label':'Confirm','command':command,'style':style},))
            DiscordConversationSink(client).send(reply)
            button=client.send_message.call_args.kwargs['components'][0]['components'][0]
            self.assertEqual(style,button['style'])
            self.assertEqual('/'+command[1:],discord_command_text(command))
            for channel_id,parent in (('456',None),('123','456')):
                interaction=SimpleNamespace(data={'custom_id':'ai-evo:command:'+command},
                    message=SimpleNamespace(author=SimpleNamespace(id=999)),
                    channel=SimpleNamespace(id=channel_id,parent_id=parent),
                    guild=SimpleNamespace(id=789),id=600,
                    user=SimpleNamespace(id=111,bot=False),
                    created_at=SimpleNamespace(isoformat=lambda:'2026-12-21T12:00:00+00:00'))
                self.assertEqual(command,_decision_interaction_raw(interaction,
                    parent_id='456',bot_user_id='999',project_thread_id='123')['content'])
            interaction.channel.id='124'
            self.assertIsNone(_decision_interaction_raw(interaction,
                parent_id='456',bot_user_id='999',project_thread_id='123'))

    def test_project_toolbar_buttons_route_only_in_project_thread_and_replay(self):
        from dataclasses import replace
        from unittest.mock import AsyncMock
        from ai_evo_skills.discord_channel import DiscordConversationSink, discord_command_text
        from ai_evo_skills.discord_gateway import DiscordGatewayBridge, _decision_interaction_raw

        self.service.config = replace(self.service.config, project_thread_id="123")
        channel = ChannelRef("discord", "123")
        message = InboundMessage(channel, "toolbar-1", "user-1", discord_command_text("!toolbar"),
                                 "2026-12-02T12:00:00+00:00")
        binding = ProjectBinding("discord", "123")
        reply = self.service.handle(binding, message)[0]
        self.assertEqual("command_result", reply.kind)
        self.assertEqual(16, len(reply.actions))
        self.assertEqual("!issues", reply.actions[0]["command"])
        self.assertIn("!usage", [action["command"] for action in reply.actions])
        self.assertIn({"label": "!switch-ai-core", "command": "!switch-ai-core"}, reply.actions)
        self.assertIn({"label": "!switch-ai-catalog", "command": "!switch-ai-catalog"}, reply.actions)
        self.assertTrue(all(action["label"] == action["command"] for action in reply.actions))
        self.assertIn({"label": "!switch-ai-core codex", "command": "!switch-ai-core codex"}, reply.actions)
        self.assertIn("!issue <number>", reply.text)
        self.assertEqual(reply.actions, self.service.handle(binding, message)[0].actions)
        switched = self.service.handle(binding, InboundMessage(
            channel, "switch-1", "user-1", "/switch-ai claude",
            "2026-12-02T12:00:01+00:00"))[0]
        self.assertIn({"label": "!switch-ai-core claude", "command": "!switch-ai-core claude"}, switched.actions)
        self.assertIn("AI: claude", self.send("/status").text)
        updated = self.service.handle(binding, InboundMessage(
            channel, "toolbar-2", "user-1", "/toolbar",
            "2026-12-02T12:00:02+00:00"))[0]
        self.assertIn({"label": "!switch-ai-core claude", "command": "!switch-ai-core claude"}, updated.actions)

        client = Mock()
        client.find_message.return_value = None
        client.send_message.return_value = "500"
        DiscordConversationSink(client).send(reply)
        rows = client.send_message.call_args.kwargs["components"]
        self.assertEqual([5, 5, 5, 1], [len(row["components"]) for row in rows])
        self.assertEqual("ai-evo:command:!issues", rows[0]["components"][0]["custom_id"])

        interaction = SimpleNamespace(
            data={"custom_id": "ai-evo:command:!issues"},
            message=SimpleNamespace(author=SimpleNamespace(id=999)),
            channel=SimpleNamespace(id=123, parent_id=456), guild=SimpleNamespace(id=789),
            id=600, user=SimpleNamespace(id=111, bot=False),
            created_at=SimpleNamespace(isoformat=lambda: "2026-12-02T12:00:00+00:00"),
            response=SimpleNamespace(send_message=AsyncMock()))
        self.assertIsNone(_decision_interaction_raw(
            interaction, parent_id="456", bot_user_id="999", project_thread_id="124"))
        for command in ("!switch-ai-core", "!switch-ai-catalog"):
            interaction.data = {"custom_id": "ai-evo:command:" + command}
            self.assertEqual(command, _decision_interaction_raw(
                interaction, parent_id="456", bot_user_id="999",
                project_thread_id="123")["content"])
        interaction.data = {"custom_id": "ai-evo:command:!issues"}
        bridge = DiscordGatewayBridge(self.root, "456", "789", Mock(), self.service)
        bridge.bot_user_id = "999"
        bridge._enqueue = AsyncMock()
        asyncio.run(bridge.handle_decision_interaction(interaction))
        self.assertIn("Comando ricevuto: `!issues`", interaction.response.send_message.call_args.args[0])
        self.assertEqual("!issues", bridge._enqueue.call_args.args[0]["content"])
        self.agent.run.assert_not_called()

    def test_skill_catalog_is_available_without_context_but_execution_is_blocked(self):
        from dataclasses import replace
        from ai_evo_skills.discord_channel import discord_command_text

        recipe = self.root / ".ai-evo-prj/skills/catalog/recipes/demo-recipe-resume-work"
        recipe.mkdir(parents=True)
        (recipe / "SKILL.md").write_text(
            "---\nname: demo-recipe-resume-work\ndescription: Example\n"
            "metadata: { ai-evo-kind: recipe, ai-evo-version: '1.0' }\n---\n")
        (recipe / "recipe.yaml").write_text(
            "version: '1.0'\nname: demo-recipe-resume-work\n"
            "inputs:\n  issue: {required: true, description: Issue to resume.}\n")
        command = self.root / ".ai-evo-prj/skills/catalog/commands/demo-cmd-inspect"
        command.mkdir(parents=True)
        (command / "SKILL.md").write_text(
            "---\nname: demo-cmd-inspect\ndescription: Inspect the target.\n"
            "metadata: { ai-evo-kind: command, ai-evo-version: '1.0' }\n---\n"
            "```yaml ai-evo-interface\ninputs:\n"
            "  target: {default: current, description: Target to inspect.}\n```\n")
        self.assertIn("/skill recipe", self.send("/help").text)
        self.assertIn("/skill recipe", self.send("/skill").text)
        self.assertIn("demo-recipe-resume-work", self.send("/skill recipe").text)
        self.assertIn("demo-recipe-resume-work", self.send("/skill recipe RESUME").text)
        skill_help = self.send("/demo-recipe-resume-work --help")
        self.assertEqual("command_result", skill_help.kind)
        self.assertIn("/demo-recipe-resume-work", skill_help.text)
        self.assertIn("issue", skill_help.text)
        self.service.config = replace(self.service.config, project_thread_id="123")
        discord_message = InboundMessage(ChannelRef("discord", "123"), "discord-1", "user-1",
                                         discord_command_text("!skill recipe"),
                                         "2026-12-02T12:00:00+00:00")
        discord_reply = self.service.handle(ProjectBinding("discord", "123"), discord_message)[0]
        self.assertEqual("command_result", discord_reply.kind)
        self.assertIn("demo-recipe-resume-work", discord_reply.text)
        self.assertIn("!<name>", discord_reply.text)
        help_message = InboundMessage(ChannelRef("discord", "123"), "discord-help", "user-1",
                                      discord_command_text("!demo-recipe-resume-work --help"),
                                      "2026-12-02T12:00:00+00:00")
        help_reply = self.service.handle(ProjectBinding("discord", "123"), help_message)[0]
        self.assertEqual("command_result", help_reply.kind)
        self.assertIn("**!demo-recipe-resume-work**", help_reply.text)
        self.assertIn("`issue` — obbligatorio", help_reply.text)
        self.assertIn('Uso: `!demo-recipe-resume-work issue="<issue>"`', help_reply.text)
        from ai_evo_skills.discord_channel import render_parts
        self.assertIn("🔵 **!demo-recipe-resume-work**", render_parts(help_reply)[0][0])
        command_message = InboundMessage(ChannelRef("discord", "123"), "discord-command-help", "user-1",
                                         discord_command_text("!demo-cmd-inspect --help"),
                                         "2026-12-02T12:00:00+00:00")
        command_reply = self.service.handle(ProjectBinding("discord", "123"), command_message)[0]
        self.assertEqual("command_result", command_reply.kind)
        self.assertIn("**!demo-cmd-inspect**", command_reply.text)
        self.assertIn("`target` — default: 'current': Target to inspect.", command_reply.text)
        self.assertEqual("error", self.send("/demo-recipe-resume-work").kind)
        self.assertEqual("error", self.send("/skill recipe two words").kind)
        self.agent.run.assert_not_called()

    def test_identity_required_and_history_persistent(self):
        self.send("/language it")
        self.assertEqual("it", ProjectConversationStore(self.root).language(ChannelRef("cli", "issue-project")))
        self.identity.resolve.side_effect = ConversationError("denied")
        with self.assertRaises(ConversationError):
            self.send("/status")
        self.agent.run.assert_not_called()

    def test_partial_configuration_rejected(self):
        with self.assertRaises(ConversationError):
            ConversationConfig("test-chat", "test-supervisor", "codex", project_chat_command="test-project")

    def test_discord_routes_only_configured_thread(self):
        from ai_evo_skills.discord_gateway import DiscordGatewayBridge
        from dataclasses import replace
        self.service.config = replace(self.service.config, project_thread_id="123")
        rest, sink = Mock(), Mock()
        rest.get_thread.return_value = {"parent_id": "456", "archived": False, "locked": False}
        bridge = DiscordGatewayBridge(self.root, "456", "789", rest, self.service)
        bridge.sink = sink
        bridge.bot_user_id = "999"
        raw = {"id": "1000", "channel_id": "123", "guild_id": "789"}
        message = InboundMessage(ChannelRef("discord", "123", "789", "456"), "1000", "111",
                                 "/status", "2026-12-02T12:00:00+00:00")
        with patch("ai_evo_skills.discord_gateway.normalize_discord_message", return_value=message):
            bridge.process_raw(raw)
        self.assertIn("issue-project", sink.send.call_args.args[0].text)
        self.assertEqual("1000", ProjectConversationStore(self.root).inbound_cursor("discord", "123"))
        sink.reset_mock()
        rest.get_thread.return_value["locked"] = True
        bridge.process_raw(raw)
        sink.send.assert_not_called()

    def test_usage_exhaustion_notifies_project_thread_in_its_language(self):
        from dataclasses import replace
        from ai_evo_skills.discord_gateway import DiscordGatewayBridge

        self.service.config = replace(self.service.config, project_thread_id="123")
        bridge = DiscordGatewayBridge(self.root, "456", "789", Mock(), self.service)
        bridge.sink = Mock()
        channel = ChannelRef("discord", "123", "789", "456")
        ProjectConversationStore(self.root).set_language(channel, "it")
        bridge._notify_usage_exhausted("codex", "turn-1")
        notice = bridge.sink.send.call_args.args[0]
        self.assertEqual("123", notice.channel.conversation_id)
        self.assertEqual("error", notice.kind)
        self.assertIn("Limite d'uso", notice.text)
        self.assertEqual("ai-usage-exhausted:codex:turn-1", notice.idempotency_key)

    def test_project_commands_run_while_numbered_issue_worker_is_busy(self):
        from dataclasses import replace
        from ai_evo_skills.discord_gateway import DiscordGatewayBridge

        self.service.config = replace(self.service.config, project_thread_id="123")
        bridge = DiscordGatewayBridge(self.root, "456", "789", Mock(), self.service)
        processed = []
        bridge.process_raw = processed.append
        issue_started = asyncio.Event()
        release_issue = asyncio.Event()

        async def run():
            issue_worker = asyncio.create_task(bridge._worker())
            project_worker = asyncio.create_task(bridge._worker(bridge.project_queue))
            try:
                await bridge._enqueue({"channel_id": "numbered-issue"})
                await asyncio.wait_for(issue_started.wait(), 1)
                commands = ("!issues parser", "!context dev", "!skill recipe", "!skill cmd",
                            "!language it", "!status", "!help", "!new-issue",
                            "!issue 12908", "!import-issue 12908")
                for command in commands:
                    await bridge._enqueue({"channel_id": "123", "content": command})
                await asyncio.wait_for(bridge.project_queue.join(), 1)
                self.assertEqual(list(commands), [item["content"] for item in processed])
                self.assertFalse(release_issue.is_set())
            finally:
                release_issue.set()
                await asyncio.wait_for(bridge.queue.join(), 1)
                issue_worker.cancel()
                project_worker.cancel()
                await asyncio.gather(issue_worker, project_worker, return_exceptions=True)

        async def direct_thread_call(function, *args):
            if args[0]["channel_id"] == "numbered-issue":
                issue_started.set()
                await release_issue.wait()
            return function(*args)

        with patch("ai_evo_skills.discord_gateway.asyncio.to_thread", new=direct_thread_call):
            asyncio.run(run())

    def test_issue_threads_run_independently_but_each_keeps_message_order(self):
        from ai_evo_skills.discord_gateway import DiscordGatewayBridge

        bridge = DiscordGatewayBridge(self.root, "456", "789", Mock(), self.service)
        processed = []
        first_started = asyncio.Event()
        release_first = asyncio.Event()

        def process(raw):
            processed.append((raw["channel_id"], raw["content"]))

        bridge.process_raw = process

        async def direct_thread_call(function, raw):
            if raw["channel_id"] == "issue-a" and raw["content"] == "first":
                first_started.set()
                await release_first.wait()
            return function(raw)

        async def run():
            bridge._issue_workers_enabled = True
            try:
                await bridge._enqueue({"channel_id": "issue-a", "content": "first"})
                await asyncio.wait_for(first_started.wait(), 1)
                await bridge._enqueue({"channel_id": "issue-a", "content": "second"})
                await bridge._enqueue({"channel_id": "issue-b", "content": "plan-info"})
                self.assertEqual(2, bridge.queue_snapshot("issue-a")["total"])
                self.assertEqual(1, bridge.queue_snapshot("issue-a")["issue"])
                await asyncio.wait_for(bridge.issue_queues["issue-b"].join(), 1)
                self.assertEqual([("issue-b", "plan-info")], processed)
            finally:
                release_first.set()
                await asyncio.wait_for(bridge.issue_queues["issue-a"].join(), 1)
                bridge._issue_workers_enabled = False
                for worker in bridge.issue_workers.values():
                    worker.cancel()
                await asyncio.gather(*bridge.issue_workers.values(), return_exceptions=True)
            self.assertEqual([("issue-b", "plan-info"), ("issue-a", "first"),
                              ("issue-a", "second")], processed)

        with patch("ai_evo_skills.discord_gateway.asyncio.to_thread", new=direct_thread_call):
            asyncio.run(run())

    def test_discord_project_thread_routes_issue_creation_dialogue(self):
        from dataclasses import replace
        from ai_evo_skills.discord_gateway import DiscordGatewayBridge
        from ai_evo_skills.conversation_models import OutboundMessage

        self.service.config = replace(self.service.config, project_thread_id="123")
        rest, sink = Mock(), Mock()
        rest.get_thread.return_value = {"parent_id": "456", "archived": False, "locked": False}
        bridge = DiscordGatewayBridge(self.root, "456", "789", rest, self.service)
        bridge.sink = sink
        bridge.bot_user_id = "999"
        seen = []

        def creation_reply(message):
            seen.append(message.text)
            if message.text in {"/new-issue", "Approvo il testo della bozza",
                                "Autorizzo la creazione della issue"}:
                return [OutboundMessage(message.channel, "assistant_response", "Creation dialogue",
                                        message.event_id, message.event_id)]
            return []

        bridge.creation = Mock()
        bridge.creation.handles_project_repository.return_value = True
        bridge.creation.handle.side_effect = creation_reply
        bridge.issue_import = Mock()
        bridge.issue_import.handle.side_effect = lambda message: (
            [OutboundMessage(message.channel, "command_result", "Imported issue",
                             message.event_id, message.event_id)]
            if message.text == "/import-issue 51" else [])

        def send(number, content):
            raw = {"id": str(number), "channel_id": "123", "guild_id": "789",
                   "author": {"id": "111", "bot": False}, "content": content,
                   "timestamp": "2026-12-02T12:00:00+00:00"}
            bridge.process_raw(raw)
            return sink.send.call_args.args[0]

        self.assertIn("issue-project", send(1000, "!status").text)
        self.assertEqual("Creation dialogue", send(1001, "!new-issue").text)
        self.assertEqual("Creation dialogue", send(1002, "Approvo il testo della bozza").text)
        self.assertEqual("Creation dialogue", send(1003, "Autorizzo la creazione della issue").text)
        self.assertIn("claude", send(1004, "!switch-ai-core claude").text)
        self.assertEqual("Imported issue", send(1005, "!import-issue 51").text)
        self.assertEqual(["/status", "/new-issue", "Approvo il testo della bozza",
                          "Autorizzo la creazione della issue", "/import-issue 51"], seen)
        self.assertEqual("1005", ProjectConversationStore(self.root).inbound_cursor("discord", "123"))

    def test_setup_provisions_folder_and_thread_idempotently(self):
        from ai_evo_skills.conversation_setup import _setup_project_conversation
        from ai_evo_skills.conversation_store import _private_directory, _write_json, _read_json
        from dataclasses import asdict
        directory = self.root / "conversations"
        _private_directory(directory)
        config_path = directory / "config.json"
        _write_json(config_path, {"schema_version": 1, **asdict(self.service.config)})
        thread = {"id": "123", "parent_id": "456", "archived": False, "locked": False}
        with patch("ai_evo_skills.conversation_setup.load_global_config",
                   return_value={"enabled": True, "channel_id": "456"}), \
             patch("ai_evo_skills.conversation_setup.load_secrets", return_value={"bot_token": "test"}), \
             patch("ai_evo_skills.discord_client.DiscordRestClient") as factory:
            client = factory.return_value
            client.find_threads.return_value = []
            client.create_thread.return_value = thread
            client.get_thread.return_value = thread
            _setup_project_conversation(self.root, config_path)
            _setup_project_conversation(self.root, config_path)
            client.create_thread.assert_called_once()
            self.assertEqual("123", _read_json(config_path)["project_thread_id"])
            metadata = _read_json(self.root / "issue-project/project-metadata.json")
            self.assertEqual("project", metadata["scope"])
            self.assertTrue((self.root / "issue-project/conversations").is_dir())

    def test_setup_reuses_thread_and_migrates_legacy_state(self):
        from ai_evo_skills.conversation_setup import _setup_project_conversation, ConversationSetupError
        from ai_evo_skills.conversation_store import _private_directory, _write_json
        from dataclasses import asdict
        directory = self.root / "conversations"
        _private_directory(directory)
        legacy = directory / "issue-project"
        _private_directory(legacy)
        _write_json(legacy / "context.json", {"context_id": "dev"})
        config_path = directory / "config.json"
        _write_json(config_path, {"schema_version": 1, **asdict(self.service.config)})
        thread = {"id": "123", "parent_id": "456", "archived": False, "locked": False}
        with patch("ai_evo_skills.conversation_setup.load_global_config",
                   return_value={"enabled": True, "channel_id": "456"}), \
             patch("ai_evo_skills.conversation_setup.load_secrets", return_value={"bot_token": "test"}), \
             patch("ai_evo_skills.discord_client.DiscordRestClient") as factory:
            client = factory.return_value
            client.find_threads.return_value = [thread]
            _setup_project_conversation(self.root, config_path)
            client.create_thread.assert_not_called()
            self.assertFalse(legacy.exists())
            self.assertTrue((self.root / "issue-project/conversations/context.json").exists())
            client.get_thread.return_value = {**thread, "parent_id": "other"}
            with self.assertRaises(ConversationSetupError):
                _setup_project_conversation(self.root, config_path)
