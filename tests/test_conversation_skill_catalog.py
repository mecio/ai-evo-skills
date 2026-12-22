from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ai_evo_skills.conversation_models import ChannelRef, ConversationError, InboundMessage
from ai_evo_skills.conversation_binding import IssueBinding
from ai_evo_skills.conversation_router import parse_command
from ai_evo_skills.conversation_service import ConversationConfig, ConversationService
from ai_evo_skills.conversation_skill_catalog import project_handoff_skill, project_skill_names
from ai_evo_skills.discord_channel import discord_command_text


class ConversationSkillCatalogTest(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.project = Path(temporary.name)
        self.skills = self.project / ".ai-evo-prj/skills"
        self.skills.mkdir(parents=True)

    def add_skill(self, collection: str, name: str, kind: str) -> Path:
        directory = self.skills / collection / name
        directory.mkdir(parents=True)
        (directory / "SKILL.md").write_text(
            f'---\nname: {name}\ndescription: Example\n'
            f'metadata: {{ ai-evo-kind: {kind}, ai-evo-version: "1.0" }}\n---\n\n# Example\n'
        )
        return directory

    def test_old_mapping_name_is_not_resolved(self) -> None:
        self.add_skill("catalog/recipes", "demo-recipe-create-issue", "recipe")
        config = self.skills / "config"
        config.mkdir()
        (config / "conversations.yaml").write_text(
            "schema_version: 1\nhandoffs:\n"
            "  issue_creation: {kind: recipe, name: demo-recipe-create-issue}\n")
        with self.assertRaisesRegex(ConversationError, "legacy conversations.yaml is unsupported"):
            project_handoff_skill(self.project, "issue_creation")

    def test_lists_project_entrypoints_and_filters_by_name(self) -> None:
        self.add_skill("catalog/recipes", "demo-recipe-resume-work", "recipe")
        self.add_skill("catalog/recipes", "demo-recipe-build-work", "recipe")
        self.add_skill("custom/recipes", "demo-recipe-resume-custom", "recipe")
        self.add_skill("catalog/recipes/_steps", "demo-step-resume", "step")
        self.add_skill("catalog/commands", "demo-cmd-resume-work", "command")

        self.assertEqual(["demo-recipe-build-work", "demo-recipe-resume-custom",
                          "demo-recipe-resume-work"], project_skill_names(self.project, "recipe"))
        self.assertEqual(["demo-recipe-resume-custom", "demo-recipe-resume-work"],
                         project_skill_names(self.project, "recipe", "RESUME"))
        self.assertEqual(["demo-cmd-resume-work"], project_skill_names(self.project, "cmd"))

        self.assertEqual("recipe resume", parse_command("/skill recipe resume").argument)
        self.assertIsNone(parse_command("/skill").argument)
        self.assertEqual("/skill", discord_command_text("!skill"))
        self.assertEqual("/skill recipe resume", discord_command_text("!skill recipe resume"))
        for invalid in ("/skill command", "/skill recipe two words"):
            with self.subTest(invalid=invalid), self.assertRaises(ConversationError):
                parse_command(invalid)

        service = ConversationService(self.project / ".ai-evo-work", self.project / "identities.json",
                                      ConversationConfig("chat", "supervise", "codex"), object(),
                                      SimpleNamespace(project=self.project))
        message = InboundMessage(ChannelRef("discord", "thread-42"), "message-1", "user-1",
                                 "/skill recipe resume", "2026-11-30T12:00:00Z")
        response = service._handle_authorized(None, None, message, {}, None, None)
        self.assertEqual("command_result", response.kind)
        self.assertIn("demo-recipe-resume-work", response.text)
        self.assertNotIn("demo-recipe-build-work", response.text)
        guidance = service._handle_authorized(None, None,
                                              InboundMessage(ChannelRef("discord", "thread-42"),
                                                             "message-2", "user-1", "/skill",
                                                             "2026-11-30T12:00:00Z"), {}, None, None)
        self.assertEqual("command_result", guidance.kind)
        self.assertEqual("Use **!skill recipe** to list recipes or **!skill cmd** to list commands.",
                         guidance.text)
        italian = service._handle_authorized(None, None,
                                             InboundMessage(ChannelRef("discord", "thread-42"),
                                                            "message-3", "user-1", "/skill",
                                                            "2026-11-30T12:00:00Z", language="it"), {}, None, None)
        self.assertEqual("Usa **!skill recipe** per elencare le recipe o **!skill cmd** per elencare i comandi.",
                         italian.text)

    def test_rejects_symlinked_skill_entry(self) -> None:
        source = self.add_skill("catalog/recipes", "demo-recipe-source", "recipe")
        (source.parent / "demo-recipe-linked").symlink_to(source, target_is_directory=True)
        with self.assertRaisesRegex(ConversationError, "unsafe project skill entry"):
            project_skill_names(self.project, "recipe")

    def test_discord_skill_listing_does_not_run_an_agent(self) -> None:
        self.add_skill("catalog/recipes", "demo-recipe-resume-work", "recipe")
        worklog = self.project / ".ai-evo-work"
        issue = worklog / "issue-42"
        issue.mkdir(parents=True)
        (issue / "issue-metadata.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "repository": "owner/repo", "assignees": []}))
        directory = worklog / "conversations"
        directory.mkdir(mode=0o700)
        identities = directory / "identities.json"
        identities.write_text(json.dumps({"schema_version": 1, "identities": [{
            "developer_id": "alice", "display_name": "Alice", "github_login": "alice-gh",
            "git_emails": [], "git_names": [],
            "external_accounts": [{"adapter": "discord", "external_user_id": "user-1"}],
            "role": "developer", "enabled": True, "can_create_issue": False,
            "repository_allowlist": ["owner/repo"]}]}))
        identities.chmod(0o600)
        service = ConversationService(worklog, identities,
                                      ConversationConfig("chat", "supervise", "codex"), object(),
                                      SimpleNamespace(project=self.project))
        binding = IssueBinding(42, issue, "discord", "thread-42")
        message = InboundMessage(ChannelRef("discord", "thread-42"), "message-1", "user-1",
                                 discord_command_text("!skill recipe resume"), "2026-11-30T12:00:00Z")

        response = service.handle(binding, message)[0]

        self.assertEqual("command_result", response.kind)
        self.assertIn("demo-recipe-resume-work", response.text)

    def test_direct_skill_invocation_uses_bound_issue_and_relays_output(self) -> None:
        self.add_skill("catalog/recipes", "demo-recipe-resume-work", "recipe")
        self.add_skill("catalog/recipes", "demo-recipe-report-plan", "recipe")
        self.add_skill("catalog/commands", "demo-cmd-check-work", "command")
        index = self.skills / "config/conversation-routing.yaml"
        index.parent.mkdir()
        index.write_text("schema_version: 1\nhandoffs:\n"
                         "  implementation_plan: {kind: recipe, name: demo-recipe-report-plan}\n")
        worklog = self.project / ".ai-evo-work"
        issue = worklog / "issue-42"
        issue.mkdir(parents=True)
        (issue / "issue-metadata.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "repository": "owner/repo", "assignees": ["alice-gh"]}))
        directory = worklog / "conversations"
        directory.mkdir(mode=0o700)
        identities = directory / "identities.json"
        identities.write_text(json.dumps({"schema_version": 1, "identities": [
            {"developer_id": developer, "display_name": developer,
             "github_login": login, "git_emails": [], "git_names": [],
             "external_accounts": [{"adapter": "discord", "external_user_id": user}],
             "role": "developer", "enabled": True, "can_create_issue": False,
             "repository_allowlist": ["owner/repo"]}
            for developer, login, user in (("alice", "alice-gh", "user-1"),
                                           ("bob", "bob-gh", "user-2"))]}))
        identities.chmod(0o600)

        class Agent:
            def __init__(self) -> None:
                self.calls = []

            def invoke_skill(self, turn_id, name, kind, issue_number, adapter, artifacts,
                             *, project_root, on_start, on_finish, human_adapter=None):
                self.calls.append((name, kind, issue_number, adapter, project_root))
                if name == "demo-recipe-report-plan":
                    return {"name": name, "kind": kind, "output": json.dumps({
                        "issue": issue_number, "attempt": 2, "plan_sha256": "a" * 64,
                        "status": "progress-unavailable", "reason": "epic progress missing",
                        "markdown": "# Canonical plan",
                        "validation": {"status": "required", "message": "Approval needed"}})}
                return {"name": name, "kind": kind, "output": f"Output for issue {issue_number}"}

        agent = Agent()
        contexts = SimpleNamespace(project=self.project,
                                   bound_issue=lambda number: {"coordinator_root": str(self.project)})
        service = ConversationService(worklog, identities,
                                      ConversationConfig("chat", "supervise", "codex"),
                                      agent, contexts)
        binding = IssueBinding(42, issue, "discord", "thread-42")

        def send(identifier: str, content: str, user: str = "user-1"):
            message = InboundMessage(ChannelRef("discord", "thread-42"), identifier, user,
                                     discord_command_text(content), "2026-11-30T12:00:00Z")
            return service.handle(binding, message)[0]

        self.assertEqual("project-skill", parse_command("/demo-recipe-resume-work").name)
        self.assertEqual("/demo-recipe-resume-work", discord_command_text("!demo-recipe-resume-work"))
        recipe = send("msg-1", "!demo-recipe-resume-work")
        self.assertEqual("workflow_result", recipe.kind)
        self.assertIn("Output for issue 42", recipe.text)
        self.assertEqual(("demo-recipe-resume-work", "recipe", 42, "codex", self.project), agent.calls[0])
        self.assertEqual("plan-info", parse_command(discord_command_text("!plan-info")).name)
        report = send("msg-plan", "!plan-info")
        self.assertEqual("workflow_result", report.kind)
        self.assertIn("Validation: required — Approval needed", report.text)
        self.assertIn("Report: progress-unavailable — epic progress missing", report.text)
        self.assertIn("# Canonical plan", report.text)
        self.assertIn("!approve-plan " + "a" * 64, report.text)
        self.assertEqual(("demo-recipe-report-plan", "recipe", 42,
                          "codex", self.project), agent.calls[1])
        command = send("msg-2", "!demo-cmd-check-work")
        self.assertEqual("workflow_result", command.kind)
        self.assertEqual("cmd", agent.calls[2][1])
        denied = send("msg-3", "!demo-cmd-check-work", user="user-2")
        self.assertEqual("error", denied.kind)
        self.assertEqual(3, len(agent.calls))
        unknown = send("msg-4", "!demo-recipe-unknown-work")
        self.assertEqual("error", unknown.kind)
        self.assertIn("Project skill not found", unknown.text)
        index.write_text("schema_version: 1\nhandoffs:\n"
                         "  implementation_plan: {kind: cmd, name: demo-cmd-check-work}\n")
        self.add_skill("catalog/recipes", "demo-cmd-check-work", "recipe")
        self.assertEqual(("cmd", "demo-cmd-check-work"),
                         project_handoff_skill(self.project, "implementation_plan"))
        mapped_command = send("msg-5", "!plan-info")
        self.assertEqual("workflow_result", mapped_command.kind)
        self.assertEqual(("demo-cmd-check-work", "cmd", 42, "codex", self.project), agent.calls[3])
        index.write_text("schema_version: 1\nhandoffs:\n"
                         "  plan_validation: {kind: local-script, path: scripts/demo-plan, protocol: 1}\n")
        with patch("ai_evo_skills.conversation_service.validate_plan",
                   return_value={"issue": 42, "attempt": 2, "plan_sha256": "a" * 64,
                                 "already_approved": False}) as validate:
            denied = send("msg-6", "!approve-plan " + "a" * 64, user="user-2")
            self.assertEqual("error", denied.kind)
            approved = send("msg-7", "!approve-plan " + "a" * 64)
            self.assertEqual("command_result", approved.kind)
            self.assertIn("Plan #42 approved", approved.text)
            self.assertIn("!run", approved.text)
            validate.assert_called_once_with(self.project, self.project, 42, "a" * 64, "alice")
            replay = send("msg-7", "!approve-plan " + "a" * 64)
            self.assertEqual(approved.text, replay.text)
            validate.assert_called_once()
        index.write_text("schema_version: 1\nhandoffs:\n"
                         "  implementation_plan: {kind: local-script, path: scripts/demo-report, protocol: 1}\n")
        self.assertEqual(("local-script", "scripts/demo-report"),
                         project_handoff_skill(self.project, "implementation_plan"))
        with patch("ai_evo_skills.conversation_service.report_plan", return_value={
            "schema_version": 1, "issue": 42, "attempt": 2, "status": "ready",
            "markdown": "# Direct canonical plan", "plan_sha256": "a" * 64,
            "validation": {"status": "required", "message": "Approval needed"}}) as direct:
            response = send("msg-direct-plan", "!plan-info")
        self.assertIn("# Direct canonical plan", response.text)
        direct.assert_called_once_with(self.project, self.project, 42)
        self.assertEqual(4, len(agent.calls))

    def test_missing_handoff_mapping_fails_closed(self) -> None:
        index = self.skills / "config/conversation-routing.yaml"
        index.parent.mkdir()
        index.write_text("schema_version: 1\n")
        with self.assertRaisesRegex(ConversationError, "project handoff is not configured"):
            project_handoff_skill(self.project, "implementation_plan")


if __name__ == "__main__":
    unittest.main()
