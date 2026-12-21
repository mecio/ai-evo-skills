from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ai_evo_skills.conversation_models import ConversationError
from ai_evo_skills.conversation_plan_validation import (inspect_plan_validation, plan_validation_script,
                                                        report_plan, validate_plan, preflight_plan_revision,
                                                        preflight_plan_content)
from ai_evo_skills.conversation_progress import current_plan_validation


HASH = "a" * 64
ANALYSIS = "b" * 64
BREAKDOWN = "c" * 64


class ConversationPlanValidationTest(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.project = Path(temporary.name)
        config = self.project / ".ai-evo-prj/skills/config/conversation-routing.yaml"
        config.parent.mkdir(parents=True)
        config.write_text("schema_version: 1\nhandoffs:\n"
                          "  plan_validation: {kind: local-script, "
                          "path: scripts/demo-plan-validation, protocol: 1}\n")
        self.script = self.project / ".ai-evo-prj/scripts/demo-plan-validation"
        self.script.parent.mkdir(parents=True)
        self.script.write_text("#!/bin/sh\n")
        self.script.chmod(0o755)

    @staticmethod
    def inspection(status: str) -> dict:
        return {"schema_version": 1, "issue": 42, "attempt": 2,
                "plan_sha256": HASH, "analysis_sha256": ANALYSIS,
                "breakdown_sha256": BREAKDOWN,
                "validation": {"status": status, "message": status}}

    def test_authenticated_actor_and_fresh_receipt(self) -> None:
        calls = []

        def run(argv, **kwargs):
            calls.append(argv)
            if argv[1] == "approve":
                return SimpleNamespace(returncode=0, stderr="", stdout=json.dumps({
                    "schema_version": 1, "status": "approved", "issue": 42, "attempt": 2,
                    "plan_sha256": HASH, "analysis_sha256": ANALYSIS,
                    "breakdown_sha256": BREAKDOWN, "actor": "alice", "approved_at": "now"}))
            status = "required" if len(calls) == 1 else "approved"
            return SimpleNamespace(returncode=0, stderr="", stdout=json.dumps(self.inspection(status)))

        with patch("ai_evo_skills.conversation_plan_validation.subprocess.run", side_effect=run):
            result = validate_plan(self.project, self.project, 42, HASH, "alice")
        self.assertFalse(result["already_approved"])
        self.assertEqual("alice", calls[1][-1])
        self.assertEqual(["inspect", "approve", "inspect"], [call[1] for call in calls])

    def test_inspection_reports_current_status_without_approval(self) -> None:
        for status in ("approved", "stale"):
            with self.subTest(status=status), patch(
                    "ai_evo_skills.conversation_plan_validation.subprocess.run",
                    return_value=SimpleNamespace(returncode=0, stderr="",
                                                 stdout=json.dumps(self.inspection(status)))) as run:
                self.assertEqual(status, inspect_plan_validation(
                    self.project, self.project, 42)["validation"]["status"])
                self.assertEqual("inspect", run.call_args.args[0][1])

    def test_revision_preflight_validates_project_json(self) -> None:
        config = self.project / ".ai-evo-prj/skills/config/conversation-routing.yaml"
        config.write_text(config.read_text() +
                          "  plan_revision_preflight: {kind: local-script, "
                          "path: scripts/demo-plan-validation, protocol: 1}\n")
        response = {"issue": 42, "status": "clarification-required", "reason": "Different base",
                    "response": "Select the recorded base."}
        with patch("ai_evo_skills.conversation_plan_validation.subprocess.run",
                   return_value=SimpleNamespace(returncode=0, stderr="", stdout=json.dumps(response))) as run:
            self.assertEqual(response, preflight_plan_revision(
                self.project, self.project, 42, HASH, {"base_branch": "main"}))
        self.assertEqual(["check", "--issue", "42", "--expected-sha256", HASH,
                          "--base-branch", "main"], run.call_args.args[0][1:])

    def test_content_preflight_checks_both_digests_and_project_response(self) -> None:
        config = self.project / ".ai-evo-prj/skills/config/conversation-routing.yaml"
        config.write_text(config.read_text() +
                          "  plan_content_preflight: {kind: local-script, "
                          "path: scripts/demo-plan-validation, protocol: 1}\n")
        json_digest = "d" * 64
        ready = {"issue": 42, "status": "ready", "markdown_sha256": HASH,
                 "plan_json_sha256": json_digest}
        with patch("ai_evo_skills.conversation_plan_validation.subprocess.run",
                   return_value=SimpleNamespace(returncode=0, stderr="", stdout=json.dumps(ready))) as run:
            self.assertEqual(ready, preflight_plan_content(
                self.project, self.project, 42, HASH, json_digest))
        self.assertEqual(["check", "--issue", "42", "--expected-sha256", HASH,
                          "--plan-json-sha256", json_digest], run.call_args.args[0][1:])
        wrong = {**ready, "plan_json_sha256": "e" * 64}
        with patch("ai_evo_skills.conversation_plan_validation.subprocess.run",
                   return_value=SimpleNamespace(returncode=0, stderr="", stdout=json.dumps(wrong))):
            with self.assertRaisesRegex(ConversationError, "invalid schema"):
                preflight_plan_content(self.project, self.project, 42, HASH, json_digest)
        blocked = {"issue": 42, "status": "clarification-required", "reason": "source-conflict",
                   "response": "Correct the plan and validate its new digest."}
        with patch("ai_evo_skills.conversation_plan_validation.subprocess.run",
                   return_value=SimpleNamespace(returncode=0, stderr="", stdout=json.dumps(blocked))):
            self.assertEqual(blocked, preflight_plan_content(
                self.project, self.project, 42, HASH, json_digest))

    def test_content_preflight_invokes_configured_project_script(self) -> None:
        config = self.project / ".ai-evo-prj/skills/config/conversation-routing.yaml"
        config.write_text(config.read_text() +
                          "  plan_content_preflight: {kind: local-script, "
                          "path: scripts/demo-plan-validation, protocol: 1}\n")
        self.script.write_text("#!/usr/bin/env python3\n"
                               "import json, sys\n"
                               "args = sys.argv[1:]\n"
                               "assert args[:4] == ['check', '--issue', '42', '--expected-sha256']\n"
                               "assert args[5] == '--plan-json-sha256'\n"
                               "print(json.dumps({'issue': 42, 'status': 'ready', "
                               "'markdown_sha256': args[4], 'plan_json_sha256': args[6]}))\n")
        result = preflight_plan_content(self.project, self.project, 42, HASH, "d" * 64)
        self.assertEqual("ready", result["status"])

    def test_progress_uses_verified_issue_context_and_drops_unavailable_validation(self) -> None:
        contexts = Mock(project=self.project)
        contexts.bound_issue.return_value = {"coordinator_root": str(self.project)}
        approved = self.inspection("approved")
        with patch("ai_evo_skills.conversation_progress.inspect_plan_validation", return_value=approved):
            self.assertEqual(approved, current_plan_validation(contexts, 42))
        contexts.bound_issue.assert_called_with(42, migrate=False)
        with patch("ai_evo_skills.conversation_progress.inspect_plan_validation",
                   side_effect=ConversationError("stale or unavailable")):
            self.assertIsNone(current_plan_validation(contexts, 42))

    def test_v2_approves_json_digest_and_preserves_markdown_digest(self) -> None:
        json_digest = "d" * 64
        before = {"schema_version": 2, "issue": 42, "attempt": 2,
                  "markdown_sha256": HASH, "plan_json_sha256": json_digest,
                  "analysis_sha256": ANALYSIS, "breakdown_sha256": BREAKDOWN,
                  "validation": {"status": "required", "message": "required"}}
        after = {**before, "validation": {"status": "approved", "message": "approved"}}
        receipt = {key: before[key] for key in ("schema_version", "issue", "attempt",
                   "markdown_sha256", "plan_json_sha256", "analysis_sha256", "breakdown_sha256")}
        receipt.update(status="approved", actor="alice", approved_at="now",
                       plan_json_path="/work/implementation-plan.json")
        responses = [before, receipt, after]
        with patch("ai_evo_skills.conversation_plan_validation.subprocess.run",
                   side_effect=[SimpleNamespace(returncode=0, stderr="", stdout=json.dumps(item))
                                for item in responses]) as run:
            result = validate_plan(self.project, self.project, 42, json_digest, "alice")
        self.assertEqual(json_digest, result["plan_sha256"])
        self.assertIn("--plan-json-sha256", run.call_args_list[1].args[0])
        with patch("ai_evo_skills.conversation_plan_validation.subprocess.run",
                   return_value=SimpleNamespace(returncode=0, stderr="", stdout=json.dumps(before))):
            with self.assertRaisesRegex(ConversationError, "digest"):
                validate_plan(self.project, self.project, 42, HASH, "alice")

    def test_v2_stale_approval_can_be_replaced_for_current_digest(self) -> None:
        json_digest = "d" * 64
        before = {"schema_version": 2, "issue": 42, "attempt": 2,
                  "markdown_sha256": HASH, "plan_json_sha256": json_digest,
                  "analysis_sha256": ANALYSIS, "breakdown_sha256": BREAKDOWN,
                  "validation": {"status": "stale", "message": "previous approval"}}
        receipt = {key: before[key] for key in ("schema_version", "issue", "attempt",
                   "markdown_sha256", "plan_json_sha256", "analysis_sha256", "breakdown_sha256")}
        receipt.update(status="approved", actor="alice", approved_at="now",
                       plan_json_path="/work/implementation-plan.json")
        after = {**before, "validation": {"status": "approved", "message": "approved"}}
        responses = [before, receipt, after]
        with patch("ai_evo_skills.conversation_plan_validation.subprocess.run",
                   side_effect=[SimpleNamespace(returncode=0, stderr="", stdout=json.dumps(item))
                                for item in responses]) as run:
            result = validate_plan(self.project, self.project, 42, json_digest, "alice")
        self.assertFalse(result["already_approved"])
        self.assertEqual(["inspect", "approve", "inspect"],
                         [call.args[0][1] for call in run.call_args_list])

    def test_stale_and_digest_mismatch_never_approve(self) -> None:
        for status, digest in (("stale", HASH), ("required", "d" * 64)):
            with self.subTest(status=status, digest=digest):
                with patch("ai_evo_skills.conversation_plan_validation.subprocess.run",
                           return_value=SimpleNamespace(returncode=0, stderr="",
                                                        stdout=json.dumps(self.inspection(status)))) as run:
                    with self.assertRaises(ConversationError):
                        validate_plan(self.project, self.project, 42, digest, "alice")
                self.assertEqual(1, run.call_count)

    def test_rejects_receipt_for_another_actor(self) -> None:
        wrong = {"schema_version": 1, "status": "approved", "issue": 42, "attempt": 2,
                 "plan_sha256": HASH, "analysis_sha256": ANALYSIS,
                 "breakdown_sha256": BREAKDOWN, "actor": "someone-else", "approved_at": "now"}
        responses = [self.inspection("required"), wrong]
        with patch("ai_evo_skills.conversation_plan_validation.subprocess.run",
                   side_effect=[SimpleNamespace(returncode=0, stderr="", stdout=json.dumps(item))
                                for item in responses]) as run:
            with self.assertRaisesRegex(ConversationError, "receipt"):
                validate_plan(self.project, self.project, 42, HASH, "alice")
        self.assertEqual(2, run.call_count)

    def test_rejects_unsafe_script_mapping(self) -> None:
        self.script.unlink()
        self.script.symlink_to("/bin/true")
        with self.assertRaisesRegex(ConversationError, "unsafe"):
            plan_validation_script(self.project, self.project)

    def test_plan_report_uses_local_script_without_ai(self) -> None:
        index = self.project / ".ai-evo-prj/skills/config/conversation-routing.yaml"
        index.write_text("schema_version: 1\nhandoffs:\n"
                         "  implementation_plan: {kind: local-script, "
                         "path: scripts/demo-plan-validation, protocol: 1}\n")
        report = {"schema_version": 1, "issue": 42, "attempt": 2,
                  "status": "ready", "markdown": "# Plan",
                  "validation": {"status": "required", "message": "Approval needed"}}
        with patch("ai_evo_skills.conversation_plan_validation.subprocess.run",
                   return_value=SimpleNamespace(returncode=0, stderr="", stdout=json.dumps(report))) as run:
            self.assertEqual(report, report_plan(self.project, self.project, 42))
        self.assertEqual([str(self.script), "--issue", "42", "--local-only"], run.call_args.args[0])
        report["markdown"] = "x" * 100_000
        with patch("ai_evo_skills.conversation_plan_validation.subprocess.run",
                   return_value=SimpleNamespace(returncode=0, stderr="", stdout=json.dumps(report))):
            self.assertEqual(100_000, len(report_plan(self.project, self.project, 42)["markdown"]))

    def test_plan_report_accepts_persisted_json_envelope_and_rejects_bad_digest(self) -> None:
        index = self.project / ".ai-evo-prj/skills/config/conversation-routing.yaml"
        index.write_text("schema_version: 1\nhandoffs:\n"
                         "  implementation_plan: {kind: local-script, "
                         "path: scripts/demo-plan-validation, protocol: 1}\n")
        plan = {"schema_version": 1, "issue": 42, "attempt": 2, "plan_sha256": HASH,
                "title": "Ordine", "mode": "single", "context": "php83", "execution_mode": "single",
                "workspace_mode": "isolated", "base_branch": "main", "worktree": "da definire",
                "branch": "da definire", "parent_branch": "main", "work_items": [], "tests": [],
                "decisions": [], "risks": [], "open_questions": []}
        report = {"schema_version": 1, "issue": 42, "attempt": 2, "markdown": "# Plan",
                  "validation": {"status": "required", "message": "Approval needed"}, "plan": plan}
        with patch("ai_evo_skills.conversation_plan_validation.subprocess.run",
                   return_value=SimpleNamespace(returncode=0, stderr="", stdout=json.dumps(report))):
            self.assertEqual(plan, report_plan(self.project, self.project, 42)["plan"])
        plan["plan_sha256"] = "invalid"
        with patch("ai_evo_skills.conversation_plan_validation.subprocess.run",
                   return_value=SimpleNamespace(returncode=0, stderr="", stdout=json.dumps(report))):
            with self.assertRaisesRegex(ConversationError, "invalid schema"):
                report_plan(self.project, self.project, 42)


if __name__ == "__main__":
    unittest.main()
