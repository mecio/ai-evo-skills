from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from ai_evo_skills.conversation_context import ConversationContexts
from ai_evo_skills.conversation_models import ConversationError
from ai_evo_skills.agent_runner import CatalogAgentRunner
from ai_evo_skills.conversation_service import ConversationConfig, ConversationService
from ai_evo_skills.conversation_models import ChannelRef, InboundMessage
from ai_evo_skills.conversation_binding import IssueBinding
from ai_evo_skills.discord_channel import normalize_discord_message
from ai_evo_skills.issue_creation import IssueCreationService


class ConversationContextsTest(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.project = Path(temporary.name) / "workspace"
        self.project.mkdir()
        subprocess.run(("git", "init", "-q"), cwd=self.project, check=True)
        subprocess.run(("git", "-c", "user.name=Test", "-c", "user.email=test@example.test",
                        "commit", "-q", "--allow-empty", "-m", "initial"), cwd=self.project, check=True)
        self.root = Path(temporary.name) / "worklog"
        self.root.mkdir()
        (self.project / ".ai-evo-work").symlink_to(self.root, target_is_directory=True)
        catalog = Path(temporary.name) / "catalog"
        catalog.mkdir()
        (self.project / ".ai-evo-prj").symlink_to(catalog, target_is_directory=True)
        (self.root / "issue-42").mkdir()
        (self.root / "issue-42/issue-metadata.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "repository": "owner/repo", "assignees": ["dev"]}))
        self.contexts = ConversationContexts(self.project, self.root)
        self.candidate = {"context_id": "main", "trunk_ref": "refs/heads/master",
                          "coordinator_root": str(self.project)}

        def probe(*args: str) -> dict:
            if args[0] == "checkout":
                return {"schema_version": 1, "operation": "checkout", "status": "eligible",
                        "reason": None, "repository_common_dir": str(self.contexts.common_dir),
                        "candidate": {"root": str(self.project), "common_dir": str(self.contexts.common_dir),
                                      "context_id": "main", "trunk_ref": "refs/heads/master",
                                      "head_ref": "refs/heads/master", "is_subworktree": False}}
            return {"schema_version": 1, "operation": "evidence", "status": "none",
                    "reason": "no_strong_evidence", "repository_common_dir": str(self.contexts.common_dir),
                    "attempt_resolution": "absent",
                    "subject": {"kind": "issue", "issue": 42, "attempt": None, "session": None},
                    "selected": None, "sources": []}

        patcher = patch.object(self.contexts, "_probe", side_effect=probe)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_issue_requires_explicit_choice_without_evidence(self) -> None:
        self.assertIsNone(self.contexts.bound_issue(42))
        self.assertEqual([self.candidate], self.contexts.candidates())
        selected = self.contexts.choose_issue(42, "main", "dev", "discord:thread")
        self.assertEqual("main", selected["context_id"])
        self.assertEqual(str(self.project), self.contexts.bound_issue(42)["coordinator_root"])
        binding = self.root / "conversations/context/issue-42.json"
        self.assertEqual(0o600, binding.stat().st_mode & 0o777)
        with self.assertRaisesRegex(ConversationError, "unknown or ineligible"):
            self.contexts.choose_issue(42, "other", "dev", "discord:thread")

    def test_guard_distinguishes_unmanaged_unbound_and_verified(self) -> None:
        def verify():
            return self.contexts.verify_issue(42, "", str(self.project), "main", "refs/heads/master")

        self.assertEqual("unmanaged", verify()["status"])
        control = self.root / "issue-42/conversations/control.json"
        control.parent.mkdir()
        control.write_text("{}")
        self.assertEqual("unbound", verify()["status"])
        self.contexts.choose_issue(42, "main", "dev", "discord:thread")
        self.assertEqual("verified", verify()["status"])
        mismatch = self.contexts.verify_issue(42, "", str(self.project), "wrong", "refs/heads/master")
        self.assertEqual("mismatch", mismatch["status"])

    def test_guard_accepts_canonical_padded_attempts(self) -> None:
        self.contexts.choose_issue(42, "main", "dev", "discord:thread")
        issue = self.contexts.verify_issue(
            42, "issue-42/attempt-01/04-implement-attempt-01",
            str(self.project), "main", "refs/heads/master")
        self.assertEqual("verified", issue["status"])
        self.assertEqual(1, issue["subject"]["attempt"])

        draft_id = "a" * 32
        creation = self.root / "conversations/creation"
        creation.mkdir()
        state = creation / "draft.json"
        state.write_text(json.dumps({"draft_id": draft_id}))
        state.chmod(0o600)
        self.contexts.choose_draft(draft_id, "main", "dev", "discord:parent", "owner/repo")
        draft = self.contexts.verify_draft(
            draft_id, "issue-pending/attempt-01/00-create-github-issue",
            str(self.project), "main", "refs/heads/master")
        self.assertEqual("verified", draft["status"])
        self.assertEqual(1, draft["subject"]["attempt"])

    def test_draft_binding_and_promotion_are_idempotent(self) -> None:
        draft_id = "a" * 32
        self.assertIsNone(self.contexts.bound_draft(draft_id))
        self.contexts.choose_draft(draft_id, "main", "dev", "discord:parent", "owner/repo")
        self.assertEqual("main", self.contexts.bound_draft(draft_id)["context_id"])
        first = self.contexts.promote_draft(draft_id, 42, "dev", "discord:parent")
        second = self.contexts.promote_draft(draft_id, 42, "dev", "discord:parent")
        self.assertEqual(first, second)
        self.assertEqual("draft-promotion", json.loads(
            (self.root / "conversations/context/issue-42.json").read_text())["source"])

    def test_agent_runner_uses_selected_linked_worktree(self) -> None:
        subprocess.run(("git", "branch", "other"), cwd=self.project, check=True)
        other = self.project.parent / "other"
        subprocess.run(("git", "worktree", "add", "-q", str(other), "other"),
                       cwd=self.project, check=True)
        fake = self.project / "fake-cli"
        fake.write_text("""#!/usr/bin/env python3
import json, os, sys
if 'plan' in sys.argv:
    print(json.dumps({'with': {'issue': '42'}, 'application': {'mode': 'delegated',
        'executor': 'codex', 'output_contract': {'format': 'json-object',
        'schema': {'type': 'object'}}, 'execution_policy': {'workspace': 'read-only',
        'network': 'disabled'}}}))
else:
    print(json.dumps({'cwd': os.getcwd(),
                      'required': os.environ.get('AI_EVO_CONVERSATION_REQUIRED'),
                      'human_adapter': os.environ.get('AI_EVO_HUMAN_ADAPTER'),
                      'draft_id': os.environ.get('AI_EVO_CONVERSATION_DRAFT_ID')}))
""")
        fake.chmod(0o700)
        runner = CatalogAgentRunner(self.project, executable=(str(fake),))
        result = runner.run("turn-1", "chat", "codex", {"issue": "42", "output_adapter": "cli"},
                            self.root / "artifacts/turn-1", read_only=True,
                            project_root=other, conversation_required=True,
                            conversation_draft_id="a" * 32)
        self.assertEqual(str(other), result.value["cwd"])
        self.assertEqual("1", result.value["required"])
        self.assertEqual("cli", result.value["human_adapter"])
        self.assertEqual("a" * 32, result.value["draft_id"])

    def test_service_blocks_unbound_turn_and_passes_bound_checkout(self) -> None:
        agent = MagicMock()
        agent.run.return_value = {"status": "answered"}
        service = ConversationService(self.root, self.root / "identities.json",
                                      ConversationConfig("chat", "supervisor", "codex"),
                                      agent, self.contexts)
        store = MagicMock()
        store.issue = 42
        store.state_dir = self.root / "issue-42/conversations"
        store.cancel_request.return_value = None
        store.ai_adapter.return_value = "codex"
        message = InboundMessage(ChannelRef("discord", "thread"), "1", "user", "Question",
                                 "2026-12-01T10:00:00Z")
        with self.assertRaisesRegex(ConversationError, "Scegli il contesto"):
            service._run(store, message, "dev", "chat", {}, read_only=True)
        store.start_work.assert_not_called()
        self.contexts.choose_issue(42, "main", "dev", "discord:thread")
        service._run(store, message, "dev", "chat", {}, read_only=True)
        self.assertEqual(self.project, agent.run.call_args.kwargs["project_root"])
        self.assertTrue(agent.run.call_args.kwargs["conversation_required"])

    def test_discord_branch_only_run_requires_context_before_ai(self) -> None:
        (self.project / ".ai-evo").mkdir()
        private = self.root / "conversations"
        private.mkdir(mode=0o700, exist_ok=True)
        identities = private / "identities.json"
        identities.write_text(json.dumps({"schema_version": 1, "identities": [{
            "developer_id": "dev", "display_name": "Dev", "github_login": "dev",
            "git_emails": [], "git_names": [], "external_accounts": [
                {"adapter": "discord", "external_user_id": "user-1"}],
            "role": "developer", "enabled": True, "can_create_issue": False,
            "repository_allowlist": ["owner/repo"]}]}))
        identities.chmod(0o600)
        agent = MagicMock()
        agent.run.return_value = {"status": "completed-branch-only", "issue": 42,
                                  "profile": "supervised-branch-only", "reason": "Branches published."}
        service = ConversationService(self.root, identities,
                                      ConversationConfig("chat", "supervisor", "codex"),
                                      agent, self.contexts)
        binding = IssueBinding(42, self.root / "issue-42", "discord", "thread")

        def send(event: str, text: str):
            message = normalize_discord_message({
                "guild_id": "guild", "channel_id": "thread", "id": event,
                "author": {"id": "user-1", "bot": False}, "content": text,
                "timestamp": "2026-12-01T10:00:00Z"},
                parent_id="parent", guild_id="guild", bot_user_id="bot")
            return service.handle(binding, message)[0]

        self.assertEqual("Select the issue context with /context before continuing.",
                         send("1", "!run supervised-branch-only").text)
        agent.run.assert_not_called()
        self.assertIn("Issue #42 context: main", send("2", "!context main").text)
        self.assertEqual("Branches published.", send("3", "!run supervised-branch-only").text)
        self.assertEqual("supervised-branch-only", agent.run.call_args.args[3]["profile"])
        self.assertEqual(self.project, agent.run.call_args.kwargs["project_root"])
        self.assertTrue(agent.run.call_args.kwargs["conversation_required"])

    def test_creation_binds_draft_before_first_ai_turn(self) -> None:
        agent = MagicMock()
        agent.run.return_value = {"schema_version": 1, "status": "question", "response": "What is needed?",
                                  "draft_context": {"schema_version": 1, "stage": "question", "facts": [],
                                                    "title": None, "body": None, "assignees": [],
                                                    "text_approved": False}, "approved_draft": None}
        config = ConversationConfig("chat", "supervisor", "codex", creation_step_command="design",
                                    creation_command="create", creation_repository="owner/repo")
        (self.root / "conversations").mkdir()
        service = IssueCreationService(self.root, self.root / "identities.json", config, agent,
                                       self.contexts)
        identity = MagicMock(developer_id="dev")
        identities = MagicMock(by_account={("discord", "user"): identity})
        identities.resolve.return_value = identity
        identities.can_create.return_value = True

        def message(event: str, text: str) -> InboundMessage:
            return InboundMessage(ChannelRef("discord", "parent"), event, "user", text,
                                  "2026-12-01T10:00:00Z")

        with patch("ai_evo_skills.issue_creation.IdentityDirectory.load", return_value=identities):
            first = service.handle(message("1", "/new-issue"))
            self.assertEqual("Select the draft context: main. Use /context <id>.", first[0].text)
            agent.run.assert_not_called()
            state_path = next((self.root / "conversations/creation").glob("*.json"))
            draft_id = json.loads(state_path.read_text())["draft_id"]
            guard = self.contexts.verify_draft(draft_id, "", str(self.project), "main", "refs/heads/master")
            self.assertEqual("unbound", guard["status"])
            self.assertEqual("Draft context: main. Describe the issue now.",
                             service.handle(message("2", "/context main"))[0].text)
            guard = self.contexts.verify_draft(draft_id, "", str(self.project), "main", "refs/heads/master")
            self.assertEqual("verified", guard["status"])
            service.handle(message("3", "Create a migration issue"))
        self.assertEqual(self.project, agent.run.call_args.kwargs["project_root"])
        self.assertEqual(draft_id, agent.run.call_args.kwargs["conversation_draft_id"])


if __name__ == "__main__":
    unittest.main()
