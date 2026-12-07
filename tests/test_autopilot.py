import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from ai_evo_skills.autopilot import (
    AutopilotDenied, complete_attempt, derive_child, migrate_goal, migrate_pending, promote_pending, require_operation,
    phase_status, set_enabled, set_pending_decision, status,
)
from ai_evo_skills.activity import append
from ai_evo_skills.discord_publisher import StateError, activity_delivery_status
from ai_evo_skills.conversation_models import ConversationError
from ai_evo_skills.remote_effects import RemoteEffectGate


class AutopilotTest(unittest.TestCase):
    def test_conversation_consent_requires_goal_and_does_not_survive_revocation_or_attempt(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / ".ai-evo").mkdir()
            (root / ".ai-evo-work").mkdir()
            pending = set_enabled(root, 42, True, source="conversation")
            self.assertEqual("awaiting-goal", pending["reason"])
            self.assertFalse(pending["enabled"])
            self.assertFalse(phase_status(root, 42, "attempt-01")["ready"])
            self.assertEqual(pending["decision_id"], set_enabled(root, 42, True, source="conversation")["decision_id"])
            set_enabled(root, 42, False, source="conversation")
            self.assertFalse(set_enabled(root, 42, True, source="conversation", goal="draft-pr",
                                         activate_pending=True)["enabled"])
            set_enabled(root, 42, True, source="conversation")
            result = set_enabled(root, 42, True, source="conversation", goal="draft-pr", activate_pending=True)
            self.assertTrue(result["enabled"])
            self.assertEqual("draft-pr", result["goal"])
            with self.assertRaisesRegex(AutopilotDenied, "goal_conflict"):
                set_enabled(root, 42, True, source="conversation", goal="branch-only", activate_pending=True)
            set_enabled(root, 42, False, source="conversation")
            self.assertEqual("draft-pr", set_enabled(root, 42, True, source="conversation")["goal"])
            (root / ".ai-evo-work/issue-42/attempt-02").mkdir()
            result = set_enabled(root, 42, True, source="conversation", goal="draft-pr", activate_pending=True)
            self.assertFalse(result["enabled"])
            self.assertEqual("stale_attempt", result["reason"])

    def test_goal_persists_and_is_bound_to_attempt(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / ".ai-evo").mkdir()
            (root / ".ai-evo-work").mkdir()
            with self.assertRaisesRegex(AutopilotDenied, "goal_required"):
                set_pending_decision(root, "issue-pending", "yes")
            set_pending_decision(root, "issue-pending", "yes", goal="branch-only")
            with self.assertRaisesRegex(AutopilotDenied, "goal_conflict"):
                set_pending_decision(root, "issue-pending", "yes", goal="draft-pr")
            promoted = promote_pending(root, "issue-pending", 42)
            self.assertEqual("branch-only", promoted["goal"])
            self.assertEqual("branch-only", status(root, 42)["goal"])
            self.assertEqual("branch-only", phase_status(root, 42, "attempt-01")["goal"])
            with self.assertRaisesRegex(AutopilotDenied, "goal_conflict"):
                set_enabled(root, 42, True, goal="draft-pr")
            set_enabled(root, 42, False)
            with self.assertRaisesRegex(AutopilotDenied, "goal_conflict"):
                set_enabled(root, 42, True, goal="draft-pr")
            set_enabled(root, 42, True, goal="branch-only")
            (root / ".ai-evo-work/issue-42/attempt-02").mkdir()
            self.assertIsNone(status(root, 42)["goal"])
            self.assertFalse(phase_status(root, 42, "attempt-02")["ready"])
            with self.assertRaisesRegex(AutopilotDenied, "goal_required"):
                set_enabled(root, 42, True)
            self.assertEqual("draft-pr", set_enabled(root, 42, True, goal="draft-pr")["goal"])

    def test_branch_only_pr_requires_manual_confirmation_and_legacy_migration(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / ".ai-evo").mkdir()
            work = root / ".ai-evo-work"
            issue_root = work / "issue-4"
            issue_root.mkdir(parents=True)
            (issue_root / "issue-metadata.json").write_text(json.dumps({
                "schema_version": 1, "issue": 4, "repository": "owner/repo", "assignees": ["alice"]}))
            set_enabled(root, 4, True, goal="branch-only")
            self.assertEqual("branch-only", require_operation(root, 4, "attempt-01",
                             "push_branch", 4)["goal"])
            for operation in ("pr_create", "pr_update", "pr_draft"):
                with self.assertRaisesRegex(AutopilotDenied, "goal_excludes_pr"):
                    require_operation(root, 4, "attempt-01", operation, 4)
            gate = RemoteEffectGate(root, work, 4)
            target, version = "owner/repo:pr/head/feature/base/main", "a" * 64
            requested = gate.request("attempt-01", "pr_create", target, version)
            self.assertEqual("pending", requested["status"])
            self.assertNotEqual("autopilot", requested["request_id"])
            with self.assertRaisesRegex(ConversationError, "goal_excludes_pr"):
                gate.authorize("autopilot", "attempt-01", "pr_create", target, version)
            self.assertEqual("pending", gate.status()["status"])
            self.assertFalse(gate.history_path.exists())
            gate.approve(requested["request_id"], "developer")
            self.assertEqual("approval", gate.authorize(requested["request_id"],
                             "attempt-01", "pr_create", target, version)["source"])
            record_path = issue_root / "autopilot.json"
            record = json.loads(record_path.read_text())
            del record["goal"]
            record_path.write_text(json.dumps(record))
            self.assertIsNone(status(root, 4)["goal"])
            self.assertEqual("goal_unset", phase_status(root, 4, "attempt-01")["reason"])
            with self.assertRaisesRegex(AutopilotDenied, "goal_unset"):
                require_operation(root, 4, "attempt-01", "pr_create", 4)
            self.assertEqual("draft-pr", migrate_goal(root, 4, "draft-pr")["goal"])
            with self.assertRaisesRegex(AutopilotDenied, "goal_conflict"):
                migrate_goal(root, 4, "branch-only")

    def test_preapproved_pr_is_rechecked_against_persisted_goal(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / ".ai-evo").mkdir()
            work = root / ".ai-evo-work"
            issue_root = work / "issue-4"
            issue_root.mkdir(parents=True)
            (issue_root / "issue-metadata.json").write_text(json.dumps({
                "schema_version": 1, "issue": 4, "repository": "owner/repo", "assignees": ["alice"]}))
            set_enabled(root, 4, True, goal="draft-pr")
            gate = RemoteEffectGate(root, work, 4)
            target, version = "owner/repo:pr/head/feature/base/main", "a" * 64
            self.assertEqual("autopilot", gate.request("attempt-01", "pr_create", target, version)["status"])
            record_path = issue_root / "autopilot.json"
            record = json.loads(record_path.read_text())
            record["goal"] = "branch-only"
            record_path.write_text(json.dumps(record))
            with self.assertRaisesRegex(ConversationError, "goal_excludes_pr"):
                gate.authorize("autopilot", "attempt-01", "pr_create", target, version)
            self.assertEqual("approved", gate.status()["status"])

    def test_explicit_push_request_asks_developer_even_with_autopilot(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / ".ai-evo").mkdir()
            work = root / ".ai-evo-work"
            issue_root = work / "issue-4"
            issue_root.mkdir(parents=True)
            (issue_root / "issue-metadata.json").write_text(json.dumps({
                "schema_version": 1, "issue": 4, "repository": "owner/repo", "assignees": ["alice"]}))
            set_enabled(root, 4, True, goal="draft-pr")
            gate = RemoteEffectGate(root, work, 4)
            target, version = "owner/repo:refs/heads/feature/issue-4", "b" * 64
            requested = gate.request("attempt-01", "push_branch", target, version,
                                     require_explicit=True)
            self.assertEqual("pending", requested["status"])
            self.assertNotEqual("autopilot", requested["request_id"])
            gate.approve(requested["request_id"], "alice")
            self.assertEqual("approval", gate.authorize(requested["request_id"],
                             "attempt-01", "push_branch", target, version)["source"])

    def test_expired_explicit_push_request_never_falls_back_to_autopilot(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / ".ai-evo").mkdir()
            work = root / ".ai-evo-work"
            issue_root = work / "issue-4"
            issue_root.mkdir(parents=True)
            (issue_root / "issue-metadata.json").write_text(json.dumps({
                "schema_version": 1, "issue": 4, "repository": "owner/repo", "assignees": ["alice"]}))
            set_enabled(root, 4, True, goal="draft-pr")
            gate = RemoteEffectGate(root, work, 4)
            target, version = "owner/repo:refs/heads/feature/issue-4", "b" * 64
            requested = gate.request("attempt-01", "push_branch", target, version,
                                     require_explicit=True)
            after_expiry = datetime.fromisoformat(requested["expires_at"].replace("Z", "+00:00")) + timedelta(seconds=1)
            repeated = gate.request("attempt-01", "push_branch", target, version, now=after_expiry)
            self.assertEqual("pending", repeated["status"])
            self.assertNotEqual("autopilot", repeated["request_id"])

    def test_approved_push_survives_question_expiry_only_for_same_version(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / ".ai-evo").mkdir()
            work = root / ".ai-evo-work"
            issue_root = work / "issue-4"
            issue_root.mkdir(parents=True)
            (issue_root / "issue-metadata.json").write_text(json.dumps({
                "schema_version": 1, "issue": 4, "repository": "owner/repo", "assignees": ["alice"]}))
            set_enabled(root, 4, True, goal="draft-pr")
            gate = RemoteEffectGate(root, work, 4)
            target, version = "owner/repo:refs/heads/feature/issue-4", "b" * 64
            requested = gate.request("attempt-01", "push_branch", target, version, require_explicit=True)
            gate.approve(requested["request_id"], "alice")
            after_expiry = datetime.fromisoformat(requested["expires_at"].replace("Z", "+00:00")) + timedelta(seconds=1)
            repeated = gate.request("attempt-01", "push_branch", target, version, now=after_expiry)
            self.assertEqual(requested["request_id"], repeated["request_id"])
            self.assertEqual("approved", repeated["status"])
            with self.assertRaisesRegex(ConversationError, "does not match"):
                gate.consume(requested["request_id"], "attempt-01", "push_branch", target,
                             "c" * 64, now=after_expiry)
            consumed = gate.consume(requested["request_id"], "attempt-01", "push_branch", target,
                                    version, now=after_expiry)
            self.assertEqual("consumed", consumed["status"])

    def test_cli_commands_share_issue_state(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / ".ai-evo").mkdir()
            (root / ".ai-evo-work").mkdir()
            def run(action):
                result = subprocess.run([sys.executable, "-m", "ai_evo_skills.cli", "work",
                                         "autopilot", action, "--issue", "42",
                                         *(["--goal", "draft-pr"] if action == "enable" else [])], cwd=root,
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
            first = set_enabled(root, 42, True, goal="draft-pr")
            self.assertEqual(first, set_enabled(root, 42, True, goal="draft-pr"))
            self.assertEqual("enabled", require_operation(root, 42, "attempt-01", "push_branch", 42)["state"])
            with self.assertRaisesRegex(AutopilotDenied, "target_mismatch"):
                require_operation(root, 42, "attempt-01", "push_branch", 43)
            with self.assertRaisesRegex(AutopilotDenied, "operation_not_allowed"):
                require_operation(root, 42, "attempt-01", "force_push", 42)
            set_enabled(root, 42, False)
            with self.assertRaisesRegex(AutopilotDenied, "disabled"):
                require_operation(root, 42, "attempt-01", "push_branch", 42)
            set_enabled(root, 42, True, goal="draft-pr")
            (root / ".ai-evo-work" / "issue-42" / "attempt-02").mkdir()
            self.assertEqual("stale_attempt", status(root, 42)["reason"])
            self.assertEqual("attempt-02", set_enabled(root, 42, True, goal="draft-pr")["attempt"])

    def test_repository_identity_is_checked(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            subprocess.run(["git", "remote", "add", "origin", "https://secret@example.invalid/repo.git"],
                           cwd=root, check=True)
            (root / ".ai-evo").mkdir()
            (root / ".ai-evo-work").mkdir()
            set_enabled(root, 5, True, goal="draft-pr")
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
            set_pending_decision(root, "issue-pending", "yes", goal="draft-pr")
            promoted = promote_pending(root, "issue-pending", 42)
            self.assertTrue(promoted["enabled"])
            self.assertFalse((root / ".ai-evo-work/issue-pending/autopilot.json").exists())
            receipt = json.loads((root / ".ai-evo-work/issue-42/autopilot-pending.json").read_text())
            self.assertEqual(promoted["decision_id"], receipt["decision_id"])
            self.assertEqual(promoted, promote_pending(root, "issue-pending", 42))
            with self.assertRaisesRegex(AutopilotDenied, "pending_already_promoted"):
                promote_pending(root, "issue-pending", 43)
            self.assertEqual("completed", complete_attempt(root, 42)["reason"])
            with self.assertRaisesRegex(AutopilotDenied, "completed_attempt"):
                set_enabled(root, 42, True, goal="draft-pr")

    def test_pending_root_reuse_does_not_consume_new_decision_on_old_retry(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / ".ai-evo").mkdir()
            (root / ".ai-evo-work").mkdir()
            set_pending_decision(root, "issue-pending", "yes", goal="draft-pr")
            promote_pending(root, "issue-pending", 42)
            set_enabled(root, 42, False)
            self.assertEqual("disabled", promote_pending(root, "issue-pending", 42)["reason"])
            fresh = set_pending_decision(root, "issue-pending", "no")
            self.assertEqual("disabled", promote_pending(root, "issue-pending", 42)["reason"])
            pending_path = root / ".ai-evo-work/issue-pending/autopilot.json"
            self.assertEqual(fresh["decision_id"], json.loads(pending_path.read_text())["decision_id"])
            second = promote_pending(root, "issue-pending", 43)
            self.assertEqual(fresh["decision_id"], second["decision_id"])
            self.assertFalse(pending_path.exists())

    def test_pending_promotion_recovers_after_issue_write(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / ".ai-evo").mkdir()
            (root / ".ai-evo-work").mkdir()
            decision = set_pending_decision(root, "issue-pending", "yes", goal="draft-pr")
            from ai_evo_skills import autopilot
            original = autopilot._write

            def interrupted(path, record):
                if path.name == "autopilot-pending.json":
                    raise OSError("interrupted before receipt")
                return original(path, record)

            with patch.object(autopilot, "_write", side_effect=interrupted):
                with self.assertRaisesRegex(OSError, "interrupted"):
                    promote_pending(root, "issue-pending", 42)
            self.assertTrue((root / ".ai-evo-work/issue-pending/autopilot.json").exists())
            recovered = promote_pending(root, "issue-pending", 42)
            self.assertEqual(decision["decision_id"], recovered["decision_id"])
            self.assertFalse((root / ".ai-evo-work/issue-pending/autopilot.json").exists())

    def test_pending_promotion_recovers_after_receipt_write(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / ".ai-evo").mkdir()
            (root / ".ai-evo-work").mkdir()
            set_pending_decision(root, "issue-pending", "no")
            from ai_evo_skills import autopilot
            with patch.object(autopilot, "_remove_pending_record", side_effect=OSError("interrupted")):
                with self.assertRaisesRegex(OSError, "interrupted"):
                    promote_pending(root, "issue-pending", 42)
            self.assertTrue((root / ".ai-evo-work/issue-42/autopilot-pending.json").exists())
            self.assertEqual("disabled", promote_pending(root, "issue-pending", 42)["reason"])
            self.assertFalse((root / ".ai-evo-work/issue-pending/autopilot.json").exists())

    def test_missing_pending_decision_does_not_create_directory(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / ".ai-evo").mkdir()
            work = root / ".ai-evo-work"
            work.mkdir()
            with self.assertRaisesRegex(AutopilotDenied, "pending_decision_missing"):
                promote_pending(root, "issue-pending", 42)
            self.assertFalse((work / "issue-pending").exists())
            self.assertFalse((work / "issue-42").exists())

    def test_migrate_pending_cleans_only_proven_legacy_records(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / ".ai-evo").mkdir()
            work = root / ".ai-evo-work"
            work.mkdir()
            set_pending_decision(root, "issue-pending", "yes", goal="draft-pr")
            promote_pending(root, "issue-pending", 42)
            receipt = work / "issue-42/autopilot-pending.json"
            receipt.unlink()
            legacy = work / "issue-pending/autopilot.json"
            legacy.write_text(json.dumps({
                "schema_version": 1, "repository": json.loads(
                    (work / "issue-42/autopilot.json").read_text())["repository"],
                "pending_session": "issue-pending", "state": "enabled", "promoted_issue": 42,
            }))
            set_pending_decision(root, "issue-pending-2", "no")
            bad = work / "issue-pending-3"
            bad.mkdir()
            (bad / "autopilot.json").write_text(json.dumps({
                "schema_version": 1, "repository": "other", "pending_session": "issue-pending-3",
                "promoted_issue": 42,
            }))
            result = migrate_pending(root)
            self.assertEqual(["issue-pending"], result["cleaned"])
            self.assertEqual(2, len(result["retained"]))
            self.assertFalse(legacy.exists())
            self.assertTrue(receipt.exists())
            self.assertTrue((work / "issue-pending-2/autopilot.json").exists())
            self.assertEqual([], migrate_pending(root)["cleaned"])
            cli = subprocess.run([sys.executable, "-m", "ai_evo_skills.cli", "work", "autopilot",
                                  "migrate-pending"], cwd=root, text=True, capture_output=True, check=True)
            self.assertEqual([], json.loads(cli.stdout)["cleaned"])

    def test_migrate_pending_retains_mismatched_decision_without_receipt(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / ".ai-evo").mkdir()
            work = root / ".ai-evo-work"
            work.mkdir()
            decision = set_pending_decision(root, "issue-pending", "yes", goal="draft-pr")
            promote_pending(root, "issue-pending", 42)
            receipt = work / "issue-42/autopilot-pending.json"
            receipt.unlink()
            pending = work / "issue-pending/autopilot.json"
            pending.write_text(json.dumps({**decision, "promoted_issue": 42,
                                           "decision_id": "0" * 32}))

            result = migrate_pending(root)

            self.assertEqual([], result["cleaned"])
            self.assertEqual([{"session": "issue-pending", "reason": "decision_mismatch"}],
                             result["retained"])
            self.assertTrue(pending.exists())
            self.assertFalse(receipt.exists())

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
            set_enabled(root, 9, True, goal="draft-pr")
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
                set_enabled(root, 13, True, goal="draft-pr")

    def test_categorized_archived_issue_is_denied_by_every_autopilot_entry_point(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / ".ai-evo").mkdir()
            work = root / ".ai-evo-work"
            (work / "archive/release/18.19.0/issue-13/attempt-02").mkdir(parents=True)

            for operation in (
                lambda: status(root, 13),
                lambda: set_enabled(root, 13, True, goal="draft-pr"),
                lambda: complete_attempt(root, 13),
                lambda: require_operation(root, 13, "attempt-02", "push_branch", 13),
            ):
                with self.subTest(operation=operation):
                    with self.assertRaisesRegex(AutopilotDenied, "archived_issue"):
                        operation()
            self.assertEqual("archived_issue", phase_status(root, 13, "attempt-02")["reason"])
            set_pending_decision(root, "issue-pending", "yes", goal="draft-pr")
            with self.assertRaisesRegex(AutopilotDenied, "archived_issue"):
                promote_pending(root, "issue-pending", 13)
            self.assertFalse((work / "issue-13").exists())

    def test_phase_rechecks_revocation_and_attempt(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / ".ai-evo").mkdir()
            (root / ".ai-evo-work").mkdir()
            set_enabled(root, 4, True, goal="draft-pr")
            self.assertTrue(phase_status(root, 4, "attempt-01")["ready"])
            self.assertEqual("attempt_mismatch", phase_status(root, 4, "attempt-02")["reason"])
            set_enabled(root, 4, False)
            self.assertEqual("disabled", phase_status(root, 4, "attempt-01")["reason"])

    def test_scope_claims_are_checked_for_enabled_operations(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / ".ai-evo").mkdir()
            (root / ".ai-evo-work").mkdir()
            set_enabled(root, 4, True, goal="draft-pr")
            scope = {"schema_version": 1, "issue": 4, "attempt": "attempt-01",
                     "operation": "push_branch", "target_issue": 4, "target_kind": "branch",
                     "target_id": "feature", "resource_version": "not_applicable",
                     "git": {"branch": "feature", "remote": "origin", "ref": "refs/heads/feature",
                             "local_oid": "a" * 40, "expected_remote_oid": "absent"}}
            self.assertTrue(require_operation(root, 4, "attempt-01", "push_branch", 4, scope))
            pr_scope = {**scope, "operation": "pr_create", "target_kind": "pull_request",
                        "target_id": "owner/repo:pr/head/feature/base/main",
                        "resource_version": "a" * 64, "git": "not_applicable"}
            self.assertTrue(require_operation(root, 4, "attempt-01", "pr_create", 4, pr_scope))
            record_path = root / ".ai-evo-work" / "issue-4" / "autopilot.json"
            legacy = json.loads(record_path.read_text())
            legacy["operations"] = ["push_branch"]
            record_path.write_text(json.dumps(legacy))
            with self.assertRaisesRegex(AutopilotDenied, "operation_not_allowed"):
                require_operation(root, 4, "attempt-01", "pr_create", 4, pr_scope)
            record_path.write_text(json.dumps({**legacy, "operations": sorted({"push_branch", "pr_create"})}))
            with self.assertRaisesRegex(AutopilotDenied, "invalid_scope"):
                require_operation(root, 4, "attempt-01", "pr_create", 4,
                                  {**pr_scope, "target_kind": "issue"})
            with self.assertRaisesRegex(AutopilotDenied, "operation_not_allowed"):
                require_operation(root, 4, "attempt-01", "issue_label", 4)
            epic_record = json.loads(record_path.read_text())
            epic_record["operations"] = sorted({*epic_record["operations"],
                                                 "issue_label", "issue_create_child", "issue_link_child"})
            record_path.write_text(json.dumps(epic_record))
            label_scope = {**pr_scope, "operation": "issue_label", "target_kind": "issue",
                           "target_id": "owner/repo:issue/4/labels/epic"}
            self.assertTrue(require_operation(root, 4, "attempt-01", "issue_label", 4, label_scope))
            with self.assertRaisesRegex(AutopilotDenied, "target_mismatch"):
                require_operation(root, 4, "attempt-01", "issue_label", 4,
                                  {**label_scope, "target_id": "owner/repo:issue/5/labels/epic"})
            with self.assertRaisesRegex(AutopilotDenied, "invalid_scope"):
                require_operation(root, 4, "attempt-01", "issue_label", 4,
                                  {**label_scope, "resource_version": "stale"})
            for operation, target in (
                    ("issue_create_child", "owner/repo:issue/4/children/item-1"),
                    ("issue_link_child", "owner/repo:issue/4/sub_issue/12345")):
                scoped = {**label_scope, "operation": operation, "target_id": target}
                self.assertTrue(require_operation(root, 4, "attempt-01", operation, 4, scoped))
                with self.assertRaisesRegex(AutopilotDenied, "target_mismatch"):
                    require_operation(root, 4, "attempt-01", operation, 4,
                                      {**scoped, "target_id": target.replace("issue/4/", "issue/5/")})
            with self.assertRaisesRegex(AutopilotDenied, "invalid_scope"):
                require_operation(root, 4, "attempt-01", "push_branch", 4,
                                  {**scope, "git": {**scope["git"], "expected_remote_oid": "b" * 40}})

    def test_pr_gate_uses_real_autopilot_state_at_authorization(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / ".ai-evo").mkdir()
            work = root / ".ai-evo-work"
            work.mkdir()
            issue_root = work / "issue-4"
            issue_root.mkdir()
            (issue_root / "issue-metadata.json").write_text(json.dumps({
                "schema_version": 1, "issue": 4, "repository": "owner/repo",
                "assignees": ["alice"]}))
            set_enabled(root, 4, True, goal="draft-pr")
            gate = RemoteEffectGate(root, work, 4)
            target = "owner/repo:pr/head/feature/base/main"
            version = "a" * 64
            request = gate.request("attempt-01", "pr_create", target, version)
            self.assertEqual("autopilot", request["status"])
            set_enabled(root, 4, False)
            with self.assertRaisesRegex(ConversationError, "disabled"):
                gate.authorize("autopilot", "attempt-01", "pr_create", target, version)
            self.assertEqual("approved", gate.status()["status"])

    def test_epic_effects_bind_parent_and_recheck_delegation(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / ".ai-evo").mkdir()
            work = root / ".ai-evo-work"
            issue_root = work / "issue-4"
            issue_root.mkdir(parents=True)
            (issue_root / "issue-metadata.json").write_text(json.dumps({
                "schema_version": 1, "issue": 4, "repository": "owner/repo",
                "assignees": ["alice"]}))
            set_enabled(root, 4, True, goal="draft-pr")
            gate = RemoteEffectGate(root, work, 4)
            cases = (
                ("issue_label", "owner/repo:issue/4/labels/epic"),
                ("issue_create_child", "owner/repo:issue/4/children/item-1"),
                ("issue_link_child", "owner/repo:issue/4/sub_issue/12345"),
            )
            for index, (effect, target) in enumerate(cases):
                with self.subTest(effect=effect):
                    version = f"{index + 1:064x}"
                    request = gate.request("attempt-01", effect, target, version)
                    self.assertEqual("autopilot", request["status"])
                    with self.assertRaisesRegex(ConversationError, "another issue"):
                        gate.request("attempt-01", effect, target.replace("issue/4/", "issue/5/"), version)
                    with self.assertRaisesRegex(ConversationError, "does not match"):
                        gate.authorize("autopilot", "attempt-01", effect, target, "f" * 64)
                    if effect == "issue_link_child":
                        set_enabled(root, 4, False)
                        with self.assertRaisesRegex(ConversationError, "disabled"):
                            gate.authorize("autopilot", "attempt-01", effect, target, version)
                    else:
                        self.assertEqual("autopilot", gate.authorize(
                            "autopilot", "attempt-01", effect, target, version)["source"])
                        gate.complete("autopilot", "attempt-01", effect, target, version)

    def test_derived_child_grant_requires_completed_link_and_parent_remains_revocable(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / ".ai-evo").mkdir()
            work = root / ".ai-evo-work"
            parent_dir, child_dir = work / "issue-4", work / "issue-5"
            for path, issue in ((parent_dir, 4), (child_dir, 5)):
                (path / "attempt-01").mkdir(parents=True)
                (path / "issue-metadata.json").write_text(json.dumps({
                    "schema_version": 1, "issue": issue, "repository": "owner/repo",
                    "assignees": ["alice"]}))
            relation = {"schema_version": 1, "issue": 4, "parent": None, "trunk": "main",
                        "children": [{"id": "S1", "issue": 5}]}
            (parent_dir / "issue-relations.json").write_text(json.dumps(relation))
            (child_dir / "issue-relations.json").write_text(json.dumps({
                "schema_version": 1, "issue": 5, "parent": {"issue": 4},
                "trunk": None, "children": []}))
            digest = hashlib.sha256(json.dumps(
                relation, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
            set_enabled(root, 4, True, goal="draft-pr")
            gate = RemoteEffectGate(root, work, 4)
            target, version = "owner/repo:issue/4/sub_issue/12345", "a" * 64
            requested = gate.request("attempt-01", "issue_link_child", target, version)
            with self.assertRaisesRegex(AutopilotDenied, "link_receipt_missing"):
                derive_child(root, 4, "attempt-01", 5, "attempt-01", "S1", 12345,
                             requested["request_id"], version, digest)
            gate.authorize("autopilot", "attempt-01", "issue_link_child", target, version)
            gate.complete("autopilot", "attempt-01", "issue_link_child", target, version)
            with self.assertRaisesRegex(AutopilotDenied, "link_receipt_mismatch"):
                derive_child(root, 4, "attempt-01", 5, "attempt-01", "S1", 99999,
                             "autopilot", version, digest)
            grant = derive_child(root, 4, "attempt-01", 5, "attempt-01", "S1", 12345,
                                 "autopilot", version, digest)
            self.assertTrue(grant["enabled"])
            cli = subprocess.run([sys.executable, "-m", "ai_evo_skills.cli", "work", "autopilot",
                                  "derive-child", "--parent", "4", "--parent-attempt", "attempt-01",
                                  "--child", "5", "--child-attempt", "attempt-01", "--item-id", "S1",
                                  "--github-id", "12345", "--link-request-id", "autopilot",
                                  "--link-resource-version", version, "--relation-digest", digest],
                                 cwd=root, text=True, capture_output=True)
            self.assertEqual(0, cli.returncode, cli.stderr)
            self.assertTrue(json.loads(cli.stdout)["enabled"])
            self.assertTrue(phase_status(root, 5, "attempt-01")["ready"])
            self.assertTrue(require_operation(root, 5, "attempt-01", "push_branch", 5))
            child_gate = RemoteEffectGate(root, work, 5)
            child_target = "owner/repo:refs/heads/feature"
            self.assertEqual("autopilot", child_gate.request(
                "attempt-01", "push_branch", child_target, "b" * 64)["status"])
            set_enabled(root, 4, False)
            self.assertEqual("parent_disabled", status(root, 5)["reason"])
            with self.assertRaisesRegex(ConversationError, "parent_disabled"):
                child_gate.authorize("autopilot", "attempt-01", "push_branch", child_target, "b" * 64)
            set_enabled(root, 4, True, goal="draft-pr")
            self.assertEqual("parent_disabled", status(root, 5)["reason"])
            with self.assertRaisesRegex(AutopilotDenied, "child_grant_conflict"):
                derive_child(root, 4, "attempt-01", 5, "attempt-01", "S1", 12345,
                             "autopilot", version, digest)
            self.assertEqual("completed", complete_attempt(root, 5)["reason"])
            self.assertFalse(status(root, 5)["enabled"])

    def test_delivery_status_distinguishes_local_event_from_receipt(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / ".ai-evo").mkdir()
            work = root / ".ai-evo-work"
            work.mkdir()
            event = append(root, 4, "issue-4/attempt-01/04", "acme-recipe-04", "",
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
            later = append(root, 4, "issue-4/attempt-01/04", "acme-recipe-04", "",
                           "Work resumed", "progress", "resume-1")
            (state_dir / "state.json").write_text(json.dumps({
                "schema_version": 1, "issue": 4,
                "delivery": {"last_sequence": later["sequence"], "last_event_id": "resume-1",
                             "last_message_id": "12345678901234569"}}))
            self.assertEqual("not_individually_confirmed",
                             activity_delivery_status(work, 4, "wait-1")["delivery"])
            append(root, 4, "issue-4/attempt-01/05", "acme-recipe-05", "",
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
