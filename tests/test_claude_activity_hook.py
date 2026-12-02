from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from ai_evo_skills.activity import make_context
from ai_evo_skills.claude_activity_hook import HOOK_COMMAND, bind, handle, install
from ai_evo_skills.discord_publisher import DiscordPublisher
from test_discord_publisher import FakeDiscord


class ClaudeActivityHookTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        (self.root / ".ai-evo").mkdir()
        (self.root / ".ai-evo-work").mkdir()

    def tearDown(self):
        self.temporary.cleanup()

    def events(self, issue):
        path = self.root / f".ai-evo-work/issue-{issue}/activity/events.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def bind(self, native_session, issue):
        context = make_context(issue, f"issue-{issue}/attempt-01/step", "acme-recipe-work", "work",
                               "acme-cmd-work")
        bind(self.root, native_session, context["note_context"])

    def hook(self, native_session, event, *, command="true"):
        handle({"cwd": str(self.root), "session_id": native_session, "hook_event_name": event,
                "tool_name": "Bash", "tool_input": {"command": command}})

    def test_permission_wait_and_tool_completion_use_the_bound_issue(self):
        self.bind("claude-one", 42)
        self.bind("claude-two", 43)
        self.hook("claude-one", "PermissionRequest")
        self.hook("claude-one", "PostToolUse")
        self.assertEqual(["waiting", "progress"], [event["status"] for event in self.events(42)])
        self.assertEqual([], self.events(43))
        self.assertEqual(2, len({event["event_id"] for event in self.events(42)}))
        self.hook("claude-one", "PostToolUse")
        self.assertEqual(2, len(self.events(42)))

    def test_unbound_session_is_ignored_and_session_end_closes_wait(self):
        self.bind("claude-one", 42)
        self.hook("claude-other", "PermissionRequest")
        self.assertEqual([], self.events(42))
        self.hook("claude-one", "PermissionRequest")
        with self.assertRaisesRegex(ValueError, "approval is pending"):
            self.bind("claude-one", 43)
        self.hook("claude-one", "SessionEnd")
        self.assertEqual(["waiting", "progress"], [event["status"] for event in self.events(42)])
        self.assertEqual([], self.events(43))

    def test_does_not_publish_command_text_or_tool_output(self):
        self.bind("claude-one", 42)
        self.hook("claude-one", "PermissionRequest", command="echo secret-value")
        self.hook("claude-one", "PostToolUseFailure", command="echo secret-value")
        self.assertNotIn("secret-value", json.dumps(self.events(42)))

    def test_denied_permission_is_closed_after_tool_batch(self):
        self.bind("claude-one", 42)
        self.hook("claude-one", "PermissionRequest")
        self.hook("claude-one", "PostToolBatch")
        self.assertEqual(["waiting", "progress"], [event["status"] for event in self.events(42)])

    def test_install_preserves_existing_hooks_and_is_idempotent(self):
        directory = self.root / ".claude"
        directory.mkdir()
        settings = directory / "settings.local.json"
        settings.write_text(json.dumps({"model": "sonnet", "hooks": {"PreToolUse": [{"hooks": []}]}}))
        self.assertTrue(install(self.root))
        updated = json.loads(settings.read_text())
        self.assertEqual("sonnet", updated["model"])
        self.assertEqual({"hooks": []}, updated["hooks"]["PreToolUse"][0])
        self.assertEqual(HOOK_COMMAND, updated["hooks"]["PermissionRequest"][0]["hooks"][0]["command"])
        self.assertFalse(install(self.root))

    def test_nested_working_directory_binds_to_worktree_root(self):
        nested = self.root / "src"
        nested.mkdir()
        context = make_context(42, "issue-42/attempt-01/step", "acme-recipe-work", "work", "acme-cmd-work")
        bind(nested, "claude-one", context["note_context"])
        self.hook("claude-one", "PermissionRequest")
        self.assertEqual("waiting", self.events(42)[0]["status"])

    def test_bound_session_follows_worktrees_with_shared_worklog(self):
        self.bind("claude-one", 42)
        sibling = self.root / "other-worktree"
        sibling.mkdir()
        (sibling / ".ai-evo").symlink_to(self.root / ".ai-evo")
        (sibling / ".ai-evo-work").symlink_to(self.root / ".ai-evo-work")
        handle({"cwd": str(sibling), "session_id": "claude-one", "hook_event_name": "Stop",
                "last_assistant_message": "Confermi questo push?"})
        self.assertEqual("waiting", self.events(42)[0]["status"])
        handle({"cwd": str(sibling), "session_id": "claude-one", "hook_event_name": "UserPromptSubmit",
                "prompt": "Sì"})
        self.assertEqual(["waiting", "progress"], [event["status"] for event in self.events(42)])

    def test_existing_claude_binding_moves_to_integration_sessions(self):
        self.bind("claude-one", 42)
        worklog = self.root / ".ai-evo-work"
        current = worklog / "integrations/sessions/claude"
        legacy = worklog / "claude-activity"
        current.rename(legacy)

        self.hook("claude-one", "PermissionRequest")

        self.assertFalse(legacy.exists())
        self.assertTrue((current / "claude-one.json").is_file())
        self.assertEqual("waiting", self.events(42)[0]["status"])

    def test_cli_install_bind_and_hook_from_claude_session(self):
        command = [sys.executable, "-m", "ai_evo_skills.cli", "work", "activity"]
        installed = subprocess.run([*command, "install-claude-hooks"], cwd=self.root,
                                   capture_output=True, text=True)
        self.assertEqual(0, installed.returncode, installed.stderr)
        context = make_context(42, "issue-42/attempt-01/step", "acme-recipe-work", "work", "acme-cmd-work")
        environment = {**os.environ, "CLAUDE_CODE_SESSION_ID": "claude-one"}
        bound = subprocess.run([*command, "bind-claude", "--context", context["note_context"]],
                               cwd=self.root, env=environment, capture_output=True, text=True)
        self.assertEqual(0, bound.returncode, bound.stderr)
        payload = {"cwd": str(self.root), "session_id": "claude-one", "hook_event_name": "PermissionRequest",
                   "tool_name": "Bash", "tool_input": {"command": "true"}}
        observed = subprocess.run([*command, "claude-hook"], cwd=self.root,
                                  input=json.dumps(payload), capture_output=True, text=True)
        self.assertEqual(0, observed.returncode, observed.stderr)
        self.assertEqual("waiting", self.events(42)[0]["status"])

    def test_wait_and_end_reach_discord_publisher(self):
        self.bind("claude-one", 42)
        self.hook("claude-one", "PermissionRequest")
        self.hook("claude-one", "PostToolBatch")
        work = self.root / ".ai-evo-work"
        config = work / "discord"
        config.mkdir()
        (config / "config.json").write_text(json.dumps({
            "schema_version": 1, "enabled": True, "channel_id": "200000000000000000",
        }))
        client = FakeDiscord()
        report = DiscordPublisher(work, client, title_resolver=lambda issue: "Test issue").process_once()
        self.assertEqual((2, []), (report["sent"], report["errors"]))
        messages = next(iter(client.messages.values()))
        self.assertIn("· waiting", messages[0]["content"])
        self.assertIn("wait ended", messages[1]["content"])

    def test_claude_plan_result_binds_issue_without_manual_command(self):
        context = make_context(42, "issue-42/attempt-01/step", "acme-recipe-work", "work", "acme-cmd-work")
        handle({"cwd": str(self.root), "session_id": "claude-one", "hook_event_name": "PostToolUse",
                "tool_name": "Bash", "tool_input": {"command": ".ai-evo/bin/ai-evo-skills runtime recipe advance"},
                "tool_response": {"stdout": json.dumps({"status": "ready", "step": {"activity": context}})}})
        self.hook("claude-one", "PermissionRequest")
        self.assertEqual("waiting", self.events(42)[0]["status"])

    def test_unrelated_json_output_cannot_bind_a_session(self):
        context = make_context(42, "issue-42/attempt-01/step", "acme-recipe-work", "work", "acme-cmd-work")
        handle({"cwd": str(self.root), "session_id": "claude-one", "hook_event_name": "PostToolUse",
                "tool_name": "Bash", "tool_input": {"command": "echo untrusted"},
                "tool_response": {"stdout": json.dumps({"activity": context})}})
        self.hook("claude-one", "PermissionRequest")
        self.assertEqual([], self.events(42))

    def test_recipe_prompt_binds_issue_before_workspace_question(self):
        handle({"cwd": str(self.root), "session_id": "claude-one", "hook_event_name": "UserPromptSubmit",
                "prompt": "/acme-recipe-04-implement-github-issue 12543"})
        question = {"cwd": str(self.root), "session_id": "claude-one", "hook_event_name": "PreToolUse",
                    "tool_name": "AskUserQuestion", "tool_use_id": "tool-1",
                    "tool_input": {"questions": [{"header": "Workspace", "question": "Which workspace?"}]}}
        handle(question)
        self.assertEqual("waiting", self.events(12543)[0]["status"])
        self.assertIn("Workspace", self.events(12543)[0]["activity"])
        handle({**question, "hook_event_name": "PermissionRequest"})
        self.assertEqual(1, len(self.events(12543)))
        handle({**question, "hook_event_name": "PostToolUse",
                "tool_input": {**question["tool_input"], "answers": {"Which workspace?": "current"}}})
        self.assertEqual(["waiting", "progress"], [event["status"] for event in self.events(12543)])

    def test_plan_approval_is_waiting_and_ambiguous_prompt_does_not_bind(self):
        handle({"cwd": str(self.root), "session_id": "claude-one", "hook_event_name": "UserPromptSubmit",
                "prompt": "Work on issues 12543 and 12820"})
        self.hook("claude-one", "PermissionRequest")
        self.assertEqual([], self.events(12543))
        handle({"cwd": str(self.root), "session_id": "claude-one", "hook_event_name": "UserPromptSubmit",
                "prompt": "/acme-recipe-04-implement-github-issue issue=12543"})
        handle({"cwd": str(self.root), "session_id": "claude-one", "hook_event_name": "PreToolUse",
                "tool_name": "ExitPlanMode", "tool_input": {}, "tool_use_id": "tool-2"})
        self.assertIn("plan approval", self.events(12543)[0]["activity"])

    def test_notification_covers_permission_prompt_without_permission_request(self):
        self.bind("claude-one", 42)
        notification = {"cwd": str(self.root), "session_id": "claude-one", "hook_event_name": "Notification",
                        "notification_type": "permission_prompt", "message": "Sensitive command text"}
        handle(notification)
        handle(notification)
        self.assertEqual(1, len(self.events(42)))
        self.assertNotIn("Sensitive command text", self.events(42)[0]["activity"])
        self.hook("claude-one", "PostToolBatch")
        self.assertEqual(["waiting", "progress"], [event["status"] for event in self.events(42)])

    def test_final_confirmation_question_waits_until_next_user_prompt(self):
        self.bind("claude-one", 12543)
        question = {"cwd": str(self.root), "session_id": "claude-one", "hook_event_name": "Stop",
                    "last_assistant_message": "Push da confermare\n\nConfermi questo push?"}
        handle(question)
        handle(question)
        self.assertEqual(["waiting"], [event["status"] for event in self.events(12543)])
        self.assertNotIn("Confermi questo push?", json.dumps(self.events(12543)))
        self.assertIn("response requested", self.events(12543)[0]["activity"])
        handle({"cwd": str(self.root), "session_id": "claude-one", "hook_event_name": "UserPromptSubmit",
                "prompt": "confermo, esegui il push"})
        self.assertEqual(["waiting", "progress"], [event["status"] for event in self.events(12543)])

    def test_final_statement_does_not_wait_and_new_recipe_prompt_rebinds(self):
        self.bind("claude-one", 42)
        handle({"cwd": str(self.root), "session_id": "claude-one", "hook_event_name": "Stop",
                "last_assistant_message": "Push completato."})
        self.assertEqual([], self.events(42))
        handle({"cwd": str(self.root), "session_id": "claude-one", "hook_event_name": "Stop",
                "last_assistant_message": "Do you want me to push?"})
        handle({"cwd": str(self.root), "session_id": "claude-one", "hook_event_name": "UserPromptSubmit",
                "prompt": "/acme-recipe-04-implement-github-issue 12543"})
        self.assertEqual(["waiting", "progress"], [event["status"] for event in self.events(42)])
        self.hook("claude-one", "PermissionRequest")
        self.assertEqual("waiting", self.events(12543)[0]["status"])
