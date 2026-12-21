"""The core validates catalog routing but never supplies project mapping values."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from ai_evo_skills.conversation_models import ConversationError
from ai_evo_skills.conversation_routing import ConversationRouting, ROUTING_PATH


class ConversationRoutingTest(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.project = Path(temporary.name)
        self.catalog = self.project / ".ai-evo-prj"
        self.path = self.catalog / ROUTING_PATH
        self.path.parent.mkdir(parents=True)
        self.path.write_text(
            "schema_version: 1\n"
            "commands:\n  issue_discussion: demo-cmd-discuss-issue\n"
            "  issue_supervision: demo-cmd-supervise-issue\n"
            "supervisor_control_script: scripts/demo-supervisor\n"
            "handoffs:\n"
            "  issue_creation: {kind: recipe, name: demo-recipe-design-issue}\n")

    def test_reads_exact_catalog_file_and_resolves_project_values(self) -> None:
        routing = ConversationRouting.from_project(self.project)
        self.assertEqual("demo-cmd-discuss-issue", routing.command("issue_discussion"))
        self.assertEqual({"kind": "recipe", "name": "demo-recipe-design-issue"},
                         routing.handoff("issue_creation"))
        self.assertIsNone(routing.handoff("issue_refinement", optional=True))
        self.assertIsNone(routing.context_probe())
        self.path.write_text(self.path.read_text().replace("demo-recipe-design-issue", "demo-recipe-refine-issue"))
        self.assertEqual("demo-recipe-refine-issue",
                         ConversationRouting.from_catalog(self.catalog).handoff("issue_creation")["name"])

    def test_missing_old_name_and_unsafe_file_are_rejected(self) -> None:
        old = self.path.with_name("conversations.yaml")
        self.path.rename(old)
        with self.assertRaisesRegex(ConversationError, "legacy conversations.yaml is unsupported"):
            ConversationRouting.from_project(self.project, optional=True)
        with self.assertRaisesRegex(ConversationError, "legacy conversations.yaml is unsupported"):
            ConversationRouting.from_project(self.project)
        self.path.symlink_to(old)
        with self.assertRaisesRegex(ConversationError, "index is missing or unsafe"):
            ConversationRouting.from_project(self.project, optional=True)

    def test_schema_rejects_unknown_role_and_wrong_entry_type(self) -> None:
        original = self.path.read_text()
        for entry in ("unknown: {kind: recipe, name: demo-recipe-design-issue}",
                      "issue_creation: {kind: cmd, name: demo-cmd-discuss-issue}"):
            with self.subTest(entry=entry):
                self.path.write_text(original.replace("  issue_creation: {kind: recipe, name: demo-recipe-design-issue}",
                                                      "  " + entry))
                with self.assertRaisesRegex(ConversationError, "invalid project conversation routing"):
                    ConversationRouting.from_project(self.project)
