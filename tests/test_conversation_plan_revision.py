"""Plan revision command boundary tests."""
import unittest
import json
import tempfile
from types import SimpleNamespace
from unittest.mock import Mock
from unittest.mock import patch
from datetime import datetime, timezone

from ai_evo_skills.conversation_models import ConversationError
from ai_evo_skills.conversation_router import parse_command
from ai_evo_skills.conversation_plan_validation import revision_choices, revision_current
from ai_evo_skills.conversation_binding import IssueBinding
from ai_evo_skills.conversation_models import ChannelRef, InboundMessage
from ai_evo_skills.conversation_service import ConversationConfig, ConversationService
from ai_evo_skills.conversation_store import IssueConversationStore
from pathlib import Path


class PlanRevisionRoutingTests(unittest.TestCase):
    def test_one_and_multiple_fields(self):
        digest = "a" * 64
        self.assertEqual(parse_command("/revise-plan").name, "revise-plan")
        self.assertEqual(parse_command(f"/revise-plan {digest} context=php83").name, "revise-plan")
        self.assertEqual(parse_command(
            f"/revise-plan confirm {digest} context=php83 branch=main").name, "revise-plan")
        self.assertEqual(parse_command("/revise-plan choices branch 2").argument, "choices branch 2")
        self.assertEqual(parse_command("/revise-plan confirm").argument, "confirm")
        self.assertEqual(parse_command("/revise-plan pick " + digest[:16] + " branch 1 " + "b" * 12).name,
                         "revise-plan")

    def test_rejects_duplicate_field_and_free_text_issue(self):
        digest = "a" * 64
        for value in (f"/revise-plan {digest} context=a context=b",
                      f"/revise-plan {digest} issue=12907",
                      f"/revise-plan {'A' * 64} context=a"):
            with self.subTest(value=value), self.assertRaises(ConversationError):
                parse_command(value)

    def test_many_local_branches_are_accepted(self):
        options = {"context": ["php83"], "execution_mode": ["single"],
                   "worktree": ["/repo"], "branch": [f"branch-{n}" for n in range(150)]}
        with patch("ai_evo_skills.conversation_plan_validation.local_handoff_script", return_value=Path("/script")), patch(
                "ai_evo_skills.conversation_plan_validation._call", return_value={"issue": 12907, "choices": options}):
            self.assertEqual(len(revision_choices(Path("/project"), Path("/repo"), 12907)["branch"]), 150)

    def test_current_values_from_canonical_report(self):
        report = {"markdown": "- Context: `php83`\n- Modalità: `single`\n- Worktree: `/repo`\n- Branch: `main`\n"}
        self.assertEqual(revision_current(report), {"context": "php83", "execution_mode": "single",
                                                    "worktree": "/repo", "branch": "main"})

    def test_discord_buttons_show_values_and_confirm_selected_branch(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            issue_root = root / "issue-12907"
            issue_root.mkdir()
            store = IssueConversationStore(root, 12907)
            store.initialize_owner("discord")
            channel = ChannelRef("discord", "thread-12907")
            binding = IssueBinding(12907, issue_root, "discord", "thread-12907")
            agent = Mock()
            digest = "a" * 64
            report = {"issue": 12907, "attempt": 1, "plan_sha256": digest,
                      "markdown": "- Context: `php83`\n- Modalità: `single`\n- Worktree: `/repo`\n- Branch: `main`\n",
                      "validation": {"status": "required", "message": "Approval needed"}}
            agent.invoke_skill.return_value = {"output": json.dumps(report)}
            service = ConversationService(root, root / "identities.json",
                                          ConversationConfig("chat", "supervise", "codex"), agent,
                                          SimpleNamespace(project=root, bound_issue=lambda issue: {
                                              "coordinator_root": str(root)}))
            identities = Mock()
            identities.assignee.return_value = True
            choices = {"context": ["php72", "php83"], "execution_mode": ["single", "stacked"],
                       "worktree": ["/repo"], "branch": ["main", "feature/foo"]}
            def send(command, number):
                message = InboundMessage(channel, str(number), "user-1", command,
                                         datetime.now(timezone.utc).isoformat())
                return service._handle_authorized(store, binding, message,
                                                  {"repository": "owner/repo", "assignees": ["alice"]},
                                                  identities, SimpleNamespace(developer_id="alice"))
            with patch("ai_evo_skills.conversation_service.report_plan", return_value=report), patch(
                    "ai_evo_skills.conversation_service.revision_choices", return_value=choices), patch(
                    "ai_evo_skills.conversation_service.project_handoff_skill", return_value=("recipe", "revision-recipe")), patch(
                    "ai_evo_skills.conversation_service.project_skill_names", return_value=["revision-recipe"]):
                first = send("/revise-plan", 1)
                self.assertEqual(4, len(first.actions))
                page = send("/revise-plan choices branch 1", 2)
                self.assertIn("feature/foo", page.text)
                self.assertEqual("feature/foo", page.actions[1]["label"])
                self.assertEqual("!revise-plan", page.actions[-1]["command"])
                picked = send(page.actions[1]["command"].replace("!", "/", 1), 3)
                self.assertIn("branch: feature/foo", picked.text)
                self.assertEqual("Modifica altro campo", picked.actions[0]["label"])
                menu = send("/revise-plan", 4)
                self.assertIn("selezionato: feature/foo", menu.text)
                context_page = send("/revise-plan choices context 1", 5)
                picked_context = send(context_page.actions[0]["command"].replace("!", "/", 1), 6)
                self.assertIn("context: php72", picked_context.text)
                self.assertIn("branch: feature/foo", picked_context.text)
                send(picked_context.actions[1]["command"].replace("!", "/", 1), 7)
                self.assertEqual({"expected_sha256": digest, "context": "php72", "branch": "feature/foo"},
                                 agent.invoke_skill.call_args.kwargs["inputs"])


if __name__ == "__main__":
    unittest.main()
