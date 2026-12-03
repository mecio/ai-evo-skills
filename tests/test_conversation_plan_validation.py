from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ai_evo_skills.conversation_models import ConversationError
from ai_evo_skills.conversation_plan_validation import plan_validation_script, validate_plan


HASH = "a" * 64
ANALYSIS = "b" * 64
BREAKDOWN = "c" * 64


class ConversationPlanValidationTest(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.project = Path(temporary.name)
        config = self.project / ".ai-evo-prj/skills/config/conversations.yaml"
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


if __name__ == "__main__":
    unittest.main()
