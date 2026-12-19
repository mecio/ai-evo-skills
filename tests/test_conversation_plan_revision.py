"""Plan revision command boundary tests."""
import unittest
import json
import tempfile
from types import SimpleNamespace
from unittest.mock import Mock
from unittest.mock import patch
from datetime import datetime, timezone

from ai_evo_skills.conversation_models import ConversationError
from ai_evo_skills.conversation_router import parse_command
from ai_evo_skills.discord_channel import DiscordConversationSink, discord_command_text
from ai_evo_skills.conversation_plan_validation import revision_choices, revision_current
from ai_evo_skills.conversation_binding import IssueBinding
from ai_evo_skills.conversation_models import ChannelRef, InboundMessage
from ai_evo_skills.conversation_service import ConversationConfig, ConversationService
from ai_evo_skills.conversation_store import IssueConversationStore
from pathlib import Path


class PlanRevisionRoutingTests(unittest.TestCase):
    def test_plan_next_step_follows_metadata_approval_and_implementation_state(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            issue_root = root / "issue-12907"
            attempt = issue_root / "attempt-01"
            attempt.mkdir(parents=True)
            store = IssueConversationStore(root, 12907)
            store.initialize_owner("discord")
            service = ConversationService(root, root / "identities.json",
                                          ConversationConfig("chat", "supervise", "codex"), Mock())
            message = InboundMessage(ChannelRef("discord", "thread-12907"), "view", "user-1",
                                     "/plan-info", datetime.now(timezone.utc).isoformat(), language="it")
            report = {"attempt": 1, "plan_json_sha256": "a" * 64,
                      "markdown": ("- Context: `php83`\n- Modalità: `single`\n"
                                                   "- Modalità workspace: `isolated`\n- Branch base: `main`\n"),
                      "plan": {"context": "php83", "execution_mode": "single",
                               "workspace_mode": "isolated", "base_branch": "main"},
                      "validation": {"status": "required"}}
            report["plan"]["base_branch"] = "da definire"
            self.assertEqual("!revise-plan", service._plan_next_step(store, message, report)[1][0]["command"])
            report["plan"]["base_branch"] = "not set"
            self.assertEqual("!revise-plan", service._plan_next_step(store, message, report)[1][0]["command"])
            report["plan"]["base_branch"] = "main"
            self.assertEqual("!approve-plan", service._plan_next_step(store, message, report)[1][0]["command"])
            report["validation"]["status"] = "approved"
            self.assertEqual("!run", service._plan_next_step(store, message, report)[1][0]["command"])
            (attempt / "04-implement-attempt-01").mkdir()
            with patch("ai_evo_skills.conversation_service._supervisor_status", return_value=("active", "")):
                self.assertEqual(("", ()), service._plan_next_step(store, message, report))
            with patch("ai_evo_skills.conversation_service._supervisor_status", return_value=("interrupted", "")), patch.object(
                    service, "_project_resume_action", return_value=({"fingerprint": "a" * 64}, root,
                        {"name": "resume", "profile": "supervised-local", "requested_action": None,
                         "label": "Resume"})):
                self.assertEqual("!resume", service._plan_next_step(store, message, report)[1][0]["command"])

    def test_plan_info_exposes_next_step_as_button(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "issue-12907").mkdir()
            store = IssueConversationStore(root, 12907)
            store.initialize_owner("discord")
            binding = IssueBinding(12907, root / "issue-12907", "discord", "thread-12907")
            service = ConversationService(root, root / "identities.json",
                                          ConversationConfig("chat", "supervise", "codex"), Mock(),
                                          SimpleNamespace(project=root, bound_issue=lambda issue: {
                                              "coordinator_root": str(root)}))
            message = InboundMessage(ChannelRef("discord", "thread-12907"), "view", "user-1",
                                     "/plan-info", datetime.now(timezone.utc).isoformat(), language="it")
            report = {"issue": 12907, "attempt": 1, "markdown": "# Piano\n",
                      "plan": {"context": "php83", "execution_mode": "single",
                               "workspace_mode": "da definire", "base_branch": "da definire"},
                      "implementation": {"worktree": "/repo/issue-12907", "branch": "feature/12907",
                                         "base_oid": "f0ab01088a17db985ee3a125e65da0c3b49f00ff"},
                      "validation": {"status": "required", "message": "Complete metadata"}}
            with patch("ai_evo_skills.conversation_service.project_handoff_skill",
                       return_value=("local-script", "scripts/report")), patch(
                    "ai_evo_skills.conversation_service.report_plan", return_value=report):
                result = service._handle_authorized(store, binding, message,
                                                    {"repository": "owner/repo", "assignees": ["alice"]},
                                                    Mock(), SimpleNamespace(developer_id="alice"))
            self.assertIn("Prossimo passo: !revise-plan", result.text)
            self.assertEqual(({"label": "Completa il piano", "command": "!revise-plan"},), result.actions)
            short_message = InboundMessage(message.channel, "short", "user-1", "/plan-progress",
                                           message.received_at, language="it")
            with patch("ai_evo_skills.conversation_service.project_handoff_skill",
                       return_value=("local-script", "scripts/report")), patch(
                    "ai_evo_skills.conversation_service.report_plan", return_value=report):
                short = service._handle_authorized(store, binding, short_message,
                                                   {"repository": "owner/repo", "assignees": ["alice"],
                                                    "title": "Test del carrello"},
                                                   Mock(), SimpleNamespace(developer_id="alice"))
            self.assertIn("# Issue #12907 — Test del carrello", short.text)
            self.assertIn("## Metadati del piano strutturato", short.text)
            self.assertIn("- Branch base: `da definire`", short.text)
            self.assertIn("- Commit base della worktree: `f0ab01088a17`", short.text)
            self.assertIn("## Prossimo passo", short.text)
            self.assertIn("Completa i metadati del piano con !revise-plan.", short.text)
            self.assertNotIn("# Piano", short.text)
            self.assertEqual(result.actions, short.actions)
            english_message = InboundMessage(message.channel, "short-en", "user-1", "/plan-progress",
                                             message.received_at, language="en")
            english = service._format_plan_progress(english_message, 12907, None, report, result.actions)
            self.assertIn("## Structured plan metadata", english)
            self.assertIn("- Execution mode: `single`", english)
            self.assertIn("- Workspace mode: `not set`", english)
            self.assertIn("- Base branch: `not set`", english)
            self.assertIn("## Next step", english)
            self.assertNotIn("da definire", english)
            self.assertNotIn("Modalità", english)

    def test_toolbar_approval_opens_current_plan_with_digest_button(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "issue-12907").mkdir()
            store = IssueConversationStore(root, 12907)
            store.initialize_owner("discord")
            binding = IssueBinding(12907, root / "issue-12907", "discord", "thread-12907")
            service = ConversationService(root, root / "identities.json",
                                          ConversationConfig("chat", "supervise", "codex"), Mock(),
                                          SimpleNamespace(project=root, bound_issue=lambda issue: {
                                              "coordinator_root": str(root)}))
            identities = Mock()
            identities.assignee.return_value = True
            digest = "b" * 64
            report = {"issue": 12907, "attempt": 1, "schema_version": 2,
                      "plan_json_sha256": digest, "markdown_sha256": "a" * 64,
                      "markdown": ("# Piano\n\n## Contesto di attuazione\n\n"
                                   "- Context: `php83`\n- Modalità: `single`\n"
                                   "- Modalità workspace: `isolated`\n- Branch base: `main`\n\n## Obiettivo\n"),
                      "plan": {"context": "php83", "execution_mode": "single",
                               "workspace_mode": "isolated", "base_branch": "main"},
                      "validation": {"status": "required", "message": "Approval needed"}}
            message = InboundMessage(ChannelRef("discord", "thread-12907"), "view", "user-1",
                                     "/approve-plan", datetime.now(timezone.utc).isoformat(), language="it")
            with patch("ai_evo_skills.conversation_service.report_plan", return_value=report), patch(
                    "ai_evo_skills.conversation_service.preflight_plan_content", return_value=None):
                result = service._handle_authorized(store, binding, message,
                                                    {"repository": "owner/repo", "assignees": ["alice"]},
                                                    identities, SimpleNamespace(developer_id="alice"))
            self.assertEqual("Piano #12907, tentativo 1: validazione required.\n"
                             "Premi Conferma approvazione.\nDettagli: !plan-info", result.text)
            self.assertEqual(({"label": "Conferma approvazione", "command": "!approve-plan " + digest, "style": 3},),
                             result.actions)
            client = Mock()
            client.find_message.return_value = None
            client.send_message.return_value = 'sent'
            DiscordConversationSink(client).send(result)
            self.assertEqual(3, client.send_message.call_args.kwargs['components'][0]['components'][0]['style'])
            report["validation"]["status"] = "approved"
            with patch("ai_evo_skills.conversation_service.report_plan", return_value=report), patch(
                    "ai_evo_skills.conversation_service.preflight_plan_content", return_value=None):
                approved = service._handle_authorized(store, binding, message,
                                                      {"repository": "owner/repo", "assignees": ["alice"]},
                                                      identities, SimpleNamespace(developer_id="alice"))
            self.assertFalse(approved.actions)
            report["validation"]["status"] = "required"
            report["plan"]["context"] = "da definire"
            report["plan"]["workspace_mode"] = "da definire"
            report["plan"]["base_branch"] = "da definire"
            with patch("ai_evo_skills.conversation_service.report_plan", return_value=report), patch(
                    "ai_evo_skills.conversation_service.preflight_plan_content", return_value=None):
                incomplete = service._handle_authorized(store, binding, message,
                                                        {"repository": "owner/repo", "assignees": ["alice"]},
                                                        identities, SimpleNamespace(developer_id="alice"))
            self.assertFalse(incomplete.actions)
            self.assertIn("metadati da completare (context, workspace_mode, base_branch)", incomplete.text)
            self.assertIn("!revise-plan", incomplete.text)
            self.assertEqual("Piano #12907, tentativo 1: validazione approved.\n"
                             "Il piano è già validato.\nDettagli: !plan-info", approved.text)

    def test_content_preflight_blocks_approval_buttons_and_explicit_digest(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "issue-12907").mkdir()
            store = IssueConversationStore(root, 12907)
            store.initialize_owner("discord")
            binding = IssueBinding(12907, root / "issue-12907", "discord", "thread-12907")
            service = ConversationService(root, root / "identities.json",
                                          ConversationConfig("chat", "supervise", "codex"), Mock(),
                                          SimpleNamespace(project=root, bound_issue=lambda issue: {
                                              "coordinator_root": str(root)}))
            digest = "b" * 64
            report = {"issue": 12907, "attempt": 1, "schema_version": 2,
                      "plan_json_sha256": digest, "markdown_sha256": "a" * 64,
                      "markdown": ("# Piano\n\n- Modalità workspace: `isolated`\n"
                                   "- Branch base: `main`\n"),
                      "plan": {"context": "php83", "execution_mode": "stacked",
                               "workspace_mode": "isolated", "base_branch": "main"},
                      "validation": {"status": "required", "message": "Approval needed"}}
            blocked = {"issue": 12907, "status": "clarification-required",
                       "reason": "source-conflict", "response": "Correggi le affermazioni sul branch base."}
            sequence = 0
            def send(command):
                nonlocal sequence
                sequence += 1
                message = InboundMessage(ChannelRef("discord", "thread-12907"), str(sequence),
                                         "user-1", command, datetime.now(timezone.utc).isoformat(),
                                         language="it")
                return service._handle_authorized(store, binding, message,
                                                  {"repository": "owner/repo", "assignees": ["alice"]},
                                                  Mock(), SimpleNamespace(developer_id="alice"))
            with patch("ai_evo_skills.conversation_service.report_plan", return_value=report), patch(
                    "ai_evo_skills.conversation_service.project_handoff_skill",
                    return_value=("local-script", "demo")), patch(
                    "ai_evo_skills.conversation_service.preflight_plan_content",
                    return_value=blocked), patch.object(service, "_plan_completion_required",
                                                        return_value=False), patch(
                    "ai_evo_skills.conversation_service.validate_plan") as approve:
                toolbar = send("/approve-plan")
                self.assertEqual((), toolbar.actions)
                self.assertIn(blocked["response"], toolbar.text)
                self.assertNotIn("!approve-plan " + digest, toolbar.text)
                info = send("/plan-info")
                self.assertEqual((), info.actions)
                self.assertIn(blocked["response"], info.text)
                self.assertNotIn("!approve-plan " + digest, info.text)
                progress = send("/plan-progress")
                self.assertEqual((), progress.actions)
                self.assertIn(blocked["response"], progress.text)
                with self.assertRaisesRegex(ConversationError, blocked["response"]):
                    send("/approve-plan " + digest)
                approve.assert_not_called()

    def test_approval_receipt_offers_run_and_plan_info(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            digest = "a" * 64
            (root / "issue-12907").mkdir()
            store = IssueConversationStore(root, 12907)
            store.initialize_owner("discord")
            binding = IssueBinding(12907, root / "issue-12907", "discord", "thread-12907")
            service = ConversationService(root, root / "identities.json",
                                          ConversationConfig("chat", "supervise", "codex"), Mock(),
                                          SimpleNamespace(project=root, bound_issue=lambda issue: {
                                              "coordinator_root": str(root)}))
            identities = Mock()
            message = InboundMessage(ChannelRef("discord", "thread-12907"), "view", "user-1",
                                     "/approve-plan " + "a" * 64,
                                     datetime.now(timezone.utc).isoformat(), language="it")
            with patch.object(service, "_plan_completion_required", return_value=False), patch.object(
                    service, "_last_supervisor_pause", return_value={"profile": "supervised-local"}), patch(
                    "ai_evo_skills.conversation_service.preflight_plan_content", return_value=None), patch(
                    "ai_evo_skills.conversation_service.validate_plan",
                    return_value={"already_approved": False}):
                result = service._handle_authorized(store, binding, message,
                                                    {"repository": "owner/repo", "assignees": ["alice"]},
                                                    Mock(), SimpleNamespace(developer_id="alice"))
            self.assertEqual(["!run", "!plan-info"], [action["command"] for action in result.actions])
            self.assertEqual("Scegli modalità", result.actions[0]["label"])
            self.assertNotIn("supervised-local", result.text)

            confirmation = InboundMessage(ChannelRef("discord", "thread-12907"), "confirm", "user-1",
                                          "/approve-plan " + digest, datetime.now(timezone.utc).isoformat(),
                                          language="it")
            receipt = {"attempt": 1, "plan_sha256": digest, "already_approved": False}
            with patch.object(service, "_plan_completion_required", return_value=False), patch(
                    "ai_evo_skills.conversation_service.preflight_plan_content", return_value=None), patch(
                    "ai_evo_skills.conversation_service.validate_plan", return_value=receipt):
                confirmed = service._handle_authorized(store, binding, confirmation,
                                                       {"repository": "owner/repo", "assignees": ["alice"]},
                                                       identities, SimpleNamespace(developer_id="alice"))
            self.assertEqual("Piano #12907 validato. Scegli la modalità di implementazione con !run. Dettagli: !plan-info",
                             confirmed.text)

    def test_one_and_multiple_fields(self):
        self.assertEqual("plan-progress", parse_command(discord_command_text("!plan-progress")).name)
        digest = "a" * 64
        self.assertEqual(parse_command("/revise-plan").name, "revise-plan")
        self.assertEqual(parse_command(f"/revise-plan {digest} context=php83").name, "revise-plan")
        self.assertEqual(parse_command(
            f"/revise-plan confirm {digest} workspace_mode=current base_branch=main").name, "revise-plan")
        self.assertEqual(parse_command("/revise-plan choices base_branch 2").argument, "choices base_branch 2")
        self.assertEqual(parse_command("/revise-plan confirm").argument, "confirm")
        self.assertEqual(parse_command("/revise-plan pick " + digest[:16] + " base_branch 1 " + "b" * 12).name,
                         "revise-plan")

    def test_rejects_duplicate_field_and_free_text_issue(self):
        digest = "a" * 64
        for value in (f"/revise-plan {digest} workspace_mode=a workspace_mode=b",
                      f"/revise-plan {digest} issue=12907",
                      f"/revise-plan {digest} worktree=/tmp/repo",
                      f"/revise-plan {digest} branch=main",
                      f"/revise-plan {'A' * 64} context=a"):
            with self.subTest(value=value), self.assertRaises(ConversationError):
                parse_command(value)

    def test_many_local_branches_are_accepted(self):
        options = {"context": ["php83"], "execution_mode": ["single"],
                   "workspace_mode": ["current", "isolated"], "base_branch": [f"branch-{n}" for n in range(150)]}
        with patch("ai_evo_skills.conversation_plan_validation.local_handoff_script", return_value=Path("/script")), patch(
                "ai_evo_skills.conversation_plan_validation._call", return_value={"issue": 12907, "choices": options}):
            self.assertEqual(len(revision_choices(Path("/project"), Path("/repo"), 12907)["base_branch"]), 150)

    def test_current_values_from_canonical_report(self):
        report = {"markdown": "- Context: `php72`\n- Modalità: `stacked`\n",
                  "plan": {"context": "php83", "execution_mode": "single",
                           "workspace_mode": "da definire", "base_branch": "main"}}
        self.assertEqual(revision_current(report), {"context": "php83", "execution_mode": "single",
                                                    "workspace_mode": "da definire", "base_branch": "main"})
        legacy = {"markdown": "- Context: `php83`\n- Modalità: `single`\n- Worktree: `/repo`\n- Branch: `main`\n"}
        self.assertEqual(revision_current(legacy)["workspace_mode"], "da definire")
        self.assertEqual(revision_current(legacy)["base_branch"], "da definire")
        self.assertNotIn("execution_mode", revision_current(legacy))
        historic = {"markdown": "# Piano legacy\n\nModalità: single.\n",
                    "plan": {"context": "da definire", "execution_mode": "single",
                             "workspace_mode": "da definire", "base_branch": "da definire"}}
        self.assertEqual(revision_current(historic)["execution_mode"], "single")
        self.assertNotIn("execution_mode", revision_current({"markdown": "Modalità: stacked.\n"}))

    def test_english_plan_labels_and_unset_value_preserve_completion_guard(self):
        report = {"markdown": "- Workspace mode: `isolated`\n- Base branch: `main`\n",
                  "plan": {"context": "php83", "execution_mode": "single",
                           "workspace_mode": "isolated", "base_branch": "main"}}
        self.assertFalse(ConversationService._plan_metadata_missing(report))
        report["plan"]["base_branch"] = "not set"
        self.assertTrue(ConversationService._plan_metadata_missing(report))

    def test_plan_info_shows_dynamic_implementation_outside_canonical_markdown(self):
        message = InboundMessage(ChannelRef("discord", "thread-12907"), "view", "user-1", "/plan-info",
                                 datetime.now(timezone.utc).isoformat(), language="it")
        report = {"issue": 12907, "attempt": 1, "plan_sha256": "a" * 64,
                  "markdown": "# Piano\n- Modalità workspace: `da definire`\n- Branch base: `da definire`\n",
                  "validation": {"status": "required", "message": "Completare il piano"},
                  "implementation": {"worktree": "non ancora assegnata", "branch": "non ancora creato"}}
        before = ConversationService._format_plan_info(message, 12907, report)
        self.assertIn("worktree: non ancora assegnata; branch: non ancora creato", before)
        self.assertNotIn("approve-plan", before)
        report["implementation"] = {"worktree": "/repo/issue-12907", "branch": "feature/12907"}
        after = ConversationService._format_plan_info(message, 12907, report)
        self.assertIn("worktree: /repo/issue-12907; branch: feature/12907", after)
        self.assertEqual(report["plan_sha256"], "a" * 64)
        report["markdown"] = "# Piano legacy\n- Context: `php83`\n- Modalità: `single`\n- Worktree: `/repo`\n- Branch: `main`\n"
        legacy = ConversationService._format_plan_info(message, 12907, report)
        self.assertIn("# Piano legacy", legacy)
        self.assertNotIn("approve-plan", legacy)

    def test_plan_info_renders_markdown_without_raw_json(self):
        message = InboundMessage(ChannelRef("discord", "thread-12907"), "view", "user-1", "/plan-info",
                                 datetime.now(timezone.utc).isoformat(), language="it")
        structured = {
            "title": "sitomulino: test creazione ed elaborazione ordine", "mode": "single",
            "context": "php83", "execution_mode": "single", "workspace_mode": "isolated",
            "base_branch": "main", "worktree": "/repo/issue-12907", "branch": "feature/12907",
            "parent_branch": "main", "work_items": [{"id": "W1", "objective": "Implementare"}],
            "tests": ["tests/test_order.py"], "decisions": [], "risks": [], "open_questions": []}
        report = {"issue": 12907, "attempt": 1, "plan_sha256": "a" * 64,
                  "markdown": "# Piano\n- Modalità: `single`\n",
                  "validation": {"status": "required", "message": "Completare il piano"},
                  "implementation": {"worktree": "/repo/issue-12907", "branch": "feature/12907",
                                     "parent_branch": "main"}, "plan": structured,
                  "sources": ["/repo/.ai-evo-work/issue-12907/attempt-01/implementation-plan.json"]}
        output = ConversationService._format_plan_info(message, 12907, report)
        self.assertIn("# Piano", output)
        self.assertIn("## Metadati del piano strutturato", output)
        self.assertIn("- Context: `php83`", output)
        self.assertIn("- Modalità di esecuzione: `single`", output)
        self.assertIn("- Modalità workspace: `isolated`", output)
        self.assertIn("- Branch base: `main`", output)
        self.assertNotIn("```json", output)
        self.assertNotIn('"base_branch": "main"', output)
        self.assertIn("parent branch: main", output)
        self.assertNotIn("!approve-plan", output)
        self.assertNotIn("File JSON:", output)
        report["validation"]["message"] = "Vista Markdown precedente: usare !revise-plan per ottenere il riepilogo completo dei metadati."
        legacy_output = ConversationService._format_plan_info(message, 12907, report)
        self.assertIn("usare !revise-plan per ottenere il riepilogo completo", legacy_output)
        self.assertNotIn("```json", legacy_output)
        report["schema_version"] = 2
        report["markdown_sha256"] = "a" * 64
        report["plan_json_sha256"] = "b" * 64
        report["markdown"] = ("# Piano\n\n## Contesto di attuazione\n\n"
                              "- Context: `php83`\n- Modalità: `single`\n"
                              "- Modalità workspace: `isolated`\n- Branch base: `main`\n"
                              "- Worktree: `/repo/issue-12907`\n"
                              "- Branch di implementazione: `feature/12907`\n"
                              "- Parent branch: `main`\n\n## Obiettivo\n")
        output = ConversationService._format_plan_info(message, 12907, report)
        self.assertLess(output.index("## Contesto di attuazione"), output.index("## Obiettivo"))
        self.assertNotIn("## Metadati del piano strutturato", output)
        self.assertNotIn("```json", output)
        self.assertNotIn("File JSON:", output)
        self.assertIn("!approve-plan " + "b" * 64, output)
        self.assertNotIn("!approve-plan " + "a" * 64, output)

    def test_revision_receipt_uses_verified_local_report_for_short_response(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            issue_root = root / "issue-12907"
            issue_root.mkdir()
            store = IssueConversationStore(root, 12907)
            store.initialize_owner("discord")
            binding = IssueBinding(12907, issue_root, "discord", "thread-12907")
            message = InboundMessage(ChannelRef("discord", "thread-12907"), "view", "user-1",
                                     "/revise-plan confirm", datetime.now(timezone.utc).isoformat(), language="it")
            agent = Mock()
            agent.invoke_skill.return_value = {"output": json.dumps({"issue": 12907, "plan_json_sha256": "b" * 64})}
            service = ConversationService(root, root / "identities.json",
                                          ConversationConfig("chat", "supervise", "codex"), agent,
                                          SimpleNamespace(project=root, bound_issue=lambda issue: {
                                              "coordinator_root": str(root)}))
            report = {"issue": 12907, "attempt": 1, "plan_json_sha256": "b" * 64,
                      "markdown_sha256": "c" * 64,
                      "markdown": ("# Piano di implementazione #12907\n\n## Contesto di attuazione\n\n"
                                   "- Context: `php83`\n- Modalità: `single`\n"
                                   "- Modalità workspace: `isolated`\n- Branch base: `main`\n\n## Obiettivo\n"),
                      "plan": {"context": "php83", "execution_mode": "single",
                               "workspace_mode": "isolated", "base_branch": "main"},
                      "validation": {"status": "required", "message": "Nuova approvazione necessaria."}}
            with patch("ai_evo_skills.conversation_service.project_skill_names", return_value=["revision-recipe"]), patch(
                    "ai_evo_skills.conversation_service.report_plan", return_value=report):
                result = service._invoke_project_skill(store, binding, message, "alice", "revision-recipe",
                                                       kind="recipe", inputs={"expected_sha256": "a" * 64})
            self.assertEqual("Piano #12907 revisionato. Validazione: required.\nPer i dettagli: !plan-info\n\n"
                             "Prossimo passo: !approve-plan",
                             result.text)
            self.assertEqual(({"label": "Approva piano", "command": "!approve-plan"},), result.actions)
            self.assertNotIn('"plan_json_sha256"', result.text)

    def test_paused_revision_shows_only_clarification_and_plan_info_hint(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            issue_root = root / "issue-12907"
            issue_root.mkdir()
            store = IssueConversationStore(root, 12907)
            store.initialize_owner("discord")
            binding = IssueBinding(12907, issue_root, "discord", "thread-12907")
            message = InboundMessage(ChannelRef("discord", "thread-12907"), "view", "user-1",
                                     "/revise-plan confirm", datetime.now(timezone.utc).isoformat(), language="it")
            agent = Mock()
            agent.invoke_skill.return_value = {"output": json.dumps({
                "status": "paused", "step": "reviseplan", "output": {
                    "issue": 12907, "status": "clarification_required",
                    "reason": "A long internal explanation " * 100,
                    "response": "Quale branch base vuoi usare?",
                    "artifacts": ["/private/step-001"]}})}
            service = ConversationService(root, root / "identities.json",
                                          ConversationConfig("chat", "supervise", "codex"), agent,
                                          SimpleNamespace(project=root, bound_issue=lambda issue: {
                                              "coordinator_root": str(root)}))
            with patch("ai_evo_skills.conversation_service.project_skill_names", return_value=["revision-recipe"]):
                result = service._invoke_project_skill(store, binding, message, "alice", "revision-recipe",
                                                       kind="recipe", inputs={"expected_sha256": "a" * 64})
            self.assertEqual("Revisione del piano #12907 in pausa. Quale branch base vuoi usare?\n"
                             "Per i dettagli: !plan-info", result.text)
            self.assertEqual("input_request", result.kind)

    def test_revision_preflight_returns_json_clarification_without_losing_draft(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "issue-12907").mkdir()
            store = IssueConversationStore(root, 12907)
            store.initialize_owner("discord")
            binding = IssueBinding(12907, root / "issue-12907", "discord", "thread-12907")
            message = InboundMessage(ChannelRef("discord", "thread-12907"), "view", "user-1",
                                     "/revise-plan confirm", datetime.now(timezone.utc).isoformat(), language="it")
            digest = "a" * 64
            report = {"issue": 12907, "attempt": 1, "markdown_sha256": digest,
                      "markdown": "# Plan\n", "plan": {"context": "php83", "execution_mode": "single",
                                                       "workspace_mode": "da definire", "base_branch": "da definire"},
                      "validation": {"status": "required", "message": "Approval needed"}}
            choices = {"context": ["php83"], "execution_mode": ["single"],
                       "workspace_mode": ["isolated"], "base_branch": ["main"]}
            agent = Mock()
            service = ConversationService(root, root / "identities.json",
                                          ConversationConfig("chat", "supervise", "codex"), agent,
                                          SimpleNamespace(project=root, bound_issue=lambda issue: {
                                              "coordinator_root": str(root), "context_id": "php83"}))
            store.select_plan_revision_value(digest, "workspace_mode", "isolated")
            store.select_plan_revision_value(digest, "base_branch", "main")
            pause = {"issue": 12907, "status": "clarification-required", "reason": "Different base",
                     "response": "Conferma il branch base."}
            with patch("ai_evo_skills.conversation_service.report_plan", return_value=report), patch(
                    "ai_evo_skills.conversation_service.revision_choices", return_value=choices), patch(
                    "ai_evo_skills.conversation_service.prepare_plan_revision_base",
                    return_value={"issue": 12907, "status": "ready", "base_branch": "main",
                                  "base_oid": "c" * 40}), patch(
                    "ai_evo_skills.conversation_service.project_handoff_skill",
                    side_effect=lambda project, role: (("cmd", "base-command") if role == "issue_base_record" else
                                                       ("recipe", "revision-recipe"))), patch(
                    "ai_evo_skills.conversation_service.preflight_plan_revision", return_value=pause) as preflight:
                result = service._handle_authorized(store, binding, message,
                                                    {"repository": "owner/repo", "assignees": ["alice"]},
                                                    Mock(), SimpleNamespace(developer_id="alice"))
            self.assertEqual("input_request", result.kind)
            self.assertIn("Conferma il branch base.", result.text)
            self.assertEqual({"workspace_mode": "isolated", "base_branch": "main"},
                             store.plan_revision_draft(digest))
            preflight.assert_called_once_with(root, root, 12907, digest,
                                              {"base_branch": "main"})
            agent.invoke_skill.assert_not_called()

    def test_discord_buttons_show_values_and_confirm_selected_branch(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            issue_root = root / "issue-12907"
            issue_root.mkdir()
            store = IssueConversationStore(root, 12907)
            store.initialize_owner("discord")
            channel = ChannelRef("discord", "thread-12907")
            binding = IssueBinding(12907, issue_root, "discord", "thread-12907")
            agent = Mock()
            digest = "a" * 64
            report = {"issue": 12907, "attempt": 1, "plan_sha256": digest,
                      "markdown": "- Context: `php83`\n- Modalità: `single`\n- Modalità workspace: `da definire`\n- Branch base: `da definire`\n",
                      "plan": {"context": "php83", "execution_mode": "single",
                               "workspace_mode": "da definire", "base_branch": "da definire"},
                      "validation": {"status": "required", "message": "Approval needed"}}
            agent.invoke_skill.return_value = {"output": json.dumps(report)}
            service = ConversationService(root, root / "identities.json",
                                          ConversationConfig("chat", "supervise", "codex"), agent,
                                          SimpleNamespace(project=root, bound_issue=lambda issue: {
                                              "coordinator_root": str(root)}))
            identities = Mock()
            identities.assignee.return_value = True
            choices = {"context": ["php72", "php83"], "execution_mode": ["single", "stacked"],
                       "workspace_mode": ["current", "isolated"], "base_branch": ["main", "feature/foo"]}
            def send(command, number, language="it"):
                message = InboundMessage(channel, str(number), "user-1", command,
                                         datetime.now(timezone.utc).isoformat(), language=language)
                return service._handle_authorized(store, binding, message,
                                                  {"repository": "owner/repo", "assignees": ["alice"]},
                                                  identities, SimpleNamespace(developer_id="alice"))
            with patch("ai_evo_skills.conversation_service.report_plan", return_value=report), patch(
                    "ai_evo_skills.conversation_service.revision_choices", return_value=choices), patch(
                    "ai_evo_skills.conversation_service.prepare_plan_revision_base",
                    side_effect=lambda project, coordinator, issue, sha, branch: {
                        "issue": issue, "status": "ready", "base_branch": branch, "base_oid": "c" * 40}), patch(
                    "ai_evo_skills.conversation_service.preflight_plan_revision", return_value=None), patch(
                    "ai_evo_skills.conversation_service.apply_plan_revision", return_value=None), patch(
                    "ai_evo_skills.conversation_service.project_handoff_skill",
                    side_effect=lambda project, role: (("cmd", "demo-cmd-record-issue-base")
                                                      if role == "issue_base_record" else
                                                      ("recipe", "revision-recipe"))), patch(
                    "ai_evo_skills.conversation_service.project_skill_names", return_value=["revision-recipe"]):
                first = send("/revise-plan", 1)
                self.assertEqual(2, len(first.actions))
                self.assertIn("🟢 Context: php83", first.text)
                self.assertIn("🟢 Modalità: single", first.text)
                self.assertIn("🟣 Modalità workspace (attuale: da definire)", first.text)
                self.assertIn("🟣 Branch base (attuale: da definire)", first.text)
                self.assertEqual("🟣 Modalità workspace", first.actions[0]["label"])
                self.assertIn("rivaluta la 02", first.text)
                self.assertIn("revisiona la scomposizione 03", first.text)
                english = send("/revise-plan", 100, language="en")
                self.assertIn("Workspace mode (current: not set)", english.text)
                self.assertIn("Base branch (current: not set)", english.text)
                self.assertIn("Execution mode: single", english.text)
                self.assertNotIn("Modalità", english.text)
                self.assertEqual("🟣 Workspace mode", english.actions[0]["label"])
                english_page = send("/revise-plan choices base_branch 1", 101, language="en")
                self.assertIn("Current value: not set", english_page.text)
                self.assertEqual("← Back to menu", english_page.actions[-1]["label"])
                with self.assertRaisesRegex(ConversationError, "dato verificato"):
                    send(f"/revise-plan {digest} context=php72 workspace_mode=current", 10)
                with self.assertRaisesRegex(ConversationError, "dato verificato"):
                    send(f"/revise-plan {digest} execution_mode=stacked workspace_mode=current", 11)
                with self.assertRaisesRegex(ConversationError, "Valore non disponibile"):
                    send(f"/revise-plan {digest} workspace_mode=unknown", 12)
                with self.assertRaisesRegex(ConversationError, "digest del piano è cambiato"):
                    send(f"/revise-plan {'b' * 64} workspace_mode=current", 13)
                with self.assertRaisesRegex(ConversationError, "Completa modalità workspace"):
                    send(f"/approve-plan {digest}", 14)
                menu = send("/run", 15)
                self.assertEqual(["!run supervised-local", "!run supervised-branch-only", "!run supervised-draft-prs"],
                                 [action["command"] for action in menu.actions])
                agent.run.assert_not_called()
                with self.assertRaisesRegex(ConversationError, "impostazioni mancanti"):
                    send("/run supervised-local", 16)
                page = send("/revise-plan choices base_branch 1", 2)
                self.assertIn("feature/foo", page.text)
                self.assertEqual("feature/foo", page.actions[1]["label"])
                self.assertEqual("!revise-plan", page.actions[-1]["command"])
                picked = send(page.actions[1]["command"].replace("!", "/", 1), 3)
                self.assertIn("Scelte in bozza; il piano canonico non è ancora stato aggiornato.", picked.text)
                self.assertIn("base_branch: feature/foo", picked.text)
                self.assertEqual("Modifica altro campo", picked.actions[0]["label"])
                menu = send("/revise-plan", 4)
                self.assertIn("selezionato: feature/foo", menu.text)
                english_draft = send("/revise-plan", 102, language="en")
                self.assertIn("Selected choices are still a draft", english_draft.text)
                self.assertIn("selected: feature/foo", english_draft.text)
                self.assertNotIn("Confirm choices", [action["label"] for action in english_draft.actions])
                context_page = send("/revise-plan choices workspace_mode 1", 5)
                picked_context = send(context_page.actions[0]["command"].replace("!", "/", 1), 6)
                self.assertIn("workspace_mode: current", picked_context.text)
                self.assertIn("base_branch: feature/foo", picked_context.text)
                send(picked_context.actions[1]["command"].replace("!", "/", 1), 7)
                self.assertEqual({"expected_sha256": digest, "workspace_mode": "current", "base_branch": "feature/foo"},
                                 agent.invoke_skill.call_args.kwargs["inputs"])

                # A legacy plan can fill its missing context from the bound checkout during planning.
                report["markdown"] = "# Piano legacy\n\nModalità: single.\n"
                report["plan"]["context"] = "da definire"
                report["plan"]["workspace_mode"] = "isolated"
                report["plan"]["base_branch"] = "feature/foo"
                service.contexts.bound_issue = lambda issue: {"coordinator_root": str(root), "context_id": "php83"}
                store.select_plan_revision_value(digest, "workspace_mode", "isolated")
                menu = send("/revise-plan", 8)
                self.assertIn("🟣 Context: da definire; seleziona", menu.text)
                self.assertIn("🟢 Modalità: single", menu.text)
                self.assertIn("Le scelte selezionate sono ancora una bozza", menu.text)
                self.assertIn("Scegli anche Context prima di confermare", menu.text)
                self.assertIn("Modalità: single (dato della 03", menu.text)
                self.assertEqual(3, len(menu.actions))
                with self.assertRaisesRegex(ConversationError, "Scegli Context"):
                    send("/revise-plan confirm", 17)
                store.clear_plan_revision_draft()
                page = send("/revise-plan choices context 1", 9)
                self.assertIn("🟣 context: scegli un valore", page.text)
                self.assertIn("- php83", page.text)
                self.assertNotIn("- php72", page.text)
                picked = send(page.actions[0]["command"].replace("!", "/", 1), 10)
                self.assertIn("context: php83", picked.text)
                self.assertIn("execution_mode: single", picked.text)
                with self.assertRaisesRegex(ConversationError, "Valore non disponibile"):
                    send(f"/revise-plan {digest} context=php72", 11)
                send("/revise-plan confirm", 12)
                self.assertEqual({"expected_sha256": digest, "context": "php83"},
                                 agent.invoke_skill.call_args.kwargs["inputs"])

                report["plan"]["context"] = "php83"
                report["plan"]["execution_mode"] = "da definire"
                report["mode"] = "single"
                menu = send("/revise-plan", 13)
                self.assertIn("🟣 Modalità: da definire; seleziona", menu.text)
                self.assertEqual(3, len(menu.actions))
                page = send("/revise-plan choices execution_mode 1", 14)
                self.assertIn("- single", page.text)
                self.assertNotIn("- stacked", page.text)
                picked = send(page.actions[0]["command"].replace("!", "/", 1), 15)
                self.assertIn("execution_mode: single", picked.text)
                send("/revise-plan confirm", 16)
                self.assertEqual({"expected_sha256": digest, "execution_mode": "single"},
                                 agent.invoke_skill.call_args.kwargs["inputs"])


if __name__ == "__main__":
    unittest.main()
