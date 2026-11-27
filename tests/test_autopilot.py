import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from ai_evo_skills.autopilot import (
    AutopilotDenied, complete_attempt, promote_pending, require_operation,
    set_enabled, set_pending_decision, status,
)


class AutopilotTest(unittest.TestCase):
    def test_cli_commands_share_issue_state(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / ".ai-evo").mkdir()
            (root / ".ai-evo-work").mkdir()
            def run(action):
                result = subprocess.run([sys.executable, "-m", "ai_evo_skills.cli", "work",
                                         "autopilot", action, "--issue", "42"], cwd=root,
                                        text=True, capture_output=True, check=True)
                return json.loads(result.stdout)
            self.assertTrue(run("enable")["enabled"])
            self.assertTrue(run("status")["enabled"])
            self.assertFalse(run("disable")["enabled"])
            self.assertFalse(run("status")["enabled"])
            denied = subprocess.run([sys.executable, "-m", "ai_evo_skills.cli", "work", "autopilot",
                                     "check", "--issue", "42", "--attempt", "attempt-01",
                                     "--operation", "push_branch", "--target-issue", "42"],
                                    cwd=root, text=True, capture_output=True)
            self.assertEqual(1, denied.returncode)
            self.assertEqual("disabled", json.loads(denied.stdout)["reason"])

    def test_toggle_revocation_and_attempt_boundary(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / ".ai-evo").mkdir()
            (root / ".ai-evo-work").mkdir()
            self.assertFalse(status(root, 42)["enabled"])
            self.assertFalse((root / ".ai-evo-work" / "issue-42").exists())
            first = set_enabled(root, 42, True)
            self.assertEqual(first, set_enabled(root, 42, True))
            self.assertEqual("enabled", require_operation(root, 42, "attempt-01", "push_branch", 42)["state"])
            with self.assertRaisesRegex(AutopilotDenied, "target_mismatch"):
                require_operation(root, 42, "attempt-01", "push_branch", 43)
            with self.assertRaisesRegex(AutopilotDenied, "operation_not_allowed"):
                require_operation(root, 42, "attempt-01", "force_push", 42)
            set_enabled(root, 42, False)
            with self.assertRaisesRegex(AutopilotDenied, "disabled"):
                require_operation(root, 42, "attempt-01", "push_branch", 42)
            set_enabled(root, 42, True)
            (root / ".ai-evo-work" / "issue-42" / "attempt-02").mkdir()
            self.assertEqual("stale_attempt", status(root, 42)["reason"])
            self.assertEqual("attempt-02", set_enabled(root, 42, True)["attempt"])

    def test_repository_identity_is_checked(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            subprocess.run(["git", "remote", "add", "origin", "https://secret@example.invalid/repo.git"],
                           cwd=root, check=True)
            (root / ".ai-evo").mkdir()
            (root / ".ai-evo-work").mkdir()
            set_enabled(root, 5, True)
            path = root / ".ai-evo-work" / "issue-5" / "autopilot.json"
            self.assertNotIn("secret", path.read_text())
            record = json.loads(path.read_text())
            record["repository"] = "other"
            path.write_text(json.dumps(record))
            with self.assertRaisesRegex(ValueError, "another repository"):
                status(root, 5)

    def test_pending_decision_promotion_and_completion(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / ".ai-evo").mkdir()
            (root / ".ai-evo-work").mkdir()
            with self.assertRaisesRegex(ValueError, "literally yes or no"):
                set_pending_decision(root, "issue-pending", "sure")
            set_pending_decision(root, "issue-pending", "yes")
            promoted = promote_pending(root, "issue-pending", 42)
            self.assertTrue(promoted["enabled"])
            self.assertEqual(promoted, promote_pending(root, "issue-pending", 42))
            with self.assertRaisesRegex(AutopilotDenied, "pending_already_promoted"):
                promote_pending(root, "issue-pending", 43)
            self.assertEqual("completed", complete_attempt(root, 42)["reason"])
            with self.assertRaisesRegex(AutopilotDenied, "completed_attempt"):
                set_enabled(root, 42, True)

    def test_negative_pending_answer_cannot_authorize(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / ".ai-evo").mkdir()
            (root / ".ai-evo-work").mkdir()
            set_pending_decision(root, "issue-pending-2", "no")
            self.assertFalse(promote_pending(root, "issue-pending-2", 7)["enabled"])
            with self.assertRaisesRegex(AutopilotDenied, "disabled"):
                require_operation(root, 7, "attempt-01", "push_branch", 7)

    def test_linked_worktrees_read_the_same_state(self):
        with tempfile.TemporaryDirectory() as temporary:
            parent = Path(temporary)
            root, other = parent / "repo", parent / "other"
            root.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                            "commit", "--allow-empty", "-qm", "initial"], cwd=root, check=True)
            subprocess.run(["git", "worktree", "add", "-qb", "other", str(other)], cwd=root,
                           check=True)
            shared = parent / "work"
            shared.mkdir()
            for checkout in (root, other):
                (checkout / ".ai-evo").mkdir()
                (checkout / ".ai-evo-work").symlink_to(shared, target_is_directory=True)
            set_enabled(root, 9, True)
            self.assertTrue(status(other, 9)["enabled"])
            set_enabled(other, 9, False)
            self.assertEqual("disabled", status(root, 9)["reason"])

    def test_archived_issue_cannot_be_enabled_again(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / ".ai-evo").mkdir()
            archive = root / ".ai-evo-work" / "archive" / "issue-13"
            archive.mkdir(parents=True)
            with self.assertRaisesRegex(AutopilotDenied, "archived_issue"):
                set_enabled(root, 13, True)
