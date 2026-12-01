import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from ai_evo_skills.autopilot import (
    AutopilotDenied, complete_attempt, promote_pending, require_operation,
    phase_status, set_enabled, set_pending_decision, status,
)
from ai_evo_skills.activity import append
from ai_evo_skills.discord_publisher import StateError, activity_delivery_status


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
            phase = subprocess.run([sys.executable, "-m", "ai_evo_skills.cli", "work", "autopilot",
                                    "phase", "--issue", "42", "--attempt", "attempt-01"],
                                   cwd=root, text=True, capture_output=True, check=True)
            self.assertTrue(json.loads(phase.stdout)["ready"])
            malformed = subprocess.run([sys.executable, "-m", "ai_evo_skills.cli", "work", "autopilot",
                                        "check", "--issue", "42", "--attempt", "attempt-01",
                                        "--operation", "push_branch", "--target-issue", "42",
                                        "--scope-json", "{"], cwd=root, text=True, capture_output=True)
            self.assertEqual(1, malformed.returncode)
            self.assertEqual("invalid_scope", json.loads(malformed.stdout)["reason"])
            self.assertFalse(run("disable")["enabled"])
            self.assertFalse(run("status")["enabled"])
            denied = subprocess.run([sys.executable, "-m", "ai_evo_skills.cli", "work", "autopilot",
                                     "check", "--issue", "42", "--attempt", "attempt-01",
                                     "--operation", "push_branch", "--target-issue", "42"],
                                    cwd=root, text=True, capture_output=True)
            self.assertEqual(1, denied.returncode)
            self.assertEqual("disabled", json.loads(denied.stdout)["reason"])
            denied_phase = subprocess.run([sys.executable, "-m", "ai_evo_skills.cli", "work", "autopilot",
                                           "phase", "--issue", "42", "--attempt", "attempt-01"],
                                          cwd=root, text=True, capture_output=True)
            self.assertEqual(1, denied_phase.returncode)
            self.assertEqual("disabled", json.loads(denied_phase.stdout)["reason"])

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
            self.assertEqual("disabled", set_pending_decision(root, "issue-pending-10", "no")["state"])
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

    def test_categorized_archived_issue_is_denied_by_every_autopilot_entry_point(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / ".ai-evo").mkdir()
            work = root / ".ai-evo-work"
            (work / "archive/release/18.19.0/issue-13/attempt-02").mkdir(parents=True)

            for operation in (
                lambda: status(root, 13),
                lambda: set_enabled(root, 13, True),
                lambda: complete_attempt(root, 13),
                lambda: require_operation(root, 13, "attempt-02", "push_branch", 13),
            ):
                with self.subTest(operation=operation):
                    with self.assertRaisesRegex(AutopilotDenied, "archived_issue"):
                        operation()
            self.assertEqual("archived_issue", phase_status(root, 13, "attempt-02")["reason"])
            set_pending_decision(root, "issue-pending", "yes")
            with self.assertRaisesRegex(AutopilotDenied, "archived_issue"):
                promote_pending(root, "issue-pending", 13)
            self.assertFalse((work / "issue-13").exists())

    def test_phase_rechecks_revocation_and_attempt(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / ".ai-evo").mkdir()
            (root / ".ai-evo-work").mkdir()
            set_enabled(root, 4, True)
            self.assertTrue(phase_status(root, 4, "attempt-01")["ready"])
            self.assertEqual("attempt_mismatch", phase_status(root, 4, "attempt-02")["reason"])
            set_enabled(root, 4, False)
            self.assertEqual("disabled", phase_status(root, 4, "attempt-01")["reason"])

    def test_scope_claims_are_checked_without_enabling_other_operations(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / ".ai-evo").mkdir()
            (root / ".ai-evo-work").mkdir()
            set_enabled(root, 4, True)
            scope = {"schema_version": 1, "issue": 4, "attempt": "attempt-01",
                     "operation": "push_branch", "target_issue": 4, "target_kind": "branch",
                     "target_id": "feature", "resource_version": "not_applicable",
                     "git": {"branch": "feature", "remote": "origin", "ref": "refs/heads/feature",
                             "local_oid": "a" * 40, "expected_remote_oid": "absent"}}
            self.assertTrue(require_operation(root, 4, "attempt-01", "push_branch", 4, scope))
            with self.assertRaisesRegex(AutopilotDenied, "operation_not_enabled"):
                require_operation(root, 4, "attempt-01", "pr_create", 4)
            with self.assertRaisesRegex(AutopilotDenied, "invalid_scope"):
                require_operation(root, 4, "attempt-01", "push_branch", 4,
                                  {**scope, "git": {**scope["git"], "expected_remote_oid": "b" * 40}})

    def test_delivery_status_distinguishes_local_event_from_receipt(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / ".ai-evo").mkdir()
            work = root / ".ai-evo-work"
            work.mkdir()
            event = append(root, 4, "issue-4/attempt-01/04", "enabu-recipe-04", "",
                           "Waiting for a decision", "waiting", "wait-1")
            (work / "discord").mkdir()
            (work / "discord" / "config.json").write_text(json.dumps({
                "schema_version": 1, "enabled": True, "channel_id": "12345678901234567"}))
            first = activity_delivery_status(work, 4, "wait-1")
            self.assertTrue(first["local_event"])
            self.assertEqual("local_only", first["delivery"])
            self.assertFalse(first["publisher_lock_held"])
            state_dir = work / "issue-4" / "discord"
            state_dir.mkdir()
            (state_dir / "state.json").write_text(json.dumps({
                "schema_version": 1, "issue": 4,
                "delivery": {"last_sequence": event["sequence"], "last_event_id": "wait-1",
                             "last_message_id": "12345678901234568"}}))
            confirmed = activity_delivery_status(work, 4, "wait-1")
            self.assertEqual("confirmed", confirmed["delivery"])
            self.assertEqual("12345678901234568", confirmed["message_id"])
            later = append(root, 4, "issue-4/attempt-01/04", "enabu-recipe-04", "",
                           "Work resumed", "progress", "resume-1")
            (state_dir / "state.json").write_text(json.dumps({
                "schema_version": 1, "issue": 4,
                "delivery": {"last_sequence": later["sequence"], "last_event_id": "resume-1",
                             "last_message_id": "12345678901234569"}}))
            self.assertEqual("not_individually_confirmed",
                             activity_delivery_status(work, 4, "wait-1")["delivery"])
            append(root, 4, "issue-4/attempt-01/05", "enabu-recipe-05", "",
                   "Another wait", "waiting", "wait-1")
            with self.assertRaisesRegex(StateError, "ambiguous"):
                activity_delivery_status(work, 4, "wait-1")
            self.assertEqual(1, activity_delivery_status(work, 4, "wait-1",
                                                         "issue-4/attempt-01/04")["sequence"])
            archived = work / "archive/release/18.19.0/issue-4"
            archived.parent.mkdir(parents=True)
            (work / "issue-4").rename(archived)
            archived_status = activity_delivery_status(work, 4, "resume-1")
            self.assertTrue(archived_status["local_event"])
            self.assertEqual("confirmed", archived_status["delivery"])
