from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_evo_skills.conversation_identity import IdentityDirectory
from ai_evo_skills.conversation_service import ConversationConfig
from ai_evo_skills.conversation_setup import ConversationSetupError, guided_setup


class ConversationSetupTest(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.project = Path(temporary.name)
        self.root = self.project / ".ai-evo-work"
        self.root.mkdir()
        commands = self.project / ".ai-evo-prj/skills/catalog/commands"
        for name in ("demo-cmd-discuss-github-issue", "demo-cmd-supervise-github-issue-workflow"):
            path = commands / name
            path.mkdir(parents=True)
            (path / "SKILL.md").write_text("# Example\n")
        scripts = self.project / ".ai-evo-prj/scripts"
        scripts.mkdir(parents=True)
        (scripts / "demo-supervisor-github-issue-workflow").write_text("#!/bin/sh\n")
        self.defaults = {
            ("gh", "api", "user", "--jq", ".login"): "sample-dev",
            ("gh", "repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner"): "demo/project",
            ("git", "config", "--get", "user.email"): "dev@example.test",
            ("git", "config", "--get", "user.name"): "Sample Dev",
        }

    def probe(self, command: tuple[str, ...], _project: Path) -> str | None:
        return self.defaults.get(command)

    @staticmethod
    def prompt(question: str) -> str:
        return "123456789012345678" if question.startswith("Discord user ID") else ""

    @patch("ai_evo_skills.conversation_setup._preflight")
    def test_guides_first_setup_and_preserves_existing_files(self, _preflight) -> None:
        result = guided_setup(self.project, self.root, prompt=self.prompt, probe=self.probe, start=False)
        self.assertEqual(["config.json", "identities.json"], result["created"])
        directory = self.root / "conversations"
        self.assertEqual(0o700, directory.stat().st_mode & 0o777)
        self.assertEqual(0o600, (directory / "identities.json").stat().st_mode & 0o777)
        config = ConversationConfig.load(directory / "config.json")
        self.assertEqual("demo-cmd-discuss-github-issue", config.chat_command)
        identity = IdentityDirectory.load(directory / "identities.json").developers[0]
        self.assertEqual(("demo/project",), identity.repository_allowlist)
        self.assertFalse(identity.can_create_issue)
        before = (directory / "identities.json").read_bytes()
        result = guided_setup(self.project, self.root, prompt=lambda _: self.fail("unexpected prompt"),
                              probe=self.probe, start=False)
        self.assertEqual([], result["created"])
        self.assertEqual(before, (directory / "identities.json").read_bytes())

    @patch("ai_evo_skills.conversation_setup._preflight")
    def test_invalid_discord_id_does_not_write_configuration(self, _preflight) -> None:
        with self.assertRaisesRegex(ConversationSetupError, "numeric ID"):
            guided_setup(self.project, self.root, prompt=lambda question:
                         "not-an-id" if question.startswith("Discord user ID") else "",
                         probe=self.probe, start=False)
        self.assertFalse((self.root / "conversations/config.json").exists())
        self.assertFalse((self.root / "conversations/identities.json").exists())

    @patch("ai_evo_skills.conversation_setup.ConversationLifecycle")
    @patch("ai_evo_skills.conversation_setup._preflight")
    def test_first_launch_occurs_after_valid_private_files(self, _preflight, lifecycle) -> None:
        lifecycle.return_value.status.return_value = {"status": "stopped"}

        def answer(question: str) -> str:
            if question.startswith("Discord user ID"):
                return "123456789012345678"
            return ""  # Accept all discovered defaults and the start prompt.

        result = guided_setup(self.project, self.root, prompt=answer, probe=self.probe)
        self.assertEqual("running", result["status"])
        lifecycle.return_value.start.assert_called_once()
        self.assertEqual(0o600, (self.root / "conversations/config.json").stat().st_mode & 0o777)
        self.assertEqual(0o600, (self.root / "conversations/identities.json").stat().st_mode & 0o777)


if __name__ == "__main__":
    unittest.main()
