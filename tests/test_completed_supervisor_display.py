"""Final supervisor evidence must supersede stale conversation handoffs."""
from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock

from ai_evo_skills.conversation_activity_status import completed_supervisor_summary, workflow_status
from ai_evo_skills.conversation_models import ChannelRef, InboundMessage
from ai_evo_skills.conversation_progress import station_progress
from ai_evo_skills.conversation_service import ConversationConfig, ConversationService
from ai_evo_skills.conversation_store import IssueConversationStore
from progression_fixture import write_progression


class CompletedSupervisorDisplayTest(unittest.TestCase):
    def test_completed_stack_run_supersedes_stale_status_question_and_progress_hint(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            issue = root / "issue-42"
            (issue / "attempt-01").mkdir(parents=True)
            write_progression(root)
            run = issue / "supervisor/runs/run-018"
            run.mkdir(parents=True)
            (issue / "supervisor/state.json").write_text(json.dumps({
                "schema_version": 1, "issue": 42, "current_assignment": "run-018",
                "status": "completed", "profile": "supervised-draft-prs"}))
            (run / "assignment.json").write_text(json.dumps({
                "schema_version": 1, "issue": 42, "assignment_id": "run-018",
                "status": "completed", "profile": "supervised-draft-prs",
                "outcome": "completed-draft-prs"}))
            (run / "run.json").write_text(json.dumps({
                "schema_version": 1, "assignment_id": "run-018", "status": "completed",
                "final_summary": "final-summary.json", "events": 0}))
            (run / "final-summary.json").write_text(json.dumps({
                "schema_version": 1, "issue": 42, "profile": "supervised-draft-prs",
                "status": "completed-draft-prs", "github_stack_number": 12955,
                "pull_requests": [{"number": 12953}, {"number": 12954}],
                "evidence": {"github-stack-linked": True}, "missing_requirements": [],
                "policy_violations": [], "open_decisions": []}))
            store = IssueConversationStore(root, 42)
            store.set_supervisor_notice("old recipe 08 handoff", waiting=True,
                                        profile="supervised-draft-prs")
            service = ConversationService(root, root / "identities.json",
                                          ConversationConfig("chat", "supervise", "codex"), Mock())
            message = InboundMessage(ChannelRef("discord", "thread"), "status", "alice",
                                     "/status", datetime.now(timezone.utc).isoformat(), language="it")
            self.assertIsNone(service._current_supervisor_notice(store))
            self.assertEqual("", service._status_recovery_hint(
                store, store.snapshot(), message, is_assignee=True))
            status = workflow_status(root, 42, "it")
            self.assertIn("run-018 completato", status)
            self.assertIn("Stack GitHub #12955: PR draft #12953 → #12954", status)
            self.assertNotIn("in corso", status)
            progress = station_progress(issue, 42, "it", project=root)
            self.assertIn("run-018 completato", progress)
            self.assertIn("Stack GitHub #12955", progress)
            final_path = run / "final-summary.json"
            invalid = json.loads(final_path.read_text())
            invalid["evidence"]["github-stack-linked"] = False
            final_path.write_text(json.dumps(invalid))
            self.assertIsNone(completed_supervisor_summary(root, 42))


if __name__ == "__main__":
    unittest.main()
