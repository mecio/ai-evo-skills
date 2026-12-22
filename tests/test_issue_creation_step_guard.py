"""The pending dialogue gate runs before the recipe's final report step."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import ai_evo_skills.cli
from ai_evo_skills.conversation_skill_runner import execute_resolved_recipe
from ai_evo_skills.issue_creation import _approval_token


class IssueCreationStepGuardTest(unittest.TestCase):
    def run_turn(self, message: str, prior: dict, output: dict) -> list[str]:
        plan = {"flow": {"areas": {"dialogue": ["design_turn"], "closure": ["report"]}},
                "execution": {"steps": [{"id": "design_turn"}, {"id": "report"}]}}
        calls: list[str] = []
        self.calls = calls

        def transition(arguments, *, supplied=None, **_):
            if arguments[1:3] == ("recipe", "plan"):
                return json.dumps(plan)
            results = supplied["results"]
            if len(results) < 2:
                return json.dumps({"status": "ready", "step": plan["execution"]["steps"][len(results)]})
            return json.dumps({"status": "complete", "output": json.dumps(output)})

        def execute(step, *_):
            calls.append(step["id"])
            return json.dumps(output)

        guard = {"kind": "issue-creation-dialogue", "area": "dialogue",
                 "prior": prior, "message": message}
        with tempfile.TemporaryDirectory() as temporary, \
             patch("ai_evo_skills.conversation_skill_runner._call", side_effect=transition), \
             patch("ai_evo_skills.conversation_skill_runner._execute_step", side_effect=execute), \
             patch("ai_evo_skills.cli.validated_context", return_value=SimpleNamespace()), \
             patch("ai_evo_skills.cli.catalog_skill_role", return_value="save-worklog"):
            execute_resolved_recipe("project-recipe-create-issue", "claude", {},
                                    Path(temporary), 10, post_step_guard=guard)
        return calls

    def test_exact_draft_confirmation_reaches_report(self):
        context = {"schema_version": 1, "stage": "draft-review", "facts": [],
                   "title": "A title", "body": "A body", "assignees": ["alice"],
                   "text_approved": False}
        prior = {"context": context, "draft_id": "a" * 32,
                 "repository": "owner/repo", "session_name": "pending-session"}
        approved = {**context, "stage": "creation-approval", "text_approved": True}
        output = {"schema_version": 1, "status": "creation-approval",
                  "response": "Authorize creation", "draft_context": approved,
                  "approved_draft": None}
        self.assertEqual(["design_turn", "report"], self.run_turn(
            "/confirm-draft " + _approval_token(prior), prior, output))

    def test_changed_draft_stops_before_report(self):
        context = {"schema_version": 1, "stage": "draft-review", "facts": [],
                   "title": "A title", "body": "A body", "assignees": ["alice"],
                   "text_approved": False}
        prior = {"context": context, "draft_id": "a" * 32,
                 "repository": "owner/repo", "session_name": "pending-session"}
        approved = {**context, "stage": "creation-approval", "body": "Changed",
                    "text_approved": True}
        output = {"schema_version": 1, "status": "creation-approval",
                  "response": "Authorize creation", "draft_context": approved,
                  "approved_draft": None}
        with self.assertRaisesRegex(RuntimeError, "pending dialogue gate rejected"):
            self.run_turn("/confirm-draft " + _approval_token(prior), prior, output)
        self.assertEqual(["design_turn"], self.calls)

    def test_creation_authorization_reaches_report_on_same_digest(self):
        context = {"schema_version": 1, "stage": "creation-approval", "facts": [],
                   "title": "A title", "body": "A body", "assignees": ["alice"],
                   "text_approved": True}
        prior = {"context": context, "draft_id": "a" * 32,
                 "repository": "owner/repo", "session_name": "pending-session"}
        ready = {**context, "stage": "ready"}
        output = {"schema_version": 1, "status": "ready", "response": "Creating issue",
                  "draft_context": ready, "approved_draft": {
                      "schema_version": 1, "title": context["title"],
                      "body": context["body"], "assignees": context["assignees"],
                      "creation_authorized": True}}
        self.assertEqual(["design_turn", "report"], self.run_turn(
            "/confirm-create " + _approval_token(prior), prior, output))


if __name__ == "__main__":
    unittest.main()
