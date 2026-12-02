from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from ai_evo_skills.conversation_models import ChannelRef, ConversationError, InboundMessage
from ai_evo_skills.conversation_binding import IssueBinding
from ai_evo_skills.conversation_router import parse_command
from ai_evo_skills.conversation_service import ConversationConfig, ConversationService
from ai_evo_skills.conversation_skill_catalog import project_skill_names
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
        self.assertEqual("/skill recipe resume", discord_command_text("!skill recipe resume"))
        for invalid in ("/skill", "/skill command", "/skill recipe two words"):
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


if __name__ == "__main__":
    unittest.main()
