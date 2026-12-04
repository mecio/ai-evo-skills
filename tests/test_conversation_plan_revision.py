"""Plan revision command boundary tests."""
import unittest
from unittest.mock import patch

from ai_evo_skills.conversation_models import ConversationError
from ai_evo_skills.conversation_router import parse_command
from ai_evo_skills.conversation_plan_validation import revision_choices, revision_current
from pathlib import Path


class PlanRevisionRoutingTests(unittest.TestCase):
    def test_one_and_multiple_fields(self):
        digest = "a" * 64
        self.assertEqual(parse_command("/revise-plan").name, "revise-plan")
        self.assertEqual(parse_command(f"/revise-plan {digest} context=php83").name, "revise-plan")
        self.assertEqual(parse_command(
            f"/revise-plan confirm {digest} context=php83 branch=main").name, "revise-plan")
        self.assertEqual(parse_command("/revise-plan choices branch 2").argument, "choices branch 2")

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


if __name__ == "__main__":
    unittest.main()
