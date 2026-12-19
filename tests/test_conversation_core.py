"""Issue-scoped ownership and identity checks shared by CLI and external channels."""
from __future__ import annotations

import asyncio
import json
import hashlib
import os
import re
import sys
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ai_evo_skills.conversation_identity import IdentityDirectory
from ai_evo_skills.agent_environment import agent_subprocess_environment
from ai_evo_skills.conversation_models import ChannelRef, ConversationError, InboundMessage, OutboundMessage
from ai_evo_skills.conversation_store import IssueConversationStore
from ai_evo_skills.conversation_store import redact_text
from ai_evo_skills.conversation_router import explicit_opposition, explicit_remote_confirmation, parse_command
from ai_evo_skills.conversation_binding import IssueBinding
from ai_evo_skills.conversation_service import ConversationConfig, ConversationService
from ai_evo_skills.conversation_response_templates import discord_response_templates
from ai_evo_skills.conversation_activity_status import workflow_status
from ai_evo_skills.conversation_plan_validation import apply_plan_revision
from ai_evo_skills.conversation_progress import detailed_progress, station_progress
from ai_evo_skills.conversation_model_routing import ModelRouting, default_value
from ai_evo_skills.conversation_language import translate
from ai_evo_skills.conversation_crypto import encrypt_identities, decrypt_identities
from ai_evo_skills.discord_channel import DiscordConversationSink, render_parts, normalize_discord_message, discord_command_text
from ai_evo_skills.remote_effects import RemoteEffectGate
from ai_evo_skills.autopilot import AutopilotDenied
from ai_evo_skills.service_supervisor import ConversationLifecycle
from ai_evo_skills.process_tree import _birth
from ai_evo_skills.supervisor_control import ProjectSupervisorControl
from ai_evo_skills.conversation_followups import record_followup
from ai_evo_skills.conversation_router import explicit_followup_request
from ai_evo_skills.agent_runner import CatalogAgentRunner
from ai_evo_skills.discord_client import DiscordRestClient
from ai_evo_skills.discord_gateway import DiscordGatewayBridge
from ai_evo_skills.issue_creation import IssueCreationService
import test_cli as fixtures
from progression_fixture import write_progression


NOW = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)


class ConversationCoreTest(unittest.TestCase):
    def test_issue_language_menu_does_not_change_language_before_selection(self):
        from dataclasses import replace
        from unittest.mock import Mock
        from ai_evo_skills.conversation_binding import IssueBinding
        service = ConversationService(self.root, self.root/'identities.json',
                                      ConversationConfig('chat', 'supervise', 'codex'), Mock())
        channel = ChannelRef('discord', 'thread-42')
        message = InboundMessage(channel, 'language-menu', 'user-1', '/language', NOW.isoformat())
        self.assertIsNone(parse_command('/language').argument)
        # This handler is reached after the existing identity gate in handle().
        menu = service._handle_authorized(self.store, Mock(), message, {}, Mock(), Mock())
        self.assertEqual(menu.kind, 'command_result')
        self.assertEqual([a['command'] for a in menu.actions], ['!language it', '!language en'])
        self.assertEqual(self.store.language(channel), 'en')
        service._handle_authorized(self.store, Mock(), replace(message, text='/language it'), {}, Mock(), Mock())
        self.assertEqual(self.store.language(channel), 'it')
        self.assertEqual(self.store.language(ChannelRef('discord', 'other-thread')), 'en')
        with self.assertRaises(ConversationError): parse_command('/language fr')
        service.agent.run.assert_not_called()

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        (self.root / "issue-42").mkdir()
        self.store = IssueConversationStore(self.root, 42)

    def test_autopilot_does_not_collect_human_recipe_presentations(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        agent = Mock()
        agent.run.return_value = {"_recipe_presentations": ["model supplied"]}
        service = ConversationService(self.root, self.root / "identities.json",
                                      ConversationConfig("chat", "supervise", "codex"), agent)
        service.contexts = SimpleNamespace(project=self.root, bound_issue=lambda issue: {"coordinator_root": str(self.root)})
        service.model_routing = Mock()
        service.model_routing.model.return_value = None
        service.model_routing.reasoning_level.return_value = None
        message = InboundMessage(ChannelRef("discord", "thread-1"), "run", "user-1", "!run", NOW.isoformat(), language="it")
        self.store.initialize_owner(message.channel.channel_key)
        for enabled in (True, False):
            with patch.object(service, "_ai_selection", return_value=("codex", None)), patch.object(service, "_catalog_ai_selection", return_value=("codex", None)), patch("ai_evo_skills.conversation_service.autopilot_status", return_value={"enabled": enabled}), patch("ai_evo_skills.conversation_service.recipe_presentations", return_value=["verified"]) as collect:
                value = service._run(self.store, message, "alice", "supervise", {"issue": "42"})
            if enabled:
                collect.assert_not_called()
                self.assertNotIn("_recipe_presentations", value)
            else:
                collect.assert_called_once()
                self.assertEqual(["verified"], value["_recipe_presentations"])

    def test_supervised_reply_includes_verified_recipe_presentation(self):
        service = ConversationService(self.root, self.root / "identities.json",
                                      ConversationConfig("chat", "supervise", "codex"), None)
        binding = IssueBinding(42, self.root / "issue-42", "discord", "thread-1")
        message = InboundMessage(ChannelRef("discord", "thread-1"), "run", "user-1",
                                 "!run", NOW.isoformat(), language="it")
        result = {"issue": 42, "profile": "supervised-local", "status": "completed-local",
                  "reason": "Prossimo passo: review.", "missing_inputs": [],
                  "_recipe_presentations": ["# Implementazione\n\n- Commit verificato"]}
        with patch.object(service, "_run", return_value=result):
            reply = service._supervise(self.store, binding, message, "alice", "supervised-local")
        self.assertIn("Commit verificato", reply.text)
        self.assertIn("Prossimo passo: review.", reply.text)

    def test_generic_plan_revision_apply_handoff_uses_project_script(self):
        project = self.root / "neutral-project"
        config = project / ".ai-evo-prj/skills/config"
        scripts = project / ".ai-evo-prj/scripts"
        config.mkdir(parents=True)
        scripts.mkdir(parents=True)
        (config / "conversations.yaml").write_text(
            "handoffs:\n  plan_revision_apply: {kind: local-script, path: scripts/plan-apply, protocol: 1}\n")
        script = scripts / "plan-apply"
        script.write_text("""#!/usr/bin/env python3
import argparse, json
from pathlib import Path
p = argparse.ArgumentParser()
p.add_argument('operation')
p.add_argument('--issue', type=int)
p.add_argument('--expected-sha256')
p.add_argument('--workspace-mode')
p.add_argument('--base-branch')
a = p.parse_args()
assert a.operation == 'apply'
receipt = {'issue': a.issue, 'previous_sha256': a.expected_sha256,
           'markdown_sha256': 'b' * 64, 'plan_json_sha256': 'c' * 64,
           'metadata': {'workspace_mode': a.workspace_mode, 'base_branch': a.base_branch}}
path = Path('applied.json')
if path.exists():
    assert json.loads(path.read_text()) == receipt
else:
    path.write_text(json.dumps(receipt))
print(json.dumps({'issue': a.issue, 'status': 'applied', 'receipt': receipt}))
""")
        script.chmod(0o755)
        values = {"workspace_mode": "isolated", "base_branch": "dependency/base"}
        first = apply_plan_revision(project, project, 42, "a" * 64, values)
        second = apply_plan_revision(project, project, 42, "a" * 64, values)
        self.assertEqual(first, second)
        self.assertEqual("applied", first["status"])
        self.assertEqual(first["receipt"], json.loads((project / "applied.json").read_text()))
        from types import SimpleNamespace
        from unittest.mock import Mock
        service = ConversationService(self.root, self.root / "identities.json",
                                      ConversationConfig("chat", "supervise", "codex"), Mock())
        service.contexts = Mock(project=project)
        service.contexts.bound_issue.return_value = {
            "coordinator_root": str(project), "context_id": "php83"}
        self.store.initialize_owner("discord")
        self.store.select_plan_revision_value("a" * 64, "workspace_mode", "isolated")
        self.store.select_plan_revision_value("a" * 64, "base_branch", "dependency/base")
        old = {"markdown_sha256": "a" * 64, "mode": "stacked", "plan": {
            "context": "php83", "execution_mode": "stacked", "workspace_mode": "da definire",
            "base_branch": "da definire"}}
        updated = {**old, "markdown_sha256": "b" * 64, "plan_json_sha256": "c" * 64,
                   "validation": {"status": "required"},
                   "plan": {**old["plan"], "workspace_mode": "isolated",
                            "base_branch": "dependency/base"}}
        message = InboundMessage(ChannelRef("discord", "thread"), "apply", "alice",
                                 "/revise-plan confirm", NOW.isoformat(), language="it")
        with patch("ai_evo_skills.conversation_service.report_plan", side_effect=[old, updated]), \
             patch("ai_evo_skills.conversation_service.revision_choices", return_value={
                 "context": ["php83"], "execution_mode": ["stacked"],
                 "workspace_mode": ["isolated"], "base_branch": ["dependency/base"]}), \
             patch("ai_evo_skills.conversation_service.project_handoff_skill",
                   return_value=("cmd", "base")), \
             patch("ai_evo_skills.conversation_service.prepare_plan_revision_base",
                   return_value={"issue": 42, "status": "ready", "base_branch": "dependency/base",
                                 "base_oid": "d" * 40}), \
             patch("ai_evo_skills.conversation_service.preflight_plan_revision",
                   return_value={"issue": 42, "status": "ready"}), \
             patch.object(service, "_plan_next_step", return_value=("", ())), \
             patch.object(service, "_invoke_project_skill") as delegated:
            reply = service._handle_authorized(
                self.store, IssueBinding(42, self.root / "issue-42", "discord", "thread"),
                message, {"repository": "owner/repo", "assignees": ["alice"]},
                Mock(assignee=Mock(return_value=True)), SimpleNamespace(developer_id="alice"))
        delegated.assert_not_called()
        self.assertEqual("workflow_result", reply.kind)
        self.assertIn("Piano #42 revisionato", reply.text)
        self.assertEqual({}, self.store.plan_revision_draft("a" * 64))

    def test_core_discord_response_templates_follow_contract_fields(self) -> None:
        fragments = discord_response_templates({
            "decision_request": {}, "next_actions": {}, "unrelated": {}})
        self.assertEqual(2, len(fragments))
        self.assertIn('"decision_request"', fragments[0])
        self.assertIn('"next_actions"', fragments[1])
        self.assertNotIn("clarification_request", "\n".join(fragments))
        for fragment in fragments:
            payload = json.loads(fragment.split("\n", 1)[1])
            if "next_actions" in payload:
                payload["next_actions"] = ["plan_info", "revise_plan"]
            self.assertEqual(1, len(payload))
        clarification = discord_response_templates({"clarification_request": {}})
        self.assertEqual(1, len(clarification))
        self.assertIn('"clarification_request"', clarification[0])
        json.loads(clarification[0].split("\n", 1)[1])
        self.assertEqual([], discord_response_templates({"unrelated": {}}))

    def test_resume_continues_verified_recovery_segments_without_another_command(self) -> None:
        service = ConversationService(self.root, self.root / "identities.json",
                                      ConversationConfig("chat", "supervise", "codex"), None)
        binding = IssueBinding(42, self.root / "issue-42", "discord", "thread-1")
        message = InboundMessage(ChannelRef("discord", "thread-1"), "resume", "user-1",
                                 "!resume", NOW.isoformat(), language="it")
        attempt = self.root / "issue-42/attempt-01"
        attempt.mkdir()
        checkpoint = attempt / "04-implementation-recovery.json"

        def write_phase(completed: str, remaining: str) -> None:
            checkpoint.write_text(json.dumps({
                "schema_version": 1, "kind": "implementation-recovery", "issue": 42,
                "status": "incomplete", "completed_phase": completed,
                "remaining_phase": remaining}))

        write_phase("pre-tests-completed", "implementation-applied")
        calls = []

        def run(*args):
            calls.append(args[-1])
            if len(calls) == 1:
                write_phase("implementation-applied", "consolidation-tests-completed")
                return {"issue": 42, "profile": "supervised-draft-prs", "status": "incomplete",
                        "reason": "Segmento completato.", "missing_inputs": []}
            return {"issue": 42, "profile": "supervised-draft-prs", "status": "completed-draft-prs",
                    "reason": "PR in bozza creata.", "missing_inputs": []}

        with patch.object(service, "_run", side_effect=run), patch.object(
                service, "_checkpoint_supervisor_profile", return_value="supervised-draft-prs") as verify:
            result = service._supervise(self.store, binding, message, "alice", "supervised-draft-prs",
                                        requested_action="resume-interrupted-implementation")
        self.assertEqual("PR in bozza creata.", result.text)
        self.assertEqual(2, len(calls))
        self.assertEqual("resume-interrupted-implementation", calls[1]["requested_action"])
        verify.assert_called_once_with(self.store)

        calls.clear()

        def stalled(*args):
            calls.append(args[-1])
            return {"issue": 42, "profile": "supervised-draft-prs", "status": "incomplete",
                    "reason": "Nessun avanzamento.", "missing_inputs": []}

        with patch.object(service, "_run", side_effect=stalled), patch.object(
                service, "_checkpoint_supervisor_profile", return_value="supervised-draft-prs") as verify:
            result = service._supervise(self.store, binding, message, "alice", "supervised-draft-prs",
                                        requested_action="resume-interrupted-implementation")
        self.assertIn("Nessun avanzamento.\n\nProssimo passo: !investigate-error", result.text)
        self.assertEqual(1, len(calls))
        verify.assert_not_called()

        calls.clear()

        def unverified(*args):
            calls.append(args[-1])
            write_phase("consolidation-tests-completed", "committed")
            return {"issue": 42, "profile": "supervised-draft-prs", "status": "incomplete",
                    "reason": "Checkpoint da verificare.", "missing_inputs": []}

        with patch.object(service, "_run", side_effect=unverified), patch.object(
                service, "_checkpoint_supervisor_profile",
                side_effect=ConversationError("invalid lineage")) as verify:
            result = service._supervise(self.store, binding, message, "alice", "supervised-draft-prs",
                                        requested_action="resume-interrupted-implementation")
        self.assertIn("Checkpoint da verificare.\n\nProssimo passo: !investigate-error", result.text)
        self.assertEqual(1, len(calls))
        verify.assert_called_once_with(self.store)

    def test_resume_accepts_recovery_released_before_recipe_begin(self) -> None:
        run_root = self.root / "issue-42/supervisor/runs/run-003"
        run_root.mkdir(parents=True)
        supervisor = run_root.parent.parent
        (supervisor / "state.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "status": "released",
            "current_assignment": "run-003", "profile": "supervised-draft-prs",
            "supervisor": "conversation:discord:alice:turn"}))
        (run_root / "assignment.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "status": "released",
            "assignment_id": "run-003", "profile": "supervised-draft-prs",
            "supervisor": "conversation:discord:alice:turn", "turn_id": "a" * 32}))
        (run_root / "run.json").write_text(json.dumps({
            "schema_version": 1, "assignment_id": "run-003", "status": "released", "events": 2}))
        (run_root / "001-event.json").write_text(json.dumps({
            "schema_version": 1, "sequence": 1, "event": {"type": "decision",
            "report": {"status": "implementation-recovery-required"},
            "decision": {"action": "execute-recipe", "issue": 42,
                         "profile": "supervised-draft-prs"}}}))
        (run_root / "002-event.json").write_text(json.dumps({
            "schema_version": 1, "sequence": 2, "event": {"type": "recipe-result", "status": "failed"}}))
        self.assertEqual("supervised-draft-prs",
                         ConversationService._unstarted_recovery_profile(self.store))
        (run_root / "002-event.json").write_text(json.dumps({
            "schema_version": 1, "sequence": 2, "event": {"type": "recipe-result", "status": "blocked"}}))
        self.assertEqual("supervised-draft-prs",
                         ConversationService._unstarted_recovery_profile(self.store))
        (run_root / "002-event.json").write_text(json.dumps({
            "schema_version": 1, "sequence": 2, "event": {"status": "blocked",
                "recipe": "project-recovery-recipe", "result": {"status": "blocked"}}}))
        first = json.loads((run_root / "001-event.json").read_text())
        first["event"]["decision"]["recipe"] = "project-recovery-recipe"
        (run_root / "001-event.json").write_text(json.dumps(first))
        self.assertEqual("supervised-draft-prs",
                         ConversationService._unstarted_recovery_profile(self.store))
        (run_root / "implementation-recovery-begin.json").write_text("{}")
        with self.assertRaises(ConversationError):
            ConversationService._unstarted_recovery_profile(self.store)

    def test_finished_recovery_without_checkpoint_interrupts_only_matching_turn(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import Mock

        project = self.root / '.ai-evo-prj'
        mapping = project / 'skills/config/conversations.yaml'
        mapping.parent.mkdir(parents=True)
        mapping.write_text('handoffs:\n'
            '  implementation_recovery_recipe: {kind: recipe, name: example-recover}\n')
        recipe = project / 'skills/catalog/recipes/example-recover'
        recipe.mkdir(parents=True)
        (recipe / 'SKILL.md').write_text('---\nname: example-recover\nmetadata: {ai-evo-kind: recipe}\n---\n')
        run = self.root / 'issue-42/supervisor/runs/run-016'
        run.mkdir(parents=True)
        turn = 'a' * 32
        (run / 'implementation-recovery-begin.json').write_text(json.dumps({
            'schema_version': 1, 'kind': 'implementation-recovery-begin',
            'issue': 42, 'attempt': 'attempt-01', 'assignment_id': 'run-016',
            'turn_id': turn, 'profile': 'supervised-draft-prs'}))
        (run / 'run.json').write_text(json.dumps({'status': 'active', 'events': 1}))
        (run / '001-event.json').write_text(json.dumps({'sequence': 1, 'event': {'decision': {
            'action': 'execute-recipe', 'recipe': 'example-recover', 'issue': 42,
            'profile': 'supervised-draft-prs'}}}))
        artifacts = self.root / 'issue-42/conversations/artifacts' / turn / 'supervisor-runtime'
        artifacts.mkdir(parents=True)
        runtime = {'phase': 'done', 'recipe_inflight': True,
                   'context': {'assignment_id': 'run-016', 'turn_id': turn},
                   'result': {'status': 'blocked'}}
        state = artifacts / 'state.json'; state.write_text(json.dumps(runtime))
        contexts = SimpleNamespace(project=self.root, bound_issue=lambda issue: {
            'coordinator_root': str(self.root)})
        service = ConversationService(self.root, self.root / 'identities.json',
            ConversationConfig('chat', 'supervise', 'codex',
                               supervisor_control_script='scripts/supervisor'), Mock(), contexts)
        control = Mock()
        control.inspect.return_value = {'assignment_id': 'run-016', 'status': 'active',
            'profile': 'supervised-draft-prs', 'owner': 'conversation:discord:alice:' + turn,
            'turn_id': turn}
        with patch('ai_evo_skills.conversation_service.ProjectSupervisorControl', return_value=control):
            state.write_text(json.dumps({**runtime, 'phase': 'execute'}))
            self.assertFalse(service._interrupt_finished_recovery_assignment(self.store))
            control.interrupt_owned.assert_not_called()
            state.write_text(json.dumps(runtime))
            (run / 'recovery-tests').mkdir()
            self.assertFalse(service._interrupt_finished_recovery_assignment(self.store))
            (run / 'recovery-tests').rmdir()
            self.assertTrue(service._interrupt_finished_recovery_assignment(self.store))
            control.interrupt_owned.assert_called_once_with(42, 'run-016',
                'conversation:discord:alice:' + turn, turn)

    def test_resume_uses_project_verified_recovery_for_released_native_output(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import Mock

        project = self.root / '.ai-evo-prj'
        mapping = project / 'skills/config/conversations.yaml'
        mapping.parent.mkdir(parents=True)
        mapping.write_text('handoffs:\n'
            '  implementation_recovery: {kind: local-script, path: scripts/recovery-report, protocol: 1}\n'
            '  implementation_recovery_recipe: {kind: recipe, name: example-recover}\n')
        recipe = project / 'skills/catalog/recipes/example-recover'
        recipe.mkdir(parents=True)
        (recipe / 'SKILL.md').write_text('---\nname: example-recover\nmetadata: {ai-evo-kind: recipe}\n---\n')
        script = project / 'scripts/recovery-report'
        script.parent.mkdir()
        script.write_text('''#!/usr/bin/env python3
from pathlib import Path
import sys
if sys.argv[1:] != ['report', '--issue', '42']:
    raise SystemExit(2)
print(Path(__file__).with_name('recovery-report.json').read_text())
''')
        script.chmod(0o700)
        report_path = script.with_name('recovery-report.json')
        report = {'schema_version': 1, 'issue': 42, 'status': 'implementation-recovery-required',
                  'recommended_recipe': 'example-recover', 'missing_inputs': [],
                  'worklog_session_name': 'issue-42/attempt-01/04-implement-attempt-01',
                  'resolved_inputs': {'issue': '42', 'profile': 'supervised-draft-prs',
                                      'worklog_session_name': 'issue-42/attempt-01/04-implement-attempt-01'}}
        report_path.write_text(json.dumps(report))
        contexts = SimpleNamespace(project=self.root, bound_issue=lambda issue: {
            'coordinator_root': str(self.root)})
        service = ConversationService(self.root, self.root / 'identities.json',
            ConversationConfig('chat', 'supervise', 'codex',
                               supervisor_control_script='scripts/supervisor'), Mock(), contexts)
        control = Mock()
        control.inspect.return_value = {'assignment_id': 'run-015', 'status': 'released',
                                        'profile': 'supervised-draft-prs'}
        self.store.initialize_owner('discord')
        message = InboundMessage(ChannelRef('discord', 'thread-42'), 'resume', 'user-1',
                                 '/resume', NOW.isoformat())
        identities = Mock(); identities.assignee.return_value = True
        expected = OutboundMessage(message.channel, 'workflow_result', 'resumed', 'resume', 'resume')
        with patch('ai_evo_skills.conversation_service.ProjectSupervisorControl', return_value=control), \
             patch.object(service, '_resumable_supervisor_profile', side_effect=ConversationError('no checkpoint')), \
             patch.object(service, '_released_preparation_profile') as preparation, \
             patch.object(service, '_supervise', return_value=expected) as supervise:
            result = service._handle_authorized(self.store, IssueBinding(
                42, self.root / 'issue-42', 'discord', 'thread-42'), message,
                {'repository': 'owner/repo', 'assignees': ['alice']}, identities,
                SimpleNamespace(developer_id='alice'))
            self.assertIs(result, expected)
            self.assertEqual('supervised-draft-prs', supervise.call_args.args[4])
            self.assertEqual('resume-interrupted-implementation',
                             supervise.call_args.kwargs['requested_action'])
            preparation.assert_not_called()
            report['recommended_recipe'] = 'another-recipe'
            report_path.write_text(json.dumps(report))
            with self.assertRaisesRegex(ConversationError, 'recipe mappata'):
                service._released_implementation_recovery_profile(self.store)
            report['recommended_recipe'] = 'example-recover'
            report_path.write_text(json.dumps(report))
            control.inspect.return_value['status'] = 'active'
            with self.assertRaisesRegex(ConversationError, 'assegnazione rilasciata'):
                service._released_implementation_recovery_profile(self.store)

    def test_resume_accepts_verified_released_preparation_retry(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import Mock
        mapping = self.root / '.ai-evo-prj/skills/config/conversations.yaml'
        mapping.parent.mkdir(parents=True)
        mapping.write_text('handoffs: {}\n')

        run_root = self.root / "issue-42/supervisor/runs/run-005"
        run_root.mkdir(parents=True)
        (run_root / "run.json").write_text(json.dumps({
            "schema_version": 1, "assignment_id": "run-005", "status": "released", "events": 1}))
        event_path = run_root / "001-event.json"
        event_path.write_text(json.dumps({"schema_version": 1, "sequence": 1, "event": {
            "type": "recipe-outcome", "status": "failed",
            "report_status": "workspace-preparation-retry-required"}}))
        contexts = SimpleNamespace(project=self.root, bound_issue=lambda issue: {
            "coordinator_root": str(self.root)})
        service = ConversationService(self.root, self.root / "identities.json",
                                      ConversationConfig("chat", "supervise", "codex",
                                                         supervisor_control_script="scripts/supervisor"),
                                      Mock(), contexts)
        control = Mock()
        control.inspect.return_value = {"assignment_id": "run-005", "status": "released",
                                        "profile": "supervised-draft-prs"}
        with patch("ai_evo_skills.conversation_service.ProjectSupervisorControl", return_value=control):
            self.assertEqual("supervised-draft-prs", service._released_preparation_profile(self.store))
            self.store.initialize_owner("discord")
            message = InboundMessage(ChannelRef("discord", "thread-42"), "resume", "user-1", "/resume",
                                     NOW.isoformat())
            identities = Mock()
            identities.assignee.return_value = True
            expected = OutboundMessage(message.channel, "workflow_result", "resumed", "resume", "resume")
            with patch.object(service, "_resumable_supervisor_profile", side_effect=ConversationError("no checkpoint")), patch.object(
                    service, "_supervise", return_value=expected) as supervise:
                result = service._handle_authorized(self.store, IssueBinding(
                    42, self.root / "issue-42", "discord", "thread-42"), message,
                    {"repository": "owner/repo", "assignees": ["alice"]}, identities,
                    SimpleNamespace(developer_id="alice"))
            self.assertIs(result, expected)
            self.assertEqual("supervised-draft-prs", supervise.call_args.args[4])
            self.assertEqual("resume-interrupted-implementation", supervise.call_args.kwargs["requested_action"])
            event_path.write_text(json.dumps({"schema_version": 1, "sequence": 1, "event": {
                "type": "recipe-outcome", "status": "failed", "report_status": "blocked"}}))
            with self.assertRaisesRegex(ConversationError, "preparazione interrotta"):
                service._released_preparation_profile(self.store)

    def test_resume_accepts_released_wip_adoption_receipt(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import Mock

        run_root = self.root / "issue-42/supervisor/runs/run-009"
        run_root.mkdir(parents=True)
        (run_root / "run.json").write_text(json.dumps({
            "schema_version": 1, "assignment_id": "run-009", "status": "released", "events": 1}))
        (run_root / "001-event.json").write_text(json.dumps({
            "schema_version": 1, "sequence": 1, "event": {
                "type": "blocked", "action": "stop-and-preserve-state"}}))
        adoption = self.root / "issue-42/attempt-01/04-preexisting-wip-adoption.json"
        adoption.parent.mkdir()
        adoption.write_text(json.dumps({"kind": "preexisting-wip-adoption", "issue": 42,
                                        "origin_assignment_id": "run-009", "origin_turn_id": "a" * 32,
                                        "profile": "supervised-draft-prs"}))
        contexts = SimpleNamespace(project=self.root, bound_issue=lambda issue: {
            "coordinator_root": str(self.root)})
        service = ConversationService(self.root, self.root / "identities.json",
                                      ConversationConfig("chat", "supervise", "codex",
                                                         supervisor_control_script="scripts/supervisor"),
                                      Mock(), contexts)
        control = Mock()
        control.inspect.return_value = {"assignment_id": "run-009", "status": "released",
                                        "profile": "supervised-draft-prs", "turn_id": "a" * 32}
        with patch("ai_evo_skills.conversation_service.ProjectSupervisorControl", return_value=control):
            self.assertEqual("supervised-draft-prs", service._released_preparation_profile(self.store))
            adoption.unlink()
            with self.assertRaises(ConversationError):
                service._released_preparation_profile(self.store)

    def test_issue_core_switch_is_rejected_and_project_choice_controls_turns(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import Mock
        from ai_evo_skills.conversation_store import set_project_ai_selection

        channel = ChannelRef("discord", "thread-1")
        binding = IssueBinding(42, self.root / "issue-42", "discord", "thread-1")
        agent = Mock()
        agent.run.return_value = {"status": "answered"}
        service = ConversationService(self.root, self.root / "identities.json",
                                      ConversationConfig("chat", "supervise", "codex"), agent)
        identities = Mock()
        identities.assignee.return_value = True
        developer = SimpleNamespace(developer_id="alice")
        self.store.initialize_owner(channel.channel_key)
        for command in ("/switch-ai-core", "/switch-ai-core claude", "/switch-ai claude"):
            message = InboundMessage(channel, command.strip("/").replace(" ", "-"),
                                     "alice", command, NOW.isoformat())
            reply = service._handle_authorized(self.store, binding, message,
                                               {"repository": "owner/repo"}, identities, developer)
            self.assertEqual("error", reply.kind)
            self.assertIn("issue-project", reply.text)
        self.assertFalse((self.store.state_dir / "ai-adapters-core.json").exists())
        set_project_ai_selection(self.root, "claude", kind="core")
        message = InboundMessage(channel, "next", "alice", "Question", NOW.isoformat())
        service._run(self.store, message, "alice", "chat", {}, read_only=True, lock_work=False)
        self.assertEqual("claude", agent.run.call_args.args[2])

    def test_issue_core_and_catalog_ai_switches_are_independent(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import Mock
        channel = ChannelRef("discord", "thread-1")
        binding = IssueBinding(42, self.root / "issue-42", "discord", "thread-1")
        agent = Mock()
        agent.run.return_value = {"status": "answered"}
        service = ConversationService(self.root, self.root / "identities.json",
                                      ConversationConfig("chat", "supervise", "codex"), agent)
        identities = Mock()
        identities.assignee.return_value = True
        self.store.initialize_owner(channel.channel_key)

        def switch(command):
            message = InboundMessage(channel, command.strip("/").replace(" ", "-"),
                                     "alice", command, NOW.isoformat())
            return service._handle_authorized(self.store, binding, message,
                                              {"repository": "owner/repo"}, identities,
                                              SimpleNamespace(developer_id="alice"))

        self.assertEqual("command_result", switch("/switch-ai-catalog claude").kind)
        self.assertIn("claude", switch("/switch-ai-catalog").text)
        self.assertEqual("codex", service._ai_selection(self.store, InboundMessage(
            channel, "check", "alice", "", NOW.isoformat()))[0])
        self.assertEqual("claude", service._catalog_ai_selection(self.store, InboundMessage(
            channel, "check", "alice", "", NOW.isoformat()))[0])
        cli_channel = ChannelRef("cli", "issue-42")
        self.assertEqual("claude", service._catalog_ai_selection(self.store, InboundMessage(
            cli_channel, "check-cli", "alice", "", NOW.isoformat()))[0])
        self.assertEqual("error", switch("/switch-ai-core claude").kind)
        self.assertEqual("error", switch("/switch-ai-core codex").kind)
        self.assertEqual("claude", service._catalog_ai_selection(self.store, InboundMessage(
            channel, "check", "alice", "", NOW.isoformat()))[0])
        service._run(self.store, InboundMessage(channel, "turn", "alice", "", NOW.isoformat()),
                     "alice", "chat", {}, read_only=True, lock_work=False)
        self.assertEqual("codex", agent.run.call_args.args[2])
        service._run(self.store, InboundMessage(channel, "supervisor", "alice", "", NOW.isoformat()),
                     "alice", "supervise", {})
        self.assertEqual("codex", agent.run.call_args.args[2])
        self.assertEqual("claude", agent.run.call_args.kwargs["catalog_adapter"])

    def test_issue_catalog_switch_without_argument_reports_choice_without_writing(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import Mock
        channel = ChannelRef("discord", "thread-1")
        binding = IssueBinding(42, self.root / "issue-42", "discord", "thread-1")
        service = ConversationService(self.root, self.root / "identities.json",
                                      ConversationConfig("chat", "supervise", "codex"), Mock())
        identities = Mock()
        identities.assignee.return_value = True
        self.store.initialize_owner(channel.channel_key)
        message = InboundMessage(channel, "show-catalog", "alice",
                                 "/switch-ai-catalog", NOW.isoformat())
        reply = service._handle_authorized(self.store, binding, message,
                                           {"repository": "owner/repo"}, identities,
                                           SimpleNamespace(developer_id="alice"))
        self.assertIn("Current catalog AI for this issue: codex", reply.text)
        self.assertIn({"label": "Codex ✓", "command": "!switch-ai-catalog codex"}, reply.actions)
        self.assertIn({"label": "Claude", "command": "!switch-ai-catalog claude"}, reply.actions)
        self.assertFalse((self.store.state_dir / "catalog-ai.json").exists())
        help_message = InboundMessage(channel, "help-catalog", "alice",
                                      "/switch-ai-catalog --help", NOW.isoformat())
        help_text = service._command_help(help_message, "switch-ai-catalog").text
        self.assertIn(".ai-evo-work/conversations/config.json", help_text)

    def test_direct_issue_skill_uses_catalog_ai_selection(self) -> None:
        from unittest.mock import Mock
        channel = ChannelRef("discord", "thread-1")
        binding = IssueBinding(42, self.root / "issue-42", "discord", "thread-1")
        contexts = Mock()
        contexts.project = self.root
        contexts.bound_issue.return_value = {"coordinator_root": str(self.root)}
        agent = Mock()
        agent.invoke_skill.return_value = {"output": "done"}
        service = ConversationService(self.root, self.root / "identities.json",
                                      ConversationConfig("chat", "supervise", "codex"),
                                      agent, contexts)
        self.store.initialize_owner(channel.channel_key)
        self.store.set_ai_adapter(channel, "claude", kind="catalog")
        message = InboundMessage(channel, "skill-turn", "alice", "/sample", NOW.isoformat())
        with patch("ai_evo_skills.conversation_service.project_skill_names", return_value=["sample"]):
            reply = service._invoke_project_skill(self.store, binding, message, "alice", "sample",
                                                  kind="cmd")
        self.assertIn("done", reply.text)
        self.assertEqual("claude", agent.invoke_skill.call_args.args[4])

    def test_unreadable_issue_metadata_returns_error_reply(self) -> None:
        service = ConversationService(self.root, self.root / "identities.json",
                                      ConversationConfig("chat", "supervise", "codex"), object())
        binding = IssueBinding(42, self.root / "issue-42", "discord", "thread-1")
        metadata_path = binding.issue_path / "issue-metadata.json"
        for language, contents, expected in (
            ("it", None, "impossibile leggere i metadati"),
            ("en", "{invalid", "cannot read the issue metadata"),
        ):
            with self.subTest(language=language):
                if contents is not None:
                    metadata_path.write_text(contents)
                message = InboundMessage(ChannelRef("discord", "thread-1"),
                                         f"metadata-{language}", "user-1", "!resume",
                                         NOW.isoformat(), language=language)
                with patch.object(IssueConversationStore, "language", return_value=language):
                    replies = service.handle(binding, message)
                self.assertEqual(1, len(replies))
                self.assertEqual("error", replies[0].kind)
                self.assertIn(expected, replies[0].text)
                self.assertIn("issue-metadata.json", replies[0].text)

    def test_english_replies_translate_legacy_italian_messages(self) -> None:
        cases = {
            "Il catalogo delle skill non è configurato.": "The skill catalog is not configured.",
            "La scelta del contesto non è configurata.": "Context selection is not configured.",
            "Solo l'Assignee titolare può scegliere il contesto.":
                "Only the owning Assignee may select the context.",
            "Scegli il contesto della issue con /context prima di proseguire.":
                "Select the issue context with /context before continuing.",
            "Skill del progetto non trovata: acme-recipe-missing.":
                "Project skill not found: acme-recipe-missing.",
        }
        for italian, english in cases.items():
            with self.subTest(message=italian):
                self.assertEqual(english, translate(italian, "en"))
                self.assertEqual(italian, translate(italian, "it"))

    def test_conversation_routes_models_by_turn_role(self) -> None:
        value = default_value("claude")
        value["routes"]["inquiry"] = "claude-fast"
        value["routes"]["supervisor"] = "claude-strong"
        value["reasoning"]["inquiry"] = "low"
        value["reasoning"]["supervisor"] = "high"

        class Agent:
            def __init__(self):
                self.options = []

            def run(self, _turn, _command, _adapter, _inputs, _artifacts, **options):
                self.options.append((options.get("model"), options.get("reasoning")))
                return {"status": "answered"}

        agent = Agent()
        service = ConversationService(self.root, self.root / "identities.json",
                                      ConversationConfig("chat", "supervise", "claude"), agent,
                                      model_routing=ModelRouting("claude", value["routes"], value["reasoning"]))
        message = InboundMessage(ChannelRef("discord", "thread-1"), "model-route", "user-1",
                                 "Question?", NOW.isoformat())
        service._run(self.store, message, "alice", "chat", {}, read_only=True,
                     lock_work=False, model_route="inquiry")
        self.store.initialize_owner("discord")
        service._run(self.store, message, "alice", "supervise", {})
        self.assertEqual([("claude-fast", "low"), ("claude-strong", "high")], agent.options)

    def test_workflow_status_separates_last_event_from_unfinished_step(self) -> None:
        path = self.root / "issue-42/activity/events.jsonl"
        path.parent.mkdir()
        records = [
            ("main:recipe:start", "main", "recipe", "started"),
            ("main:step:implement_issue:started", "main", "implement_issue", "started"),
            ("main:note:progress", "main", "Code changes", "progress"),
            ("sync:step:sync_base:started", "sync", "sync_base", "started"),
            ("sync:step:sync_base:completed", "sync", "sync_base", "completed"),
        ]
        with path.open("w", encoding="utf-8") as stream:
            for sequence, (event_id, session, activity, status) in enumerate(records, 1):
                stream.write(json.dumps({
                    "schema_version": 1, "sequence": sequence, "event_id": event_id,
                    "recorded_at": "2026-12-02T13:39:20Z", "issue": 42,
                    "session": session, "recipe": "test-recipe", "command": "test-command",
                    "activity": activity, "status": status,
                }) + "\n")
        summary = workflow_status(self.root, 42, "en")
        self.assertIn("- 🟡 Workflow: in progress (recorded) — implement_issue", summary)
        self.assertIn("- 🟢 Latest event: sync_base — completed", summary)
        self.assertIn("- 🟡 Last note (historical): Code changes — progress", summary)
        self.assertIn("- ⚪ AI process: unverified by activity records", summary)
        self.assertIn("- 🟡 Workflow: in corso (stato registrato) — implement_issue",
                      workflow_status(self.root, 42, "it"))
        service = ConversationService(self.root, self.root / "identities.json",
                                      ConversationConfig("chat", "supervise", "codex"), object())
        message = InboundMessage(ChannelRef("discord", "thread-1"), "status", "user-1",
                                 "/status", NOW.isoformat())
        self.assertIn("no interrupted assignment to resume", service._status_recovery_hint(
            self.store, self.store.snapshot(), message, is_assignee=True))

    def test_workflow_status_marks_truncated_note(self) -> None:
        path = self.root / "issue-42/activity/events.jsonl"
        path.parent.mkdir()
        path.write_text(json.dumps({
            "schema_version": 1, "sequence": 1, "event_id": "note:v1:long",
            "recorded_at": "2026-12-02T13:39:20Z", "issue": 42,
            "session": "main", "recipe": "test-recipe", "command": "test-command",
            "activity": "Decision needed (" + "x" * 200, "status": "waiting",
        }) + "\n")
        summary = workflow_status(self.root, 42, "en")
        self.assertIn("… — waiting at 2026-12-02T13:39:20Z", summary)

    def test_detailed_progress_reports_run_recipe_checkpoint_and_process_evidence(self) -> None:
        issue = self.root / "issue-42"
        run = issue / "supervisor/runs/run-005"
        run.mkdir(parents=True)
        (issue / "supervisor/state.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "current_assignment": "run-005",
            "status": "active", "profile": "supervised-draft-prs"}))
        (run / "assignment.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "assignment_id": "run-005", "status": "active",
            "profile": "supervised-draft-prs", "assigned_at": NOW.isoformat()}))
        (run / "run.json").write_text(json.dumps({
            "schema_version": 1, "assignment_id": "run-005", "status": "active", "events": 1}))
        (run / "001-event.json").write_text(json.dumps({
            "schema_version": 1, "recorded_at": NOW.isoformat(), "event": {
                "type": "decision", "decision": {
                    "recipe": "acme-recipe-04-recover-interrupted-implementation"}}}))
        attempt = issue / "attempt-01"
        attempt.mkdir()
        (attempt / "04-implementation-recovery.json").write_text(json.dumps({
            "schema_version": 1, "kind": "implementation-recovery", "issue": 42,
            "attempt": "attempt-01", "status": "incomplete",
            "completed_phase": "pre-tests-completed", "remaining_phase": "implementation-applied",
            "previous_assignment_id": "run-004"}))
        detail = detailed_progress(issue, 42, None, "it")
        self.assertIn("run-005 attivo", detail)
        self.assertIn("acme-recipe-04-recover-interrupted-implementation", detail)
        self.assertIn("pre-tests-completed", detail)
        self.assertIn("prossima implementation-applied", detail)
        self.assertIn("nessun turno attivo registrato", detail)
        self.assertIn("Worker e stato Git attuale: non verificati", detail)
        english = detailed_progress(issue, 42, {"pid": 99999999, "start_ticks": 1}, "en")
        self.assertIn("recorded turn process is no longer live", english)
        self.assertIn("next implementation-applied", english)
        live = detailed_progress(issue, 42, {"pid": os.getpid(),
                                             "start_ticks": int(_birth(os.getpid())),
                                             "started_at": NOW.isoformat()}, "en")
        self.assertIn(f"Turn process: active (PID {os.getpid()})", live)

    def test_completed_recipe_after_released_run_auto_continues_once(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import Mock

        issue = self.root / "issue-42"
        run = issue / "supervisor/runs/run-008"
        run.mkdir(parents=True)
        (issue / "supervisor/state.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "current_assignment": "run-008",
            "status": "released", "profile": "supervised-draft-prs",
            "supervisor": "conversation:discord:alice:" + "a" * 32,
            "updated_at": "2026-12-07T17:11:25Z"}))
        (run / "assignment.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "assignment_id": "run-008",
            "status": "released", "profile": "supervised-draft-prs",
            "supervisor": "conversation:discord:alice:" + "a" * 32}))
        (run / "run.json").write_text(json.dumps({
            "schema_version": 1, "assignment_id": "run-008", "status": "released", "events": 1}))
        (run / "001-event.json").write_text(json.dumps({
            "schema_version": 1, "sequence": 1, "recorded_at": "2026-12-07T17:11:25Z",
            "event": {"type": "recipe-result", "status": "incomplete"}}))
        name = "issue-42/attempt-01/layers/L0/04-implement-attempt-01"
        session = self.root / name
        session.mkdir(parents=True)
        (session / "session.json").write_text(json.dumps({
            "schema_version": 1, "session_name": name, "recipe_name": "project-recipe-04",
            "status": "completed", "entries": [{"complete": True, "outcome": "succeeded"}]}))
        activity = issue / "activity"
        activity.mkdir()
        (activity / "current.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "session": name, "recipe": "project-recipe-04",
            "event_id": f"{name}:recipe:complete", "status": "completed",
            "recorded_at": "2026-12-07T18:38:55Z"}))
        self.store.initialize_owner("discord")
        self.store.set_supervisor_notice("Vecchia domanda del run", waiting=True,
                                         profile="supervised-draft-prs")
        service = ConversationService(self.root, self.root / "identities.json",
                                      ConversationConfig("chat", "supervise", "codex"), Mock())
        message = InboundMessage(ChannelRef("discord", "thread"), "status-42", "alice",
                                 "/status", NOW.isoformat(), language="it")
        response = service._handle_authorized(
            self.store, IssueBinding(42, issue, "discord", "thread"), message,
            {"repository": "owner/repo", "assignees": ["alice"]},
            Mock(assignee=Mock(return_value=True)), SimpleNamespace(developer_id="alice"))
        self.assertIn("recipe precedente è stata completata", response.text)
        self.assertIn("proseguirà automaticamente", response.text)
        self.assertNotIn("Vecchia domanda del run", response.text)
        self.assertFalse(response.actions)
        detail = detailed_progress(issue, 42, None, "it")
        self.assertIn("evento supervisor sopra è storico", detail)
        self.assertIn("project-recipe-04 completata", detail)
        (issue / "issue-metadata.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "repository": "owner/repo", "assignees": ["alice"]}))
        discord = issue / "discord"
        discord.mkdir()
        (discord / "state.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "thread": {
                "id": "33333333333333342", "channel_id": "22222222222222222",
                "name": "issue-42", "archived": False, "locked": False,
                "confirmed_at": NOW.isoformat()}}))
        identities = Mock()
        identities.by_developer = {"alice": SimpleNamespace(
            developer_id="alice",
            may_access=lambda repository: repository == "owner/repo",
            external_accounts=(("discord", "user-1"),))}
        identities.assignee.return_value = True
        bridge = DiscordGatewayBridge(self.root, "22222222222222222", "11111111111111111",
                                      Mock(get_thread=Mock(return_value={
                                          "parent_id": "22222222222222222", "archived": False,
                                          "locked": False})), service)
        bridge.bot_user_id = "66666666666666666"
        sent = []
        bridge.sink = SimpleNamespace(send=sent.append)
        receipts = issue / "conversations/auto-continuations"
        receipts.mkdir()
        receipt = receipts / (hashlib.sha256(name.encode()).hexdigest() + ".json")
        receipt.write_text(json.dumps({
            "schema_version": 1, "issue": 42, "session": name,
            "profile": "supervised-draft-prs", "status": "claimed",
            "bridge_pid": 99999999, "bridge_start_ticks": 1}))
        receipt.chmod(0o600)
        with patch("ai_evo_skills.conversation_service.IdentityDirectory.load", return_value=identities), \
                patch.object(service, "_supervise", side_effect=lambda store, binding, message, actor, profile:
                             service._reply(message, "workflow_result", "Review 05 avviata")) as supervise:
            ready = bridge.recovered_continuations()
            self.assertEqual(1, len(ready))
            bridge.process_auto_continuation(ready[0])
            bridge.process_auto_continuation(ready[0])
        supervise.assert_called_once()
        self.assertEqual("supervised-draft-prs", supervise.call_args.args[4])
        self.assertEqual(["Review 05 avviata"], [item.text for item in sent])
        self.assertEqual("finished", json.loads(receipt.read_text())["status"])
        (session / "session.json").write_text(json.dumps({
            "schema_version": 1, "session_name": name, "recipe_name": "project-recipe-04",
            "status": "incomplete", "entries": [{"complete": False, "outcome": "succeeded"}]}))
        self.assertNotIn("Checkpoint successivo", detailed_progress(issue, 42, None, "it"))
        self.assertFalse(bridge.recovered_continuations())

    def test_station_progress_uses_current_attempt_and_goal(self) -> None:
        write_progression(self.root)
        issue = self.root / "issue-42"
        run = issue / "supervisor/runs/run-001"
        run.mkdir(parents=True)
        state = {"schema_version": 1, "issue": 42, "current_assignment": "run-001",
                 "status": "active", "profile": "supervised-draft-prs"}
        (issue / "supervisor/state.json").write_text(json.dumps(state))
        (run / "assignment.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "assignment_id": "run-001",
            "status": "active", "profile": "supervised-draft-prs"}))
        (run / "run.json").write_text(json.dumps({
            "schema_version": 1, "assignment_id": "run-001", "status": "active", "events": 1}))
        (run / "001-event.json").write_text(json.dumps({
            "schema_version": 1, "event": {"type": "decision", "decision": {
                "recipe": "demo-recipe-04-implement-github-issue"}}}))
        attempt = issue / "attempt-01"
        for stage, name in ((1, "refine"), (2, "analyze"), (3, "breakdown")):
            session = attempt / f"{stage:02d}-{name}-attempt-01"
            session.mkdir(parents=True)
            (session / "session.json").write_text(json.dumps({
                "schema_version": 1, "session_name": f"issue-42/attempt-01/{session.name}",
                "status": "completed", "entries": [{"complete": True, "outcome": "succeeded"}]}))
            if stage == 3:
                (session / "issue-42-breakdown.json").write_text(json.dumps({
                    "schema_version": 1, "mode": "single"}))
        result = station_progress(issue, 42, "it", project=self.root)
        self.assertIn("PR draft (08)", result)
        self.assertIn("[███░░░░] 3/7 (43%)", result)
        validation = {"issue": 42, "attempt": 1, "validation": {"status": "approved"}}
        self.assertIn("[███░░░░] 3/7 (44%)", station_progress(issue, 42, "it", validation, self.root))
        for stale in ({"issue": 42, "attempt": 1, "validation": {"status": "stale"}},
                      {"issue": 42, "attempt": 2, "validation": {"status": "approved"}}):
            self.assertIn("[███░░░░] 3/7 (43%)", station_progress(issue, 42, "it", stale, self.root))
        self.assertIn("00·", result)
        self.assertIn("04▶", result)
        self.assertIn("06·", result)
        breakdown = attempt / "03-breakdown-attempt-01/issue-42-breakdown.json"
        breakdown.write_text(json.dumps({"schema_version": 1, "mode": "stacked"}))
        self.assertIn("[███░░░░░] 3/8 (38%)", station_progress(issue, 42, "it", project=self.root))
        breakdown.write_text(json.dumps({"schema_version": 1, "mode": "single"}))
        stale = attempt / "07-push-attempt-01"
        stale.mkdir()
        (stale / "session.json").write_text(json.dumps({
            "schema_version": 1, "session_name": "issue-42/attempt-01/07-push-attempt-01",
            "status": "completed", "entries": [{"complete": True, "outcome": "succeeded"}]}))
        self.assertIn("[███░░░░] 3/7", station_progress(issue, 42, "it", project=self.root))
        state["profile"] = "supervised-branch-only"
        (issue / "supervisor/state.json").write_text(json.dumps(state))
        assignment = json.loads((run / "assignment.json").read_text())
        assignment["profile"] = "supervised-branch-only"
        (run / "assignment.json").write_text(json.dumps(assignment))
        self.assertIn("[███░░░] 3/6 (50%)", station_progress(issue, 42, "en", project=self.root))
        self.assertNotIn("08", station_progress(issue, 42, "en", project=self.root))
        breakdown_session = attempt / "03-breakdown-attempt-01/session.json"
        breakdown_record = json.loads(breakdown_session.read_text())
        breakdown_record["status"] = "active"
        breakdown_session.write_text(json.dumps(breakdown_record))
        self.assertIn("[██░░░░░] 2/7 (29%)", station_progress(issue, 42, "it", project=self.root))
        self.assertIn("[██░░░░░] 2/7 (30%)", station_progress(issue, 42, "it", validation, self.root))

    def test_station_progress_skips_refinement_when_analysis_started_existing_issue(self) -> None:
        write_progression(self.root)
        issue = self.root / "issue-42"
        run = issue / "supervisor/runs/run-001"
        run.mkdir(parents=True)
        (issue / "supervisor/state.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "current_assignment": "run-001",
            "status": "completed", "profile": "supervised-draft-prs"}))
        (run / "assignment.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "assignment_id": "run-001",
            "status": "completed", "profile": "supervised-draft-prs"}))
        (run / "run.json").write_text(json.dumps({
            "schema_version": 1, "assignment_id": "run-001", "status": "completed"}))
        attempt = issue / "attempt-01"
        for stage, name in ((2, "analyze"), (3, "breakdown"), (4, "implement"),
                            (5, "review"), (7, "push"), (8, "submit")):
            session = attempt / f"{stage:02d}-{name}-attempt-01"
            session.mkdir(parents=True)
            (session / "session.json").write_text(json.dumps({
                "schema_version": 1, "session_name": f"issue-42/attempt-01/{session.name}",
                "status": "completed", "entries": [{"complete": True, "outcome": "succeeded"}]}))
            if stage == 3:
                (session / "issue-42-breakdown.json").write_text(json.dumps({
                    "schema_version": 1, "mode": "single"}))
        progress = station_progress(issue, 42, "it", project=self.root)
        self.assertIn("[██████] 6/6 (100%)", progress)
        self.assertIn("01·", progress)
        self.assertIn("08✓", progress)

    def test_station_progress_counts_active_recipe_from_nested_supervisor_decision(self) -> None:
        write_progression(self.root)
        issue = self.root / "issue-42"
        run = issue / "supervisor/runs/run-001"
        run.mkdir(parents=True)
        (issue / "supervisor/state.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "current_assignment": "run-001",
            "status": "active", "profile": "supervised-draft-prs"}))
        (run / "assignment.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "assignment_id": "run-001",
            "status": "active", "profile": "supervised-draft-prs"}))
        (run / "run.json").write_text(json.dumps({
            "schema_version": 1, "assignment_id": "run-001", "status": "active", "events": 1}))
        (run / "001-event.json").write_text(json.dumps({
            "schema_version": 1, "event": {"event": {"type": "next-phase-resolved", "event": {
                "decision": {"recipe": "demo-recipe-03-station"}}}}}))
        attempt = issue / "attempt-01"
        analysis = attempt / "02-analyze-attempt-01"
        analysis.mkdir(parents=True)
        (analysis / "session.json").write_text(json.dumps({
            "schema_version": 1, "session_name": "issue-42/attempt-01/02-analyze-attempt-01",
            "status": "completed", "entries": [{"complete": True, "outcome": "succeeded"}]}))
        session = "issue-42/attempt-01/03-breakdown-attempt-01"
        activity = issue / "activity"
        progress = activity / "recipe-progress"
        progress.mkdir(parents=True)
        (activity / "current.json").write_text(json.dumps({
            "issue": 42, "recipe": "demo-recipe-03-station", "session": session}))
        (progress / f"{hashlib.sha256(session.encode()).hexdigest()}.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "session": session,
            "recipe": "demo-recipe-03-station", "plan_sha256": "a" * 64,
            "results_count": 3, "status": "ready", "completed_steps": 3, "total_steps": 6,
            "completed_weight": 8, "total_weight": 13, "current_command": "record-plan"}))
        result = station_progress(issue, 42, "it", project=self.root)
        self.assertIn("[█░░░░░░] 1/7 (23%)", result)
        self.assertIn("Stazione 03: 62% (3/6 step, 3 rimanenti)", result)

    def test_station_progress_ignores_released_decision_superseded_by_checkpoints(self) -> None:
        write_progression(self.root)
        issue = self.root / "issue-42"
        run = issue / "supervisor/runs/run-001"
        run.mkdir(parents=True)
        (issue / "supervisor/state.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "current_assignment": "run-001",
            "status": "released", "profile": "supervised-draft-prs"}))
        (run / "assignment.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "assignment_id": "run-001",
            "status": "released", "profile": "supervised-draft-prs"}))
        (run / "run.json").write_text(json.dumps({
            "schema_version": 1, "assignment_id": "run-001", "status": "released", "events": 1}))
        event_path = run / "001-event.json"
        event = {"schema_version": 1, "recorded_at": "2026-12-07T23:35:51Z",
                 "event": {"type": "decision", "decision": {"recipe": "demo-recipe-04-implement-github-issue"}}}
        event_path.write_text(json.dumps(event))
        attempt = issue / "attempt-01"
        for stage, name in ((2, "analyze"), (3, "breakdown"), (4, "implement"),
                            (5, "review"), (7, "push"), (8, "submit")):
            session = attempt / f"{stage:02d}-{name}-attempt-01"
            session.mkdir(parents=True)
            (session / "session.json").write_text(json.dumps({
                "schema_version": 1, "session_name": f"issue-42/attempt-01/{session.name}",
                "status": "completed", "updated_at": "2026-12-08T16:33:23Z",
                "entries": [{"complete": True, "outcome": "succeeded"}]}))
            if stage == 3:
                (session / "issue-42-breakdown.json").write_text(json.dumps({
                    "schema_version": 1, "mode": "single"}))
        activity = issue / "activity"
        activity.mkdir()
        (activity / "current.json").write_text(json.dumps({
            "issue": 42, "recipe": "demo-recipe-04-implement-github-issue",
            "session": "issue-42/attempt-01/04-implement-attempt-01"}))
        session_name = "issue-42/attempt-01/04-implement-attempt-01"
        receipt_root = activity / "recipe-progress"
        receipt_root.mkdir()
        (receipt_root / f"{hashlib.sha256(session_name.encode()).hexdigest()}.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "session": session_name,
            "recipe": "demo-recipe-04-implement-github-issue", "plan_sha256": "a" * 64,
            "results_count": 2, "status": "ready", "completed_steps": 2, "total_steps": 8,
            "completed_weight": 3, "total_weight": 20,
            "current_command": "enabu-cmd-implement-github-issue"}))

        progress = station_progress(issue, 42, "it", project=self.root)
        self.assertIn("[██████] 6/6 (100%)", progress)
        self.assertIn("08✓", progress)
        self.assertNotIn("Stazione 04:", progress)

        event["recorded_at"] = "2026-12-09T00:00:00Z"
        event_path.write_text(json.dumps(event))
        progress = station_progress(issue, 42, "it", project=self.root)
        self.assertIn("04▶", progress)
        self.assertNotIn("08✓", progress)
        self.assertIn("Stazione 04: 15% (2/8 step, 6 rimanenti)", progress)

    def test_workflow_status_explains_interrupted_supervisor_and_timeout(self) -> None:
        issue_root = self.root / "issue-42"
        activity = issue_root / "activity/events.jsonl"
        activity.parent.mkdir()
        activity.write_text("\n".join(json.dumps({
            "schema_version": 1, "sequence": sequence, "event_id": event_id,
            "recorded_at": "2026-12-02T21:39:25Z", "issue": 42,
            "session": "issue-42/attempt-01/04-implement-attempt-01",
            "recipe": "test-recipe", "command": "test-command",
            "activity": name, "status": "started",
        }) for sequence, event_id, name in (
            (1, "issue-42/attempt-01/04-implement-attempt-01:recipe:start", "test-recipe"),
            (2, "issue-42/attempt-01/04-implement-attempt-01:step:implement_issue:started", "implement_issue"))) + "\n")
        supervisor = issue_root / "supervisor"
        supervisor.mkdir()
        (supervisor / "state.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "status": "interrupted", "current_assignment": "run-002",
            "profile": "supervised-draft-prs", "updated_at": "2026-12-02T21:53:01Z"}))
        assignment = supervisor / "runs/run-002/assignment.json"
        assignment.parent.mkdir(parents=True)
        assignment.write_text(json.dumps({"schema_version": 1, "issue": 42, "turn_id": "a" * 32}))
        diagnostic = issue_root / "conversations/artifacts" / ("a" * 32) / "diagnostic.json"
        diagnostic.parent.mkdir(parents=True)
        diagnostic.write_text(json.dumps({"code": "execution-timeout", "message": "secret details"}))

        italian = workflow_status(self.root, 42, "it")
        self.assertIn("Workflow: interrotto durante implement_issue", italian)
        self.assertIn("Supervisor: interrotto (timeout dell'esecuzione) alle 2026-12-02T21:53:01Z", italian)
        self.assertNotIn("/resume", italian)
        self.assertNotIn("secret details", italian)
        english = workflow_status(self.root, 42, "en")
        self.assertIn("Workflow: interrupted during implement_issue", english)
        self.assertIn("Supervisor: interrupted (execution timed out) at 2026-12-02T21:53:01Z", english)
        self.assertNotIn("/resume", english)

        diagnostic.unlink()
        self.assertIn("turno fermato o terminato in errore", workflow_status(self.root, 42, "it"))

    def test_resume_delegates_only_consistent_interrupted_assignment(self) -> None:
        worklog = self.root / "issue-42"
        (worklog / "issue-metadata.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "repository": "owner/repo", "assignees": ["alice-gh"]}))
        identity_dir = self.root / "conversations"
        identity_dir.mkdir(mode=0o700)
        identities = identity_dir / "identities.json"
        identities.write_text(json.dumps({"schema_version": 1, "identities": [{
            "developer_id": "alice", "display_name": "Alice", "github_login": "alice-gh",
            "git_emails": [], "git_names": [], "external_accounts": [
                {"adapter": "discord", "external_user_id": "user-1"}],
            "role": "developer", "enabled": True, "can_create_issue": False,
            "repository_allowlist": ["owner/repo"]}]}))
        identities.chmod(0o600)

        class Agent:
            def __init__(self):
                self.calls = []

            def running_count(self):
                return 2

            def run(self, turn_id, command, adapter, inputs, artifacts, **options):
                self.calls.append((command, inputs, adapter))
                return {"status": "incomplete", "issue": 42, "profile": inputs["profile"],
                        "reason": "Recovery checkpoint saved.", "missing_inputs": []}

        agent = Agent()
        service = ConversationService(self.root, identities,
                                      ConversationConfig("chat", "supervise", "codex"), agent)
        binding = IssueBinding(42, worklog, "discord", "thread-1")
        channel = ChannelRef("discord", "thread-1")

        def send(message_id, content, user="user-1"):
            return service.handle(binding, InboundMessage(
                channel, message_id, user, discord_command_text(content), NOW.isoformat()))[0]

        self.assertEqual("progress", parse_command(discord_command_text("!progress")).name)
        self.assertEqual("command_result", send("initial-progress", "!progress").kind)
        self.assertEqual("progressbar", parse_command(discord_command_text("!progressbar")).name)
        missing_progression = send("initial-progressbar", "!progressbar")
        self.assertEqual("error", missing_progression.kind)
        self.assertIn("progression mapping", missing_progression.text)
        self.assertEqual("queue", parse_command(discord_command_text("!queue")).name)
        queue_reply = service.handle(binding, InboundMessage(
            channel, "queue-with-snapshot", "user-1", "/queue", NOW.isoformat()),
            queue_snapshot={"total": 3, "issue": 2, "next": ["resume", "message"]})[0]
        self.assertEqual("command_result", queue_reply.kind)
        self.assertIn("Waiting Discord messages: 2 for this issue; 3 in the bridge", queue_reply.text)
        self.assertIn("Next types in this issue queue: resume, message", queue_reply.text)
        self.assertIn("Native AI executions in the bridge (all issues): 2", queue_reply.text)
        self.assertIn("Bridge subagents: 0", queue_reply.text)
        self.assertEqual([], agent.calls)

        self.assertEqual("resume", parse_command("/resume").name)
        self.assertEqual("/resume", discord_command_text("!resume"))
        self.assertEqual("error", send("no-assignment", "!resume").kind)
        self.assertEqual([], agent.calls)

        run_root = worklog / "supervisor/runs/run-002"
        run_root.mkdir(parents=True)
        state = {"schema_version": 1, "issue": 42, "status": "interrupted",
                 "current_assignment": "run-002", "profile": "supervised-draft-prs",
                 "supervisor": "conversation:discord:alice:old-turn"}
        assignment = {"schema_version": 1, "issue": 42, "assignment_id": "run-002",
                      "status": "interrupted", "profile": "supervised-draft-prs",
                      "supervisor": state["supervisor"], "turn_id": "old-turn"}
        (worklog / "supervisor/state.json").write_text(json.dumps(state))
        assignment_path = run_root / "assignment.json"
        assignment_path.write_text(json.dumps(assignment))
        (run_root / "run.json").write_text(json.dumps({
            "schema_version": 1, "assignment_id": "run-002", "status": "interrupted"}))
        self.assertEqual("error", send("other-channel", "!resume", "user-unknown").kind)
        assignment["profile"] = "supervised-local"
        assignment_path.write_text(json.dumps(assignment))
        self.assertIn("recovery records are inconsistent", send("status-wrong-profile", "!status").text)
        self.assertNotIn("Use /resume", send("status-wrong-profile-2", "!status").text)
        self.assertEqual("error", send("wrong-profile", "!resume").kind)
        self.assertEqual([], agent.calls)
        assignment["profile"] = "supervised-draft-prs"
        assignment_path.write_text(json.dumps(assignment))

        self.assertIn("Use /resume", send("status-resumable", "!status").text)
        state_for_hint = self.store.snapshot()
        status_message = InboundMessage(channel, "status-hint", "user-1", "/status", NOW.isoformat())
        self.assertIn("Request ownership with /take", service._status_recovery_hint(
            self.store, {**state_for_hint, "owner_channel": "cli"}, status_message,
            is_assignee=True))
        self.assertIn("issue Assignee must request recovery", service._status_recovery_hint(
            self.store, state_for_hint, status_message, is_assignee=False))
        self.store.start_work("discord", "alice", "active-turn")
        self.assertIn("conversation turn is recorded as active", send("status-active", "!status").text)
        self.assertNotIn("Use /resume", send("status-active-2", "!status").text)
        self.store.finish_work("active-turn")

        state["status"] = "active"
        (worklog / "supervisor/state.json").write_text(json.dumps(state))
        self.assertIn("supervisor is still marked active", send("status-active-assignment", "!status").text)
        self.assertNotIn("Use /resume", send("status-active-assignment-2", "!status").text)
        state["status"] = "interrupted"
        (worklog / "supervisor/state.json").write_text(json.dumps(state))

        response = send("resume", "!resume")
        self.assertEqual("input_request", response.kind)
        self.assertIn("Recovery checkpoint saved.", response.text)
        self.assertEqual("supervise", agent.calls[0][0])
        self.assertEqual("supervised-draft-prs", agent.calls[0][1]["profile"])
        self.assertEqual("resume-interrupted-implementation", agent.calls[0][1]["requested_action"])
        self.assertEqual("42", agent.calls[0][1]["issue"])
        self.assertEqual("codex", agent.calls[0][2])
        self.assertIsNone(self.store.snapshot()["active_work"])
        self.store.set_pending({"schema_version": 1, "issue": 42, "kind": "supervisor_input",
                                "profile": "supervised-draft-prs", "missing_inputs": ["branch"],
                                "question_at": NOW.isoformat()})
        self.assertIn("Answer the pending supervisor question", send("status-pending", "!status").text)
        self.assertNotIn("Use /resume", send("status-pending-2", "!status").text)
        self.assertEqual("error", send("resume-pending", "!resume").kind)
        self.assertEqual(1, len(agent.calls))

        self.store.set_pending(None)
        next_turn = agent.calls[0][1]["turn_id"]
        next_owner = agent.calls[0][1]["owner"]
        next_run = worklog / "supervisor/runs/run-003"
        next_run.mkdir()
        state.update(status="released", current_assignment="run-003", supervisor=next_owner)
        (worklog / "supervisor/state.json").write_text(json.dumps(state))
        (next_run / "assignment.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "assignment_id": "run-003",
            "status": "released", "profile": "supervised-draft-prs",
            "supervisor": next_owner, "turn_id": next_turn,
            "previous_assignment": "run-002", "release_reason": "Recovery segment incomplete"}))
        (next_run / "run.json").write_text(json.dumps({
            "schema_version": 1, "assignment_id": "run-003", "status": "released"}))
        attempt = worklog / "attempt-01"
        session = attempt / "04-implement-attempt-01"
        session.mkdir(parents=True)
        (session / "session.json").write_text(json.dumps({"complete": False}))
        cursor_path = attempt / "04-implementation-recovery.json"
        cursor = {"schema_version": 1, "kind": "implementation-recovery", "issue": 42,
                  "attempt": "attempt-01", "implementation_session": "04-implement-attempt-01",
                  "profile": "supervised-draft-prs", "previous_assignment_id": "run-003",
                  "previous_turn_id": next_turn, "origin_assignment_id": "run-002",
                  "branch": "feature/issue-42", "worktree": str(self.root),
                  "base_oid": "a" * 40, "head_oid": "a" * 40, "status_digest": "c" * 64,
                  "completed_phase": "pre-tests-completed", "remaining_phase": "implementation",
                  "status": "incomplete", "remote_effects": "none-verified",
                  "updated_at": NOW.isoformat()}
        activity_path = worklog / "activity/events.jsonl"
        activity_path.parent.mkdir()
        activity_path.write_text(json.dumps({
            "schema_version": 1, "sequence": 1, "event_id": "recovery:step:implement_issue:started",
            "recorded_at": NOW.isoformat(), "issue": 42, "session": "recovery",
            "recipe": "test-recipe", "command": "test-command", "activity": "implement_issue",
            "status": "started"}) + "\n")
        (next_run / "run.json").write_text(json.dumps({
            "schema_version": 1, "assignment_id": "run-003", "status": "released", "events": 1}))
        (next_run / "001-event.json").write_text(json.dumps({
            "schema_version": 1, "sequence": 1, "event": {
                "type": "waiting", "reason": "Recovery segment incomplete"}}))
        no_checkpoint_status = send("status-no-checkpoint", "!status").text
        self.assertNotIn("Use /resume", no_checkpoint_status)
        self.assertNotIn("/run supervised-draft-prs", no_checkpoint_status)
        self.assertEqual("error", send("resume-no-checkpoint", "!resume").kind)
        self.assertEqual(1, len(agent.calls))
        cursor_path.write_text(json.dumps(cursor))
        checkpoint_status = send("status-checkpoint", "!status").text
        self.assertIn("Use /resume to continue from the verified recovery checkpoint", checkpoint_status)
        self.assertNotIn("/run supervised-draft-prs", checkpoint_status)
        self.assertEqual(["!resume"], [action["command"] for action in
                                        send("status-checkpoint-actions", "!status").actions])
        second = send("resume-checkpoint", "!resume")
        self.assertEqual("input_request", second.kind)
        self.assertEqual(2, len(agent.calls))
        self.assertEqual("resume-interrupted-implementation", agent.calls[1][1]["requested_action"])
        self.assertEqual("supervised-draft-prs", agent.calls[1][1]["profile"])
        self.assertNotEqual(next_turn, agent.calls[1][1]["turn_id"])
        self.assertEqual("discord", self.store.snapshot()["owner_channel"])

        third_turn = agent.calls[1][1]["turn_id"]
        third_owner = agent.calls[1][1]["owner"]
        third_run = worklog / "supervisor/runs/run-004"
        third_run.mkdir()
        state.update(current_assignment="run-004", supervisor=third_owner)
        (worklog / "supervisor/state.json").write_text(json.dumps(state))
        (third_run / "assignment.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "assignment_id": "run-004",
            "status": "released", "profile": "supervised-draft-prs",
            "supervisor": third_owner, "turn_id": third_turn,
            "previous_assignment": "run-003", "release_reason": "Recovery segment incomplete"}))
        (third_run / "run.json").write_text(json.dumps({
            "schema_version": 1, "assignment_id": "run-004", "status": "released"}))
        self.assertEqual("error", send("resume-no-begin", "!resume").kind)
        self.assertEqual(2, len(agent.calls))
        begin_path = third_run / "implementation-recovery-begin.json"
        begin = {"schema_version": 1, "kind": "implementation-recovery-begin", "issue": 42,
                 "attempt": "attempt-01", "assignment_id": "run-004", "turn_id": third_turn,
                 "profile": "supervised-draft-prs", "origin_assignment_id": "run-002",
                 "previous_assignment_id": "run-003",
                 "previous_checkpoint_sha256": hashlib.sha256(cursor_path.read_bytes()).hexdigest(),
                 "branch": cursor["branch"], "base_oid": cursor["base_oid"],
                 "head_oid": cursor["head_oid"], "status_digest": cursor["status_digest"],
                 "remaining_phase": cursor["remaining_phase"]}
        begin_path.write_text(json.dumps(begin))
        for field, invalid in (("previous_checkpoint_sha256", "0" * 64),
                               ("status_digest", "0" * 64), ("turn_id", "b" * 32),
                               ("remaining_phase", "consolidation-tests")):
            with self.subTest(begin_field=field):
                changed = {**begin, field: invalid}
                begin_path.write_text(json.dumps(changed))
                self.assertEqual("error", send(f"resume-bad-begin-{field}", "!resume").kind)
                self.assertEqual(2, len(agent.calls))
        begin_path.write_text(json.dumps(begin))
        cursor["previous_turn_id"] = "b" * 32
        cursor_path.write_text(json.dumps(cursor))
        self.assertEqual("error", send("resume-bad-previous-turn", "!resume").kind)
        cursor["previous_turn_id"] = next_turn
        cursor_path.write_text(json.dumps(cursor))
        begin["previous_checkpoint_sha256"] = hashlib.sha256(cursor_path.read_bytes()).hexdigest()
        begin_path.write_text(json.dumps(begin))
        self.assertIn("Use /resume to continue from the verified recovery checkpoint",
                      send("status-begin-checkpoint", "!status").text)
        self.assertEqual("input_request", send("resume-begin-checkpoint", "!resume").kind)
        self.assertEqual(3, len(agent.calls))
        self.assertNotEqual(third_turn, agent.calls[2][1]["turn_id"])
        self.assertEqual("resume-interrupted-implementation", agent.calls[2][1]["requested_action"])
        cursor.update(previous_assignment_id="run-004", previous_turn_id=third_turn,
                      completed_phase="implementation", remaining_phase="consolidation-tests")
        cursor_path.write_text(json.dumps(cursor))
        self.assertEqual("supervised-draft-prs", service._checkpoint_supervisor_profile(self.store))

        interrupted_segment = worklog / "supervisor/runs/run-005"
        interrupted_segment.mkdir()
        (interrupted_segment / "assignment.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "assignment_id": "run-005",
            "status": "interrupted", "profile": "supervised-draft-prs",
            "previous_assignment": "run-003"}))
        (interrupted_segment / "run.json").write_text(json.dumps({
            "schema_version": 1, "assignment_id": "run-005", "status": "interrupted", "events": 1}))
        (interrupted_segment / "001-event.json").write_text(json.dumps({
            "schema_version": 1, "event": {"decision": {"action": "execute-recipe"},
                                  "report": {"status": "implementation-recovery-required"}}}))
        current_assignment = json.loads((third_run / "assignment.json").read_text())
        (third_run / "assignment.json").write_text(json.dumps({
            **current_assignment, "previous_assignment": "run-005"}))
        self.assertEqual("supervised-draft-prs", service._checkpoint_supervisor_profile(self.store))
        (interrupted_segment / "implementation-recovery-begin.json").write_text("{}")
        with self.assertRaises(ConversationError):
            service._checkpoint_supervisor_profile(self.store)
        (third_run / "assignment.json").write_text(json.dumps(current_assignment))

        origin_assignment = json.loads((run_root / "assignment.json").read_text())
        origin_run = json.loads((run_root / "run.json").read_text())
        (run_root / "assignment.json").write_text(json.dumps({**origin_assignment, "status": "released"}))
        (run_root / "run.json").write_text(json.dumps({**origin_run, "status": "released", "events": 2}))
        (run_root / "002-event.json").write_text(json.dumps({
            "schema_version": 1, "sequence": 2,
            "event": {"type": "blocked", "action": "stop-and-preserve-state"}}))
        adoption_path = attempt / "04-preexisting-wip-adoption.json"
        adoption_path.write_text(json.dumps({
            "schema_version": 1, "kind": "preexisting-wip-adoption", "issue": 42,
            "attempt": "attempt-01", "origin_assignment_id": "run-002",
            "origin_turn_id": origin_assignment["turn_id"], "profile": "supervised-draft-prs",
            "branch": cursor["branch"], "worktree": cursor["worktree"],
            "base_oid": cursor["base_oid"]}))
        self.assertEqual("supervised-draft-prs", service._checkpoint_supervisor_profile(self.store))
        adoption_path.unlink()
        with self.assertRaises(ConversationError):
            service._checkpoint_supervisor_profile(self.store)
        (run_root / "assignment.json").write_text(json.dumps(origin_assignment))
        (run_root / "run.json").write_text(json.dumps(origin_run))

        for field, invalid in (("previous_turn_id", "b" * 32), ("previous_assignment_id", "run-002"),
                               ("origin_assignment_id", "run-001"),
                               ("base_oid", "invalid"), ("profile", "supervised-local"),
                               ("head_oid", "invalid"), ("status_digest", "invalid"),
                               ("remote_effects", "uncertain"), ("attempt", "attempt-02")):
            with self.subTest(field=field):
                changed = {**cursor, field: invalid}
                cursor_path.write_text(json.dumps(changed))
                with self.assertRaises(ConversationError):
                    service._checkpoint_supervisor_profile(self.store)
        cursor_path.write_text(json.dumps(cursor))
        (session / "session.json").write_text(json.dumps({"complete": True}))
        with self.assertRaises(ConversationError):
            service._checkpoint_supervisor_profile(self.store)
        (session / "session.json").write_text(json.dumps({"complete": False}))
        (run_root / "run.json").write_text(json.dumps({
            "schema_version": 1, "assignment_id": "run-002", "status": "completed"}))
        with self.assertRaises(ConversationError):
            service._checkpoint_supervisor_profile(self.store)
        (run_root / "run.json").write_text(json.dumps({
            "schema_version": 1, "assignment_id": "run-002", "status": "interrupted"}))
        cursor_path.unlink()
        cursor_path.symlink_to(session / "session.json")
        with self.assertRaises(ConversationError):
            service._checkpoint_supervisor_profile(self.store)

    def test_status_offers_resume_for_verified_released_checkpoint(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import Mock
        channel = ChannelRef("discord", "thread-42")
        self.store.initialize_owner(channel.channel_key)
        service = ConversationService(self.root, self.root / "identities.json",
                                      ConversationConfig("chat", "supervise", "codex"), Mock())
        message = InboundMessage(channel, "status-checkpoint", "alice", "/status",
                                 NOW.isoformat(), language="it")
        with patch.object(service, "_checkpoint_supervisor_profile",
                          return_value="supervised-draft-prs"), patch(
                          "ai_evo_skills.conversation_service._supervisor_status",
                          return_value=("released", "- Supervisor: in pausa.")):
            response = service._handle_authorized(
                self.store, IssueBinding(42, self.root / "issue-42", "discord", "thread-42"),
                message, {"repository": "owner/repo", "assignees": ["alice"]},
                Mock(assignee=Mock(return_value=True)), SimpleNamespace(developer_id="alice"))
        self.assertEqual(["!resume"], [action["command"] for action in response.actions])

    def test_released_recovery_checkpoint_accepts_verified_interrupted_begin_origin(self) -> None:
        issue = self.root / "issue-42"
        runs = issue / "supervisor/runs"
        for name in ("run-015", "run-016", "run-017"):
            (runs / name).mkdir(parents=True)

        def write(path, value):
            path.write_text(json.dumps(value))

        profile = "supervised-draft-prs"
        turns = {name: digit * 32 for name, digit in (("run-015", "a"), ("run-016", "b"), ("run-017", "c"))}
        write(issue / "supervisor/state.json", {
            "schema_version": 1, "issue": 42, "status": "released",
            "current_assignment": "run-017", "profile": profile, "supervisor": "owner-017"})
        for name, status, previous, owner in (
                ("run-015", "released", "run-014", "owner-015"),
                ("run-016", "interrupted", "run-015", "owner-016"),
                ("run-017", "released", "run-016", "owner-017")):
            write(runs / name / "assignment.json", {
                "schema_version": 1, "issue": 42, "assignment_id": name,
                "status": status, "profile": profile, "previous_assignment": previous,
                "supervisor": owner, "turn_id": turns[name],
                "release_reason": "supervisor-runtime-stopped: native output rejected"})
            write(runs / name / "run.json", {
                "schema_version": 1, "assignment_id": name, "status": status, "events": 1})
        write(runs / "run-015/001-event.json", {
            "schema_version": 1, "sequence": 1, "event": {
                "type": "prepared-transition", "decision": {
                    "action": "execute-recipe", "issue": 42, "profile": profile}}})
        write(runs / "run-016/001-event.json", {
            "schema_version": 1, "sequence": 1, "event": {
                "type": "prepared-transition", "decision": {
                    "action": "execute-recipe", "issue": 42, "profile": profile,
                    "workflow_status": "implementation-recovery-required"}}})
        attempt = issue / "attempt-01"
        attempt.mkdir()
        cursor = {
            "schema_version": 1, "kind": "implementation-recovery", "issue": 42,
            "attempt": "attempt-01", "implementation_session": "issue-42/attempt-01/04-implement-attempt-01",
            "profile": profile, "origin_assignment_id": "run-015",
            "previous_assignment_id": "run-017", "previous_turn_id": turns["run-017"],
            "branch": "feature/issue-42", "worktree": str(self.root),
            "base_oid": "a" * 40, "head_oid": "b" * 40, "status_digest": "c" * 64,
            "completed_phase": "consolidation-tests-completed", "remaining_phase": "committed",
            "status": "incomplete", "remote_effects": "none-verified", "updated_at": NOW.isoformat()}
        write(attempt / "04-implementation-recovery.json", cursor)
        begin = {
            "schema_version": 1, "kind": "implementation-recovery-begin", "issue": 42,
            "attempt": "attempt-01", "assignment_id": "run-016", "turn_id": turns["run-016"],
            "profile": profile, "origin_assignment_id": "run-015",
            "previous_assignment_id": "run-015", "branch": cursor["branch"],
            "base_oid": cursor["base_oid"], "head_oid": cursor["head_oid"],
            "status_digest": cursor["status_digest"]}
        begin_path = runs / "run-016/implementation-recovery-begin.json"
        write(begin_path, begin)
        self.assertEqual(profile, ConversationService._checkpoint_supervisor_profile(self.store))
        write(begin_path, {**begin, "head_oid": "d" * 40})
        with self.assertRaises(ConversationError):
            ConversationService._checkpoint_supervisor_profile(self.store)
        write(begin_path, begin)
        origin_path = runs / "run-015/assignment.json"
        origin = json.loads(origin_path.read_text())
        write(origin_path, {**origin, "release_reason": "unverified"})
        with self.assertRaises(ConversationError):
            ConversationService._checkpoint_supervisor_profile(self.store)
        write(origin_path, origin)
        current = runs / "run-018"
        current.mkdir()
        write(issue / "supervisor/state.json", {
            "schema_version": 1, "issue": 42, "status": "released",
            "current_assignment": "run-018", "profile": profile, "supervisor": "owner-018"})
        write(current / "assignment.json", {
            "schema_version": 1, "issue": 42, "assignment_id": "run-018",
            "status": "released", "profile": profile, "previous_assignment": "run-017",
            "supervisor": "owner-018", "turn_id": "d" * 32,
            "release_reason": "supervisor-runtime-stopped: invalid-output"})
        write(current / "run.json", {
            "schema_version": 1, "assignment_id": "run-018", "status": "released", "events": 0})
        write(current / "host-runtime.json", {"runtime_id": "runtime-018"})
        journal = issue / "conversations/artifacts" / ("d" * 32) / "supervisor-runtime"
        journal.mkdir(parents=True)
        runtime = {"schema_version": 1, "runtime_id": "runtime-018", "phase": "done",
                   "index": 0, "context": {"issue": 42, "assignment_id": "run-018",
                                           "turn_id": "d" * 32, "profile": profile},
                   "request": {"issue": "42", "profile": profile,
                               "requested_action": "resume-interrupted-implementation"},
                   "view": {"report": {"status": "implementation-recovery-required"}},
                   "result": {"status": "blocked"}}
        write(journal / "state.json", runtime)
        self.assertEqual(profile, ConversationService._checkpoint_supervisor_profile(self.store))
        write(journal / "state.json", {**runtime, "recipe_inflight": True})
        with self.assertRaises(ConversationError):
            ConversationService._checkpoint_supervisor_profile(self.store)
        write(journal / "state.json", runtime)
        followup = runs / "run-019"
        followup.mkdir()
        write(issue / "supervisor/state.json", {
            "schema_version": 1, "issue": 42, "status": "released",
            "current_assignment": "run-019", "profile": profile, "supervisor": "owner-019"})
        write(followup / "assignment.json", {
            "schema_version": 1, "issue": 42, "assignment_id": "run-019",
            "status": "released", "profile": profile, "previous_assignment": "run-018",
            "supervisor": "owner-019", "turn_id": "e" * 32,
            "release_reason": "supervisor-runtime-stopped: report changed"})
        write(followup / "run.json", {
            "schema_version": 1, "assignment_id": "run-019", "status": "released", "events": 0})
        write(followup / "host-runtime.json", {"runtime_id": "runtime-019"})
        followup_journal = issue / "conversations/artifacts" / ("e" * 32) / "supervisor-runtime"
        followup_journal.mkdir(parents=True)
        followup_runtime = {**runtime, "runtime_id": "runtime-019",
                            "context": {"issue": 42, "assignment_id": "run-019",
                                        "turn_id": "e" * 32, "profile": profile},
                            "view": {"report": {"status": "manual-assessment-required",
                                "reason": "Il checkpoint recovery non coincide con l'ultima assegnazione rilasciata."}}}
        write(followup_journal / "state.json", followup_runtime)
        self.assertEqual(profile, ConversationService._checkpoint_supervisor_profile(self.store))
        write(followup_journal / "state.json", {**followup_runtime,
              "request": {"issue": "42", "requested_action": "unrelated"}})
        with self.assertRaises(ConversationError):
            ConversationService._checkpoint_supervisor_profile(self.store)

    def test_owner_persists_and_transfer_requires_request_and_ten_seconds(self) -> None:
        self.assertEqual("cli", self.store.initialize_owner("cli")["owner_channel"])
        self.assertEqual("cli", IssueConversationStore(self.root, 42).snapshot()["owner_channel"])
        request = self.store.request_take("discord", "alice", now=NOW)
        self.assertEqual("challenge", request["status"])
        self.assertIsNone(self.store.advance(now=NOW + timedelta(seconds=9)))
        transferred = self.store.advance(now=NOW + timedelta(seconds=10))
        self.assertEqual("discord", transferred["owner_channel"])
        with self.assertRaises(ConversationError):
            self.store.start_work("cli", "alice", "old")

    def test_language_is_persistent_and_scoped_to_conversation(self) -> None:
        thread = ChannelRef("discord", "thread-42")
        another_thread = ChannelRef("discord", "thread-99")
        self.assertEqual("en", self.store.language(thread))
        self.store.set_language(thread, "it")
        self.assertEqual("it", IssueConversationStore(self.root, 42).language(thread))
        self.assertEqual("en", self.store.language(another_thread))
        self.assertEqual("en", self.store.language(ChannelRef("cli", "issue-42")))
        with self.assertRaises(ConversationError):
            self.store.set_language(thread, "fr")
        self.assertEqual("it", parse_command("/language it").argument)
        with self.assertRaises(ConversationError):
            parse_command("/language fr")

    def test_opposition_cancels_request_and_next_request_keeps_fifo(self) -> None:
        self.store.initialize_owner("cli")
        first = self.store.request_take("discord", "alice", now=NOW)
        second = self.store.request_take("web", "bob", now=NOW + timedelta(seconds=1))
        self.assertEqual(2, second["position"])
        cancelled = self.store.oppose("cli", now=NOW + timedelta(seconds=5))
        self.assertEqual(first["request_id"], cancelled["request_id"])
        self.assertEqual(second["request_id"], self.store.snapshot()["challenge"]["request_id"])
        self.assertIsNone(self.store.advance(now=NOW + timedelta(seconds=14)))
        self.assertEqual("web", self.store.advance(now=NOW + timedelta(seconds=15))["owner_channel"])

    def test_active_work_delays_challenge_and_blocks_new_work(self) -> None:
        self.store.initialize_owner("cli")
        self.store.start_work("cli", "alice", "turn-1", now=NOW)
        request = self.store.request_take("discord", "bob", now=NOW + timedelta(seconds=1))
        self.assertEqual("queued", request["status"])
        self.assertTrue(request["active_work"])
        self.assertIsNone(self.store.advance(now=NOW + timedelta(seconds=30)))
        finished = self.store.finish_work("turn-1", now=NOW + timedelta(seconds=30))
        self.assertTrue(finished["challenge_started"])
        with self.assertRaises(ConversationError):
            self.store.start_work("cli", "alice", "turn-2")
        self.assertIsNone(self.store.advance(now=NOW + timedelta(seconds=39)))
        self.assertEqual("discord", self.store.advance(now=NOW + timedelta(seconds=40))["owner_channel"])

    def test_handoff_rechecks_authorization_after_wait(self) -> None:
        self.store.initialize_owner("cli")
        self.store.request_take("discord", "alice", now=NOW)
        result = self.store.advance(now=NOW + timedelta(seconds=10),
                                    authorize=lambda channel, actor: False)
        self.assertEqual("denied", result["status"])
        self.assertEqual("cli", self.store.snapshot()["owner_channel"])
        self.assertEqual("denied", self.store.snapshot()["handoff_events"][-1]["status"])

    def test_transcript_deduplicates_and_does_not_use_untrusted_id_as_path(self) -> None:
        message = InboundMessage(ChannelRef("discord", "../other"), "message-1", "user-1", "status?",
                                 "2026-11-30T12:00:00Z")
        self.assertTrue(self.store.append_inbound(message, "alice"))
        self.assertFalse(self.store.append_inbound(message, "alice"))
        paths = list((self.root / "issue-42/conversations/transcripts").glob("*/events.jsonl"))
        self.assertEqual(1, len(paths))
        self.assertEqual(1, len(paths[0].read_text().splitlines()))
        self.assertFalse((self.root / "issue-42/other").exists())
        self.assertNotIn("ghp_" + "a" * 25, redact_text("token ghp_" + "a" * 25))

    def test_identity_uses_local_assignees_and_denies_legacy_field(self) -> None:
        directory = self.root / "conversations"
        directory.mkdir(mode=0o700)
        path = directory / "identities.json"
        path.write_text(json.dumps({"schema_version": 1, "identities": [{
            "developer_id": "alice", "display_name": "Alice", "github_login": "alice-gh",
            "git_emails": ["alice@example.test"], "git_names": ["Alice"],
            "external_accounts": [{"adapter": "discord", "external_user_id": "user-1"}],
            "role": "developer", "enabled": True, "can_create_issue": True,
            "repository_allowlist": ["owner/repo"],
        }]}))
        path.chmod(0o600)
        identities = IdentityDirectory.load(path)
        developer = identities.resolve("discord", "user-1", "owner/repo")
        self.assertTrue(identities.assignee(developer, {"assignees": ["Alice-GH"]}))
        self.assertFalse(identities.assignee(developer, {"assignees": []}))
        self.assertFalse(identities.assignee(developer, {}))
        with self.assertRaisesRegex(ConversationError, "unknown account"):
            identities.resolve("discord", "other", "owner/repo")

    def test_conversation_environment_removes_only_transient_codex_state(self) -> None:
        source = {"CODEX_SESSION_ID": "old", "CODEX_THREAD_ID": "old", "CODEX_CI": "1",
                  "GH_TOKEN": "retained", "PATH": "/bin"}
        self.assertEqual({"GH_TOKEN": "retained", "PATH": "/bin"},
                         agent_subprocess_environment("codex", source))
        self.assertEqual(source, agent_subprocess_environment("claude", source))
        scoped = {**source, "AI_EVO_EXECUTION_SCOPE": "recipe-coordinator"}
        self.assertNotIn("AI_EVO_EXECUTION_SCOPE", agent_subprocess_environment("codex", scoped))
        self.assertNotIn("AI_EVO_EXECUTION_SCOPE", agent_subprocess_environment("claude", scoped))

    def test_direct_command_delegates_only_for_conversation_origin(self) -> None:
        case = fixtures.CliIntegrationTest()
        temporary, root = case.repository()
        with temporary:
            case.initialize(root, "codex")
            case.add_command(root)
            args = ("runtime", "command", "plan", "abc-inspect", "--adapter", "codex")
            ordinary = case.run_cli(root, *args)
            conversation = case.run_cli(root, *args, "--conversation-origin")
            self.assertEqual(0, ordinary.returncode, ordinary.stderr)
            self.assertEqual(0, conversation.returncode, conversation.stderr)
            self.assertEqual("current", json.loads(ordinary.stdout)["application"]["mode"])
            self.assertEqual("delegated", json.loads(conversation.stdout)["application"]["mode"])
            stdin_plan = subprocess.run(
                fixtures.COMMAND + [*args, "--conversation-origin", "--inputs-json-stdin"],
                cwd=root, env=fixtures.CLI_ENV, input="{}", text=True, capture_output=True)
            self.assertEqual(0, stdin_plan.returncode, stdin_plan.stderr)
            self.assertEqual({}, json.loads(stdin_plan.stdout)["with"])
        temporary, root = case.repository()
        with temporary:
            case.initialize(root, "claude")
            case.add_command(root)
            claude = case.run_cli(root, "runtime", "command", "plan", "abc-inspect",
                                  "--adapter", "claude", "--conversation-origin")
            self.assertEqual(0, claude.returncode, claude.stderr)
            self.assertEqual("delegated", json.loads(claude.stdout)["application"]["mode"])

    def test_discord_commands_and_help_share_the_registered_names(self):
        from ai_evo_skills.conversation_help import COMMAND_HELP
        for name in COMMAND_HELP:
            with self.subTest(name=name):
                normalized = discord_command_text(f"!{name} --help")
                self.assertEqual(f"/{name} --help", normalized)
                self.assertEqual("command-help", parse_command(normalized).name)
        for action in ("enable", "disable", "status"):
            normalized = discord_command_text(f"!autopilot {action}")
            self.assertEqual(action, parse_command(normalized).argument)
        self.assertEqual("/example-recipe --help", discord_command_text("!example-recipe --help"))
        self.assertEqual("command-help", parse_command(discord_command_text("!example-recipe --help")).name)
        self.assertEqual("Please use !autopilot enable", discord_command_text("Please use !autopilot enable"))
        self.assertEqual("!example-recipe unexpected", discord_command_text("!example-recipe unexpected"))
        rendered = render_parts(OutboundMessage(ChannelRef("discord", "thread"), "command_result",
                                               "Use /autopilot enable", "turn", "help"))
        self.assertIn("!autopilot enable", rendered[0][0])

    def test_workspace_choice_hint_and_both_reply_forms(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        service = ConversationService(self.root, self.root / "identities.json",
                                      ConversationConfig("chat", "supervise", "codex"), Mock())
        binding = IssueBinding(42, self.root / "issue-42", "discord", "thread")
        channel = ChannelRef("discord", "thread")
        identities = Mock()
        identities.assignee.return_value = True
        developer = SimpleNamespace(developer_id="alice")
        metadata = {"repository": "owner/repo", "assignees": ["alice"]}
        for language in ("it", "en"):
            request = InboundMessage(channel, "request", "alice", "/run", NOW.isoformat(), language=language)
            with patch.object(service, "_run", return_value={
                    "issue": 42, "profile": "supervised-local", "status": "input-required",
                    "reason": "Choose workspace", "missing_inputs": ["workspace_mode"]}):
                reply = service._supervise(self.store, binding, request, "alice", "supervised-local")
            self.assertIn("`isolated`", reply.text)
            self.assertIn("`current`", reply.text)
            self.assertIn("`workspace_mode=isolated`", reply.text)
            self.assertTrue(reply.text.startswith("**"))
            self.assertIn("\n\n- `isolated`:", reply.text)
            self.assertIn("\n- `current`:", reply.text)
            self.assertEqual(3, len(reply.actions))
            self.assertEqual("Discutiamone" if language == "it" else "Discuss",
                             reply.actions[-1]["label"])
            choice = InboundMessage(channel, "button-choice", "alice",
                                    discord_command_text(reply.actions[0]["command"]),
                                    (datetime.now(timezone.utc) + timedelta(seconds=1)).isoformat(),
                                    language=language)
            with patch.object(service, "_supervise", return_value="resumed") as resume:
                self.assertEqual("resumed", service._handle_authorized(
                    self.store, binding, choice, metadata, identities, developer))
            self.assertEqual({"workspace_mode": "isolated"}, resume.call_args.args[-1])
            discuss = InboundMessage(channel, "button-discuss", "alice",
                                     discord_command_text(reply.actions[-1]["command"]),
                                     choice.received_at, language=language)
            with patch.object(service, "_discuss", return_value="explained") as explanation:
                self.assertEqual("explained", service._handle_authorized(
                    self.store, binding, discuss, metadata, identities, developer))
            self.assertTrue(explanation.call_args.kwargs["inquiry_only"])
            for answer in ("isolated", "workspace_mode=isolated"):
                message = InboundMessage(channel, answer, "alice", answer,
                    (datetime.now(timezone.utc) + timedelta(seconds=1)).isoformat(), language=language)
                with patch.object(service, "_supervise", return_value="resumed") as resume:
                    result = service._handle_authorized(self.store, binding, message, metadata, identities, developer)
                self.assertEqual("resumed", result)
                self.assertEqual({"workspace_mode": "isolated"}, resume.call_args.args[-1])
            status_message = InboundMessage(channel, "status", "alice", "/status", NOW.isoformat(), language=language)
            reply = service._handle_authorized(self.store, binding, status_message, metadata, identities, developer)
            self.assertIn("`workspace_mode=isolated`", reply.text)
            self.assertEqual(3, len(reply.actions))
            self.store.set_pending(None)
            stale = service._handle_authorized(self.store, binding, choice, metadata, identities, developer)
            self.assertEqual("error", stale.kind)
            self.assertIn("non è più attiva", stale.text)

    def test_submit_pause_offers_scoped_discord_choice(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        service = ConversationService(self.root, self.root / "identities.json",
                                      ConversationConfig("chat", "supervise", "codex"), Mock())
        binding = IssueBinding(42, self.root / "issue-42", "discord", "thread")
        channel = ChannelRef("discord", "thread")
        request = InboundMessage(channel, "request", "alice", "!run supervised-draft-prs",
                                 NOW.isoformat(), language="it")
        with patch.object(service, "_run", return_value={
                "issue": 42, "profile": "supervised-draft-prs", "status": "input-required",
                "reason": "Serve autorizzazione per la recipe 08.",
                "missing_inputs": ["submit_authorized"]}):
            reply = service._supervise(self.store, binding, request, "alice", "supervised-draft-prs")
        self.assertEqual("input_request", reply.kind)
        self.assertEqual(2, len(reply.actions))
        self.assertIn("Issue #42, attempt-01", reply.text)
        self.assertIn("Riferimento:", reply.text)
        pending = self.store.get_pending()
        self.assertEqual("attempt-01", pending["attempt"])
        metadata = {"repository": "owner/repo", "assignees": ["alice"]}
        identities = Mock()
        identities.assignee.return_value = True
        developer = SimpleNamespace(developer_id="alice")
        status = service._handle_authorized(
            self.store, binding,
            InboundMessage(channel, "status", "alice", "/status", NOW.isoformat(), language="it"),
            metadata, identities, developer)
        self.assertIn(f"!choose {pending['decision_id']} authorize", status.text)
        self.assertEqual(2, len(status.actions))
        choice = InboundMessage(channel, "choice", "alice", discord_command_text(reply.actions[0]["command"]),
                                (datetime.now(timezone.utc) + timedelta(seconds=1)).isoformat(), language="it")
        with patch.object(service, "_supervise", return_value="resumed") as resume:
            result = service._handle_authorized(self.store, binding, choice, metadata, identities, developer)
            self.assertEqual("resumed", result, getattr(result, "text", ""))
        self.assertEqual({"submit_authorized": "true"}, resume.call_args.args[-1])
        self.assertEqual("authorize-submit", resume.call_args.kwargs["requested_action"])
        (self.root / "issue-42" / "attempt-02").mkdir()
        stale = service._handle_authorized(self.store, binding, choice, metadata, identities, developer)
        self.assertEqual("error", stale.kind)
        self.assertIn("attempt", stale.text)

    def test_publication_pause_offers_scoped_discord_choice_and_upgrades_existing_pending(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        service = ConversationService(self.root, self.root / "identities.json",
                                      ConversationConfig("chat", "supervise", "codex"), Mock())
        binding = IssueBinding(42, self.root / "issue-42", "discord", "thread")
        channel = ChannelRef("discord", "thread")
        request = InboundMessage(channel, "request", "alice", "!run supervised-draft-prs",
                                 NOW.isoformat(), language="it")
        with patch.object(service, "_run", return_value={
                "issue": 42, "profile": "supervised-draft-prs", "status": "input-required",
                "reason": "Lo stack è verificato.", "missing_inputs": ["publication_authorized"]}):
            reply = service._supervise(self.store, binding, request, "alice", "supervised-draft-prs")
        self.assertEqual("input_request", reply.kind)
        self.assertEqual(3, len(reply.actions))
        self.assertEqual(["Autorizza pubblicazione", "Non autorizzare", "Discutiamone"],
                         [action["label"] for action in reply.actions])
        self.assertIn("Ogni push remoto richiederà ancora", reply.text)
        metadata = {"repository": "owner/repo", "assignees": ["alice"]}
        identities = Mock()
        identities.assignee.return_value = True
        developer = SimpleNamespace(developer_id="alice")
        pending = self.store.get_pending()
        self.store.set_pending({key: value for key, value in pending.items()
                                if key not in {"decision_id", "attempt"}})
        status = service._handle_authorized(
            self.store, binding, InboundMessage(channel, "status", "alice", "/status",
                                                NOW.isoformat(), language="it"),
            metadata, identities, developer)
        self.assertEqual(3, len(status.actions))
        pending = self.store.get_pending()
        self.assertEqual("attempt-01", pending["attempt"])
        self.assertIn(pending["decision_id"], status.actions[0]["command"])
        discuss = InboundMessage(channel, "discuss", "alice", discord_command_text(status.actions[2]["command"]),
                                 NOW.isoformat(), language="it")
        with patch.object(service, "_discuss", return_value="explained") as explanation:
            self.assertEqual("explained", service._handle_authorized(
                self.store, binding, discuss, metadata, identities, developer))
        self.assertTrue(explanation.call_args.kwargs["inquiry_only"])
        self.assertEqual(pending, self.store.get_pending())
        choice = InboundMessage(channel, "choice", "alice", discord_command_text(status.actions[0]["command"]),
                                NOW.isoformat(), language="it")
        with patch.object(service, "_supervise", return_value="resumed") as resume:
            self.assertEqual("resumed", service._handle_authorized(
                self.store, binding, choice, metadata, identities, developer))
        self.assertEqual({"publication_authorized": "true"}, resume.call_args.args[-1])
        self.assertEqual("authorize-publication", resume.call_args.kwargs["requested_action"])
        decline = InboundMessage(channel, "decline", "alice", discord_command_text(status.actions[1]["command"]),
                                 NOW.isoformat(), language="it")
        denied = service._handle_authorized(self.store, binding, decline, metadata, identities, developer)
        self.assertIn("non autorizzata", denied.text)
        self.assertIsNone(self.store.get_pending())
        self.store.set_pending(pending)
        (self.root / "issue-42" / "attempt-02").mkdir()
        stale = service._handle_authorized(self.store, binding, choice, metadata, identities, developer)
        self.assertEqual("error", stale.kind)
        self.assertIn("attempt", stale.text)

    def test_questions_are_purple_without_turning_handoffs_into_pending_inputs(self):
        from unittest.mock import Mock
        service = ConversationService(self.root, self.root / "identities.json",
                                      ConversationConfig("chat", "supervise", "codex"), Mock())
        binding = IssueBinding(42, self.root / "issue-42", "discord", "thread")
        message = InboundMessage(ChannelRef("discord", "thread"), "1", "alice", "Question", NOW.isoformat())
        for status, missing, symbol in (("handoff-required", [], "🟣"),
                                        ("blocked", ["workspace_choice"], "🟣"),
                                        ("blocked", [], "🟦"),
                                        ("completed-local", [], "🟦"),
                                        ("input-required", ["workspace_mode"], "🟣")):
            with self.subTest(status=status, missing=missing), patch.object(service, "_run", return_value={
                    "issue": 42, "profile": "supervised-local", "status": status,
                    "reason": "Choose how to handle existing files", "missing_inputs": missing}):
                reply = service._supervise(self.store, binding, message, "alice", "supervised-local")
                self.assertTrue(render_parts(reply)[0][0].startswith(symbol))
                if status != "input-required":
                    self.assertIsNone(self.store.get_pending())
                identities = Mock()
                identities.assignee.return_value = True
                from types import SimpleNamespace
                status_message = InboundMessage(message.channel, "status", "alice", "/status", NOW.isoformat())
                # Reopen the store to check that the wait survives a bridge restart.
                reopened = IssueConversationStore(self.root, 42)
                report = service._handle_authorized(reopened, binding, status_message,
                    {"repository": "owner/repo", "assignees": ["alice"]}, identities,
                    SimpleNamespace(developer_id="alice"))
                self.assertEqual(symbol == "🟣", report.kind == "input_request")
                if symbol == "🟣":
                    self.assertIn("**Waiting for your", report.text)
                    if status == "handoff-required":
                        self.assertIn("Choose how to handle existing files", report.text)
                else:
                    self.assertNotIn("**Waiting for your", report.text)
        with patch.object(service, "_run", return_value={"status": "clarification-required",
                "response": "Which files should be adopted?", "proposed_action": None}):
            reply = service._discuss(self.store, binding, message, "alice", "owner/repo", may_operate=False)
        self.assertTrue(render_parts(reply)[0][0].startswith("🟣"))

    def test_guided_handoff_accepts_one_scoped_choice_and_rejects_stale_click(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        service = ConversationService(self.root, self.root / "identities.json",
                                      ConversationConfig("chat", "supervise", "codex"), Mock())
        binding = IssueBinding(42, self.root / "issue-42", "discord", "thread")
        channel = ChannelRef("discord", "thread")
        self.store.initialize_owner("discord")
        request = InboundMessage(channel, "guided", "alice", "/run", NOW.isoformat(), language="it")
        with patch.object(service, "_run", return_value={
                "issue": 42, "profile": "supervised-local", "status": "handoff-required",
                "reason": "Detailed evidence remains in the worklog", "missing_inputs": [],
                "decision_request": {"question": "Come procediamo con il piano?", "options": [
                    {"id": "review", "label": "Leggere il piano", "description": "Mostra il piano prima di decidere."},
                    {"id": "wait", "label": "Attendere", "description": "Rimanda la decisione."}]}}):
            reply = service._supervise(self.store, binding, request, "alice", "supervised-local")
        self.assertIn("Come procediamo", reply.text)
        self.assertNotIn("Detailed evidence", reply.text)
        self.assertEqual(3, len(reply.actions))
        self.assertEqual("Discutiamone", reply.actions[-1]["label"])
        self.assertIsNone(self.store.get_pending())
        identities = Mock()
        identities.assignee.return_value = True
        developer = SimpleNamespace(developer_id="alice")
        status_message = InboundMessage(channel, "guided-status", "alice", "/status",
                                        NOW.isoformat(), language="it")
        status_reply = service._handle_authorized(
            self.store, binding, status_message, {"repository": "owner/repo", "assignees": ["alice"]},
            identities, developer)
        self.assertEqual(reply.actions, status_reply.actions)
        choice = reply.actions[0]["command"]
        message = InboundMessage(channel, "choice", "alice", discord_command_text(choice),
                                 (datetime.now(timezone.utc) + timedelta(seconds=1)).isoformat(), language="it")
        with patch.object(service, "_supervise", return_value="continued") as resume:
            self.assertEqual("continued", service._handle_authorized(
                self.store, binding, message, {"repository": "owner/repo", "assignees": ["alice"]},
                identities, developer))
        instructions = json.loads(resume.call_args.kwargs["developer_instructions"])
        self.assertEqual("review", instructions["selected_option"]["id"])
        self.assertEqual("alice", instructions["authenticated_developer_id"])
        self.assertIn("only this selected option", instructions["scope"])
        discuss = InboundMessage(channel, "discuss", "alice",
                                 discord_command_text(reply.actions[-1]["command"]),
                                 message.received_at, language="it")
        with patch.object(service, "_discuss", return_value="explained") as explanation:
            self.assertEqual("explained", service._handle_authorized(
                self.store, binding, discuss, {"repository": "owner/repo", "assignees": ["alice"]},
                identities, developer))
        self.assertFalse(explanation.call_args.kwargs["may_operate"])
        self.assertTrue(explanation.call_args.kwargs["inquiry_only"])
        self.store.set_supervisor_notice("new question", waiting=True, profile="supervised-local")
        stale = service._handle_authorized(self.store, binding, message,
                                           {"repository": "owner/repo", "assignees": ["alice"]},
                                           identities, developer)
        self.assertEqual("error", stale.kind)
        self.assertIn("non è più attiva", stale.text)

    def test_supervisor_next_actions_render_and_survive_status(self):
        from types import SimpleNamespace
        from unittest.mock import Mock

        service = ConversationService(self.root, self.root / "identities.json",
                                      ConversationConfig("chat", "supervise", "codex"), Mock())
        binding = IssueBinding(42, self.root / "issue-42", "discord", "thread")
        channel = ChannelRef("discord", "thread")
        self.store.initialize_owner("discord")
        request = InboundMessage(channel, "next-actions", "alice", "/run", NOW.isoformat(), language="it")
        output = {"issue": 42, "profile": "supervised-local", "status": "handoff-required",
                  "reason": "Completa le impostazioni del piano.", "missing_inputs": [],
                  "next_actions": ["plan_info", "revise_plan"]}
        with patch.object(service, "_run", return_value=output):
            reply = service._supervise(self.store, binding, request, "alice", "supervised-local")
        self.assertEqual(("!plan-info", "!revise-plan"),
                         tuple(action["command"] for action in reply.actions))
        identities = Mock()
        identities.assignee.return_value = True
        status = service._handle_authorized(
            IssueConversationStore(self.root, 42), binding,
            InboundMessage(channel, "next-actions-status", "alice", "/status",
                           NOW.isoformat(), language="it"),
            {"repository": "owner/repo", "assignees": ["alice"]},
            identities, SimpleNamespace(developer_id="alice"))
        self.assertEqual(reply.actions, status.actions)
        self.assertIn("Passo disponibile", status.text)
        with patch.object(service, "_run", return_value={**output, "next_actions": ["sync_base"]}):
            sync = service._supervise(self.store, binding, request, "alice", "supervised-local")
        self.assertEqual(({"label": "Aggiorna base", "command": "!sync-base"},), sync.actions)
        with patch.object(service, "_run", return_value={**{key: item for key, item in output.items() if key != "next_actions"},
                                                   "status": "input-required", "missing_inputs": []}):
            paused = service._supervise(self.store, binding, request, "alice", "supervised-local")
        self.assertIn("Completa le impostazioni", paused.text)
        self.assertEqual("input_request", paused.kind)
        for stopped_status in ("incomplete", "blocked", "policy-violation"):
            with self.subTest(status=stopped_status), patch.object(service, "_run", return_value={
                    **output, "status": stopped_status, "reason": "Verified stop", "next_actions": ["resume"]}):
                stopped = service._supervise(self.store, binding, request, "alice", "supervised-local")
                self.assertEqual("input_request", stopped.kind)
                self.assertEqual(("!resume",), tuple(action["command"] for action in stopped.actions))
                self.assertIn("Prossimo passo: !resume", stopped.text)
        with patch.object(service, "_run", return_value={
                **output, "status": "incomplete", "reason": "Unknown blocker", "next_actions": None}):
            unknown = service._supervise(self.store, binding, request, "alice", "supervised-local")
        self.assertEqual("!investigate-error", unknown.actions[0]["command"])
        self.assertIn("Prossimo passo: !investigate-error", unknown.text)
        cli_request = InboundMessage(ChannelRef("cli", "issue-42"), "cli-stop", "alice", "/resume",
                                     NOW.isoformat(), language="en")
        with patch.object(service, "_run", return_value={
                **output, "status": "incomplete", "next_actions": ["resume"]}):
            cli_stop = service._supervise(self.store, binding, cli_request, "alice", "supervised-local")
        self.assertEqual((), cli_stop.actions)
        self.assertIn("Next step: /resume", cli_stop.text)
        unsupported = {**output}
        unsupported.pop("next_actions")
        unsupported["decision_request"] = {"question": "Quale base?", "options": [
            {"id": "reconcile_remote", "label": "Riconcilia", "description": "Verifica i ref"},
            {"id": "accept_local_head", "label": "Usa HEAD", "description": "Procedi"}]}
        with patch.object(service, "_run", return_value=unsupported):
            with self.assertRaisesRegex(ConversationError, "unsupported supervisor decision option"):
                service._supervise(self.store, binding, request, "alice", "supervised-local")
        for invalid in (["revise_plan", "revise_plan"], ["approve_plan"],
                        ["plan_info", {"command": "!run"}]):
            with self.subTest(invalid=invalid), patch.object(service, "_run", return_value={
                    **output, "next_actions": invalid}):
                with self.assertRaisesRegex(ConversationError, "invalid supervisor next actions"):
                    service._supervise(self.store, binding, request, "alice", "supervised-local")

    def test_supervisor_uses_project_oracle_fact_without_catalog_name(self):
        from unittest.mock import Mock
        config = self.root / ".ai-evo-prj/skills/config"
        config.mkdir(parents=True)
        (config / "conversations.yaml").write_text(
            "schema_version: 1\nhandoffs:\n"
            "  next_step_oracle: {kind: json-policy, path: skills/config/steps.json, protocol: 1}\n")
        (config / "steps.json").write_text(json.dumps({
            "schema_version": 1, "allowed_declared_actions": [],
            "rules": [{"status": "incomplete", "when": {"phase": "ready"},
                       "reason_code": "ready_to_resume", "next_actions": ["resume"]},
                      {"status": "incomplete", "reason_code": "needs_diagnosis",
                       "next_actions": ["investigate_error"]}]}))
        service = ConversationService(self.root / "work", self.root / "identities.json",
                                      ConversationConfig("chat", "supervise", "codex"), Mock())
        binding = IssueBinding(42, self.root / "issue-42", "discord", "thread")
        message = InboundMessage(ChannelRef("discord", "thread"), "oracle", "alice", "/run",
                                 NOW.isoformat(), language="it")
        output = {"issue": 42, "profile": "supervised-local", "status": "incomplete",
                  "reason": "Checkpoint registrato.", "missing_inputs": [],
                  "oracle_facts": {"phase": "ready"}}
        with patch.object(service, "_run", return_value=output):
            reply = service._supervise(self.store, binding, message, "alice", "supervised-local")
        self.assertEqual(["!resume"], [action["command"] for action in reply.actions])
        self.assertIn("Prossimo passo: !resume", reply.text)
        saved = IssueConversationStore(self.root, 42).supervisor_notice()
        self.assertEqual(["resume"], saved["next_actions"])
        self.assertEqual("ready_to_resume", saved["oracle_resolution"]["reason_code"])
        from types import SimpleNamespace
        (self.root / "work/issue-42").mkdir(parents=True)
        identities = Mock()
        identities.assignee.return_value = True
        status = service._handle_authorized(
            IssueConversationStore(self.root, 42), binding,
            InboundMessage(message.channel, "oracle-status", "alice", "/status",
                           NOW.isoformat(), language="it"),
            {"repository": "owner/repo", "assignees": ["alice"]},
            identities, SimpleNamespace(developer_id="alice"))
        self.assertIn("!resume", [action["command"] for action in status.actions])
        with patch.object(service, "_run", return_value={**output, "oracle_facts": {}}):
            fallback = service._supervise(self.store, binding, message, "alice", "supervised-local")
        self.assertEqual(["!investigate-error"], [action["command"] for action in fallback.actions])

    def test_old_local_head_choice_cannot_start_supervisor_without_validated_command(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        service = ConversationService(self.root, self.root / "identities.json",
                                      ConversationConfig("chat", "supervise", "codex"), Mock())
        self.store.initialize_owner("discord")
        self.store.set_supervisor_notice("Quale base?", waiting=True, profile="supervised-local",
                                         decision_request={"id": "673a57c8d6ff4299", "question": "Quale base?",
                                           "options": [{"id": "accept_local_head", "label": "Usa HEAD", "description": "Continua"}]})
        message = InboundMessage(ChannelRef("discord", "thread"), "old-choice", "alice",
                                 discord_command_text("!choose 673a57c8d6ff4299 accept_local_head"),
                                 NOW.isoformat(), language="it")
        identities = Mock(); identities.assignee.return_value = True
        with patch.object(service, "_supervise") as resume:
            reply = service._handle_authorized(self.store, IssueBinding(42, self.root / "issue-42", "discord", "thread"),
                                               message, {"repository": "owner/repo", "assignees": ["alice"]},
                                               identities, SimpleNamespace(developer_id="alice"))
        resume.assert_not_called()
        self.assertEqual("error", reply.kind)
        self.assertFalse(reply.actions)
        self.assertIn("!run", reply.text)

    def test_sync_base_is_scoped_to_owner_and_draft_without_ai_or_plan_approval(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from ai_evo_skills.discord_channel import discord_command_text
        self.assertEqual('sync-base',parse_command(discord_command_text('!sync-base')).name)
        with self.assertRaises(ConversationError): parse_command('/sync-base main')
        digest='a'*64
        for adapter in ('discord','cli','codex','claude'):
            with self.subTest(adapter=adapter):
                channel=ChannelRef(adapter,'terminal')
                # Separate fixture state for each adapter.
                work=self.root/adapter;work.mkdir();(work/'issue-42').mkdir()
                store=IssueConversationStore(work,42);store.initialize_owner(channel.channel_key)
                store.select_plan_revision_value(digest,'base_branch','main')
                service=ConversationService(work,work/'identities.json',ConversationConfig('chat','supervise','codex'),Mock())
                service.contexts=Mock(project=self.root)
                service.contexts.bound_issue.return_value={'coordinator_root':str(self.root),'context_id':'php83'}
                binding=IssueBinding(42,work/'issue-42',adapter,'terminal')
                identities=Mock();identities.assignee.return_value=True
                message=InboundMessage(channel,'sync','alice','/sync-base',NOW.isoformat(),language='it')
                report={'markdown_sha256':digest,'attempt':1,'plan':{'base_branch':'da definire'}}
                result={'issue':42,'attempt':1,'base_branch':'main','status':'updated',
                        'previous_oid':'b'*40,'current_oid':'c'*40,'reason':'','response':'Select the base again'}
                def send():
                    return service._handle_authorized(store,binding,message,{'repository':'owner/repo','assignees':['alice']},
                        identities,SimpleNamespace(developer_id='alice'))
                with patch('ai_evo_skills.conversation_service.report_plan',return_value=report), \
                     patch('ai_evo_skills.conversation_plan_validation.sync_plan_base',return_value=result) as sync:
                    response=send()
                    self.assertIn('updated',response.text)
                    self.assertEqual({'issue':42,'attempt':1,'expected_sha256':digest,'base_branch':'main'},sync.call_args.args[2])
                    self.assertEqual({'base_branch':'main'},store.plan_revision_draft(digest))
                    self.assertFalse(any('confirm' in a['command'] for a in response.actions))
                    if adapter=='discord': self.assertEqual('!revise-plan choices base_branch 1',response.actions[0]['command'])
                    original_draft = store.plan_revision_draft
                    def changed_draft(value):
                        before = original_draft(value)
                        store.select_plan_revision_value(value,'base_branch','another-base')
                        return before
                    with patch.object(store,'plan_revision_draft',side_effect=changed_draft):
                        with self.assertRaisesRegex(ConversationError,'selection changed'):send()
                    self.assertEqual(1,sync.call_count)
                    store.select_plan_revision_value(digest,'base_branch','main')
                    identities.assignee.return_value=False
                    self.assertEqual('error',send().kind);self.assertEqual(1,sync.call_count)
                    identities.assignee.return_value=True
                    store.start_work(channel.channel_key,'alice','busy')
                    with self.assertRaises(ConversationError):send()
                    self.assertEqual(1,sync.call_count);store.finish_work('busy')
                    with store.locked():
                        state=store._read_control();state['owner_channel']='other';store._save(state)
                    self.assertEqual('error',send().kind)
                    self.assertEqual(1,sync.call_count)
                service.agent.run.assert_not_called()

    def test_plan_revision_prepares_base_before_offering_one_confirmation(self):
        from types import SimpleNamespace
        from unittest.mock import Mock

        service = ConversationService(self.root, self.root / "identities.json",
                                      ConversationConfig("chat", "supervise", "codex"), Mock())
        service.contexts = Mock(project=self.root)
        service.contexts.bound_issue.return_value = {
            "coordinator_root": str(self.root), "context_id": "php83"}
        self.store.initialize_owner("discord")
        channel = ChannelRef("discord", "thread")
        binding = IssueBinding(42, self.root / "issue-42", "discord", "thread")
        identities = Mock()
        identities.assignee.return_value = True
        developer = SimpleNamespace(developer_id="alice")
        digest = "a" * 64
        branch = "dependency/#41"
        choices = {"context": ["php83"], "execution_mode": ["stacked"],
                   "workspace_mode": ["current", "isolated"], "base_branch": [branch]}
        report = {"markdown_sha256": digest, "mode": "stacked", "plan": {
            "context": "php83", "execution_mode": "stacked", "workspace_mode": "da definire",
            "base_branch": "da definire"}}

        def send(command: str, event: str) -> OutboundMessage:
            return service._handle_authorized(
                self.store, binding, InboundMessage(channel, event, "alice", command,
                                                    NOW.isoformat(), language="it"),
                {"repository": "owner/repo", "assignees": ["alice"]}, identities, developer)

        def mapped(_project, role):
            return (("cmd", "project-base") if role == "issue_base_record" else
                    ("recipe", "project-revision"))

        with patch("ai_evo_skills.conversation_service.report_plan", return_value=report) as plan_report, \
             patch("ai_evo_skills.conversation_service.revision_choices", return_value=choices), \
             patch("ai_evo_skills.conversation_service.project_handoff_skill", side_effect=mapped), \
             patch("ai_evo_skills.conversation_service.prepare_plan_revision_base",
                   return_value={"issue": 42, "status": "ready", "base_branch": branch,
                                 "base_oid": "b" * 40}) as prepare, \
             patch("ai_evo_skills.conversation_service.preflight_plan_revision",
                   return_value={"issue": 42, "status": "ready"}), \
             patch("ai_evo_skills.conversation_service.apply_plan_revision", return_value=None), \
             patch.object(service, "_invoke_project_skill", return_value=service._reply(
                 InboundMessage(channel, "revision-result", "alice", "/revise-plan confirm",
                                NOW.isoformat(), language="it"), "workflow_result", "Piano aggiornato.")) as revise:
            workspace_pick = (f"/revise-plan pick {digest[:16]} workspace_mode 2 "
                              f"{hashlib.sha256(b'isolated').hexdigest()[:12]}")
            first = send(workspace_pick, "workspace-pick")
            self.assertFalse(any(action["command"] == "!revise-plan confirm"
                                 for action in first.actions))
            prepare.assert_not_called()
            branch_pick = (f"/revise-plan pick {digest[:16]} base_branch 1 "
                           f"{hashlib.sha256(branch.encode()).hexdigest()[:12]}")
            second = send(branch_pick, "branch-pick")
            prepare.assert_called_once_with(self.root, self.root, 42, digest, branch)
            self.assertIn("base_oid: " + "b" * 40, second.text)
            self.assertIn("!revise-plan confirm", [action["command"] for action in second.actions])
            confirmed = send("/revise-plan confirm", "confirm-once")
            self.assertEqual("workflow_result", confirmed.kind)
            self.assertEqual(1, revise.call_count)
            self.assertEqual({}, self.store.plan_revision_draft(digest))
            plan_report.return_value = {**report, "markdown_sha256": "c" * 64,
                                        "plan": {**report["plan"], "workspace_mode": "isolated",
                                                 "base_branch": branch}}
            repeated = send("/revise-plan confirm", "confirm-again")
            self.assertEqual("command_result", repeated.kind)
            self.assertIn("!plan-info", repeated.text)
            self.assertEqual(1, revise.call_count)
            plan_report.return_value = report
            prepare.return_value = {"issue": 42, "status": "clarification-required",
                                    "reason": "base-not-published",
                                    "response": "Il branch base non è pubblicato."}
            send(workspace_pick, "workspace-retry")
            blocked = send(branch_pick, "branch-unpublished")
            self.assertEqual("input_request", blocked.kind)
            self.assertIn("!sync-base", [action["command"] for action in blocked.actions])
            self.assertIn("Motivo: base-not-published", blocked.text)
            self.assertIn("Il branch base non è pubblicato.", blocked.text)
            self.assertIn("il piano non è stato modificato", blocked.text)
            self.assertIn("!revise-plan choices base_branch 1", [action["command"] for action in blocked.actions])
            self.assertEqual(branch, self.store.plan_revision_draft(digest)["base_branch"])
            retry = send("/revise-plan confirm", "confirm-blocked")
            self.assertIn("Motivo: base-not-published", retry.text)
            self.assertNotIn("!revise-plan confirm", [action["command"] for action in retry.actions])
            prepare.return_value = {"issue":42,"status":"ready","base_branch":branch,"base_oid":"d"*40}
            recovered = send(branch_pick, "branch-corrected")
            self.assertIn("base_oid: " + "d"*40, recovered.text)
            self.assertIn("!revise-plan confirm", [action["command"] for action in recovered.actions])
            self.assertNotIn("!revise-plan confirm", [action["command"] for action in blocked.actions])
            self.assertEqual(1, revise.call_count)

    def test_plan_revision_reports_updated_plan_after_invalid_agent_output(self):
        from types import SimpleNamespace
        from unittest.mock import Mock

        service = ConversationService(self.root, self.root / "identities.json",
                                      ConversationConfig("chat", "supervise", "codex"), Mock())
        service.contexts = Mock(project=self.root)
        service.contexts.bound_issue.return_value = {
            "coordinator_root": str(self.root), "context_id": "php83"}
        self.store.initialize_owner("discord")
        digest = "a" * 64
        branch = "dependency/#41"
        self.store.select_plan_revision_value(digest, "workspace_mode", "isolated")
        self.store.select_plan_revision_value(digest, "base_branch", branch)
        old = {"markdown_sha256": digest, "mode": "stacked", "plan": {
            "context": "php83", "execution_mode": "stacked", "workspace_mode": "da definire",
            "base_branch": "da definire"}}
        new = {**old, "markdown_sha256": "b" * 64,
               "plan": {**old["plan"], "workspace_mode": "isolated", "base_branch": branch}}
        message = InboundMessage(ChannelRef("discord", "thread"), "bad-output", "alice",
                                 "/revise-plan confirm", NOW.isoformat(), language="it")
        with patch("ai_evo_skills.conversation_service.report_plan", side_effect=[old, new]), \
             patch("ai_evo_skills.conversation_service.revision_choices", return_value={
                 "context": ["php83"], "execution_mode": ["stacked"],
                 "workspace_mode": ["isolated"], "base_branch": [branch]}), \
             patch("ai_evo_skills.conversation_service.project_handoff_skill",
                   side_effect=lambda _project, role: ("cmd", "base") if role == "issue_base_record"
                   else ("recipe", "revision")), \
             patch("ai_evo_skills.conversation_service.prepare_plan_revision_base",
                   return_value={"issue": 42, "status": "ready", "base_branch": branch,
                                 "base_oid": "c" * 40}), \
             patch("ai_evo_skills.conversation_service.preflight_plan_revision",
                   return_value={"issue": 42, "status": "ready"}), \
             patch.object(service, "_invoke_project_skill",
                          side_effect=ConversationError("invalid-output: expected a single JSON object")):
            reply = service._handle_authorized(
                self.store, IssueBinding(42, self.root / "issue-42", "discord", "thread"),
                message, {"repository": "owner/repo", "assignees": ["alice"]},
                Mock(assignee=Mock(return_value=True)), SimpleNamespace(developer_id="alice"))
        self.assertEqual("input_request", reply.kind)
        self.assertIn("piano locale è stato aggiornato", reply.text)
        self.assertIn("!plan-info", [action["command"] for action in reply.actions])
        self.assertEqual({}, self.store.plan_revision_draft(digest))

    def test_chat_clarification_buttons_select_a_read_only_path(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        service = ConversationService(self.root, self.root / "identities.json",
                                      ConversationConfig("chat", "supervise", "codex"), Mock())
        binding = IssueBinding(42, self.root / "issue-42", "discord", "thread")
        channel = ChannelRef("discord", "thread")
        self.store.initialize_owner("discord")
        message = InboundMessage(channel, "chat-question", "alice", "Come scomponiamo la issue?",
                                 NOW.isoformat(), language="it")
        with patch.object(service, "_run", return_value={
                "status": "clarification-required", "response": "Non ho registrato modifiche.",
                "clarification_request": {"question": "Come ridefiniamo il perimetro?", "options": [
                    {"id": "layers", "label": "Stack di layer", "description": "Indica layer e ordine dopo il clic."},
                    {"id": "subset", "label": "Sottoinsieme", "description": "Indica i controller dopo il clic."},
                    {"id": "other", "label": "Altro criterio", "description": "Descrivi il criterio dopo il clic."}]}}):
            reply = service._discuss(self.store, binding, message, "alice", "owner/repo", may_operate=True)
        self.assertEqual("input_request", reply.kind)
        self.assertEqual(4, len(reply.actions))
        self.assertEqual("Parliamone", reply.actions[-1]["label"])
        self.assertIn("Come ridefiniamo", reply.text)
        client = Mock()
        client.find_message.return_value = None
        client.send_message.return_value = "bot-message"
        DiscordConversationSink(client).send(reply)
        buttons = client.send_message.call_args.kwargs["components"][0]["components"]
        self.assertEqual(4, len(buttons))
        self.assertEqual("ai-evo:command:" + reply.actions[0]["command"], buttons[0]["custom_id"])
        from ai_evo_skills.discord_gateway import _decision_interaction_raw
        interaction = SimpleNamespace(
            id="interaction-1",
            data={"custom_id": buttons[0]["custom_id"]},
            message=SimpleNamespace(author=SimpleNamespace(id="bot")),
            channel=SimpleNamespace(id="thread", parent_id="parent"),
            guild=SimpleNamespace(id="guild"),
            user=SimpleNamespace(id="alice", bot=False), created_at=NOW)
        raw = _decision_interaction_raw(interaction, parent_id="parent", bot_user_id="bot")
        self.assertEqual(reply.actions[0]["command"], raw["content"])
        identities = Mock()
        identities.assignee.return_value = True
        developer = SimpleNamespace(developer_id="alice")
        discuss_choice = InboundMessage(channel, "chat-discuss", "alice",
                                        discord_command_text(reply.actions[-1]["command"]),
                                        NOW.isoformat(), language="it")
        with patch.object(service, "_run", return_value={
                "status": "answered", "response": "La prima opzione mantiene i layer proposti."}) as explain:
            explanation = service._handle_authorized(
                self.store, binding, discuss_choice,
                {"repository": "owner/repo", "assignees": ["alice"]}, identities, developer)
        self.assertEqual("assistant_response", explanation.kind)
        self.assertTrue(explain.call_args.kwargs["read_only"])
        self.assertEqual("inquiry", explain.call_args.kwargs["model_route"])
        self.assertIsNotNone(self.store.chat_clarification())
        choice = InboundMessage(channel, "chat-choice", "alice",
                                discord_command_text(reply.actions[0]["command"]),
                                NOW.isoformat(), language="it")
        with patch.object(service, "_run", return_value={
                "status": "answered", "response": "Indica layer e ordine."}) as run:
            continued = service._handle_authorized(
                self.store, binding, choice, {"repository": "owner/repo", "assignees": ["alice"]},
                identities, developer)
        self.assertEqual("assistant_response", continued.kind)
        self.assertTrue(run.call_args.kwargs["read_only"])
        selected = json.loads(run.call_args.args[4]["developer_message"])
        self.assertEqual("layers", selected["selected_option"]["id"])
        self.assertIn("do not start a workflow", selected["scope"])
        stale = service._handle_authorized(self.store, binding, choice,
                                           {"repository": "owner/repo", "assignees": ["alice"]},
                                           identities, developer)
        self.assertEqual("error", stale.kind)
        self.assertIn("non è più attiva", stale.text)

    def test_chat_confirmation_offers_confirm_change_and_discuss(self):
        from unittest.mock import Mock
        service = ConversationService(self.root, self.root / "identities.json",
                                      ConversationConfig("chat", "supervise", "codex"), Mock())
        binding = IssueBinding(42, self.root / "issue-42", "discord", "thread")
        message = InboundMessage(ChannelRef("discord", "thread"), "layer-confirm", "alice",
                                 "Confermi la ripartizione?", NOW.isoformat(), language="it")
        with patch.object(service, "_run", return_value={
                "status": "clarification-required", "response": "La verifica dei controller è ancora necessaria.",
                "clarification_request": {
                    "question": "Confermi questa ripartizione in due layer?",
                    "options": [
                        {"id": "confirm", "label": "Confermo", "description": "Mantieni L1 e L2 proposti."},
                        {"id": "change", "label": "Cambio assegnazione",
                         "description": "Indica quali controller spostare dopo il clic."}]}}):
            reply = service._discuss(self.store, binding, message, "alice", "owner/repo", may_operate=True)
        self.assertEqual(["Confermo", "Cambio assegnazione", "Parliamone"],
                         [action["label"] for action in reply.actions])
        self.assertEqual("input_request", reply.kind)

    def test_chat_followup_opens_workflow_menu_without_starting_work(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        service = ConversationService(self.root, self.root / "identities.json",
                                      ConversationConfig("chat", "supervise", "codex"), Mock())
        binding = IssueBinding(42, self.root / "issue-42", "discord", "thread")
        channel = ChannelRef("discord", "thread")
        self.store.initialize_owner("discord")
        message = InboundMessage(channel, "followup", "alice", "Come ripartiamo?",
                                 NOW.isoformat(), language="it")
        with patch.object(service, "_run", return_value={
                "status": "answered", "response": "Per ripartire scegli il profilo del workflow.",
                "next_actions": ["run_menu", "status"]}):
            reply = service._discuss(self.store, binding, message, "alice", "owner/repo", may_operate=True)
        self.assertEqual(["Avvia workflow", "Stato"], [action["label"] for action in reply.actions])
        self.assertEqual(["!run", "!status"], [action["command"] for action in reply.actions])
        client = Mock()
        client.find_message.return_value = None
        client.send_message.return_value = "bot-message"
        DiscordConversationSink(client).send(reply)
        self.assertEqual("ai-evo:command:!run",
                         client.send_message.call_args.kwargs["components"][0]["components"][0]["custom_id"])
        identities = Mock()
        identities.assignee.return_value = True
        developer = SimpleNamespace(developer_id="alice")
        run = InboundMessage(channel, "run-menu", "alice", discord_command_text("!run"),
                             NOW.isoformat(), language="it")
        with patch.object(service, "_supervise") as supervise:
            menu = service._handle_authorized(self.store, binding, run,
                                              {"repository": "owner/repo", "assignees": ["alice"]},
                                              identities, developer)
        self.assertIn("Scegli la modalità", menu.text)
        self.assertEqual(3, len(menu.actions))
        supervise.assert_not_called()

    def test_failed_supervisor_choice_keeps_guided_question(self):
        from unittest.mock import Mock

        agent = Mock()
        agent.run.side_effect = ConversationError("native execution failed")
        service = ConversationService(self.root, self.root / "identities.json",
                                      ConversationConfig("chat", "supervise", "codex"), agent)
        self.store.initialize_owner("discord")
        self.store.set_supervisor_notice("Rifare i commit?", waiting=True,
                                         profile="supervised-local", decision_request={
                                             "id": "673a57c8d6ff4299", "question": "Rifare i commit?",
                                             "options": [{"id": "redo", "label": "Rifare da zero",
                                                          "description": "Ricrea i test."}]})
        message = InboundMessage(ChannelRef("discord", "thread"), "failed-choice", "alice",
                                 "!choose 673a57c8d6ff4299 redo", NOW.isoformat())
        with patch.object(service, "recover_issue"):
            with self.assertRaisesRegex(ConversationError, "native execution failed"):
                service._run(self.store, message, "alice", "supervise",
                             {"issue": "42", "profile": "supervised-local"})
        notice = self.store.supervisor_notice()
        self.assertTrue(notice["waiting"])
        self.assertEqual("673a57c8d6ff4299", notice["decision_request"]["id"])

    def test_newer_supervisor_pause_supersedes_guided_breakdown_question(self):
        from types import SimpleNamespace
        from unittest.mock import Mock

        service = ConversationService(self.root, self.root / "identities.json",
                                      ConversationConfig("chat", "supervise", "codex"), Mock())
        self.store.initialize_owner("discord")
        self.store.set_supervisor_notice("Vecchia scelta single/review", waiting=True,
                                         profile="supervised-local", decision_request={
                                             "id": "673a57c8d6ff4299", "question": "Single o review?",
                                             "options": [
                                                 {"id": "single", "label": "Single", "description": "Un branch"},
                                                 {"id": "review", "label": "Review", "description": "Rivedere"}]})
        question_at = datetime.fromisoformat(self.store.supervisor_notice()["question_at"])
        supervisor = self.root / "issue-42/supervisor"
        run = supervisor / "runs/run-006"
        run.mkdir(parents=True)
        (supervisor / "state.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "status": "released",
            "current_assignment": "run-006", "profile": "supervised-local",
            "updated_at": (question_at + timedelta(seconds=2)).isoformat()}))
        (run / "run.json").write_text(json.dumps({"status": "released", "events": 1}))
        (run / "001-event.json").write_text(json.dumps({
            "sequence": 1, "recorded_at": (question_at + timedelta(seconds=1)).isoformat(),
            "event": {"event_type": "handoff", "status": "manual-assessment-required",
                      "reason": "plan-settings-required: completa le impostazioni del piano.",
                      "missing_inputs": []}}))
        channel = ChannelRef("discord", "thread")
        binding = IssueBinding(42, self.root / "issue-42", "discord", "thread")
        identities = Mock()
        identities.assignee.return_value = True
        metadata = {"repository": "owner/repo", "assignees": ["alice"]}
        developer = SimpleNamespace(developer_id="alice")
        status = service._handle_authorized(self.store, binding,
                                            InboundMessage(channel, "status-new", "alice", "/status",
                                                           question_at.isoformat(), language="it"),
                                            metadata, identities, developer)
        self.assertIn("completa le impostazioni del piano", status.text)
        self.assertIn("!plan-info, poi !revise-plan", status.text)
        self.assertNotIn("Single o review", status.text)
        self.assertEqual(("!plan-info", "!revise-plan"),
                         tuple(action["command"] for action in status.actions))
        old_choice = service._handle_authorized(self.store, binding,
                                                InboundMessage(channel, "old-choice", "alice",
                                                               "/choose 673a57c8d6ff4299 single",
                                                               question_at.isoformat(), language="it"),
                                                metadata, identities, developer)
        self.assertEqual("error", old_choice.kind)
        self.assertIn("non è più attiva", old_choice.text)

    def test_released_recipe_failure_supersedes_unstructured_old_question(self):
        from types import SimpleNamespace
        from unittest.mock import Mock

        service = ConversationService(self.root, self.root / "identities.json",
                                      ConversationConfig("chat", "supervise", "codex"), Mock())
        self.store.initialize_owner("discord")
        self.store.set_supervisor_notice("Quattro domande obsolete dopo il fallimento", waiting=True,
                                         profile="supervised-draft-prs")
        question_at = datetime.fromisoformat(self.store.supervisor_notice()["question_at"])
        supervisor = self.root / "issue-42/supervisor"
        run = supervisor / "runs/run-002"
        run.mkdir(parents=True)
        (supervisor / "state.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "status": "released",
            "current_assignment": "run-002", "profile": "supervised-draft-prs"}))
        (run / "run.json").write_text(json.dumps({"status": "released", "events": 1}))
        (run / "001-event.json").write_text(json.dumps({
            "sequence": 1, "recorded_at": (question_at - timedelta(seconds=1)).isoformat(),
            "event": {"type": "recipe-failed", "step": "record_analysis",
                      "reason": "record_analysis non ha registrato l'analisi."}}))
        channel = ChannelRef("discord", "thread")
        status = service._handle_authorized(
            self.store, IssueBinding(42, self.root / "issue-42", "discord", "thread"),
            InboundMessage(channel, "status-failed-02", "alice", "/status",
                           question_at.isoformat(), language="it"),
            {"repository": "owner/repo", "assignees": ["alice"]},
            Mock(assignee=Mock(return_value=True)), SimpleNamespace(developer_id="alice"))
        self.assertEqual("command_result", status.kind)
        self.assertIn("!run supervised-draft-prs", status.text)
        self.assertEqual(("!run supervised-draft-prs",), tuple(item["command"] for item in status.actions))
        self.assertNotIn("Quattro domande obsolete", status.text)
        self.assertNotIn("record di recovery sono incoerenti", status.text)

    def test_analysis_answer_restarts_supervisor_with_scoped_recorded_question(self):
        from types import SimpleNamespace
        from unittest.mock import Mock

        service = ConversationService(self.root, self.root / "identities.json",
                                      ConversationConfig("chat", "supervise", "codex"), Mock())
        self.store.initialize_owner("discord")
        question = "Come caratterizzare il ramo okAction?"
        self.store.set_pending({"schema_version": 1, "issue": 42, "kind": "supervisor_input",
                                "profile": "supervised-draft-prs", "missing_inputs": ["analysis_answer"],
                                "question": question,
                                "question_at": (NOW - timedelta(seconds=1)).isoformat()})
        channel = ChannelRef("discord", "thread")
        binding = IssueBinding(42, self.root / "issue-42", "discord", "thread")
        metadata = {"repository": "owner/repo", "assignees": ["alice"]}
        identities = Mock(assignee=Mock(return_value=True))
        developer = SimpleNamespace(developer_id="alice")
        status = service._handle_authorized(
            self.store, binding,
            InboundMessage(channel, "analysis-status", "alice", "/status", NOW.isoformat(), language="it"),
            metadata, identities, developer)
        self.assertIn(question, status.text)
        with patch.object(service, "_supervise", return_value=OutboundMessage(
                channel, "workflow_result", "Ripresa", "turn", "reply")) as supervise:
            service._handle_authorized(
                self.store, binding,
                InboundMessage(channel, "analysis-answer", "alice", "Caratterizza l'Error attuale",
                               NOW.isoformat(), language="it"), metadata, identities, developer)
        args, kwargs = supervise.call_args
        self.assertEqual("supervised-draft-prs", args[4])
        payload = json.loads(kwargs["developer_instructions"])
        self.assertEqual(question, payload["pending_question"])
        self.assertEqual("Caratterizza l'Error attuale", payload["developer_reply"])

    def test_investigation_records_only_a_structured_inactive_candidate(self):
        from unittest.mock import Mock
        service = ConversationService(self.root, self.root / 'identities.json',
                                      ConversationConfig('chat', 'supervise', 'codex'), Mock())
        channel = ChannelRef('discord', 'thread')
        binding = IssueBinding(42, self.root / 'issue-42', 'discord', 'thread')
        message = InboundMessage(channel, 'investigate-proposal', 'alice',
                                 '!investigate-error', NOW.isoformat(), language='it')
        proposal = {'schema_version': 1, 'action': 'status', 'reason_code': 'specific_cause',
                    'match': {}, 'rationale': 'Check verified state',
                    'expected_status': 'ready', 'evidence': ['result.json']}
        output = {'status': 'answered', 'response': 'Diagnosi verificabile.',
                  'proposed_action': None, 'resolution_proposal': proposal}
        with patch.object(service, '_run', return_value=output), \
             patch('ai_evo_skills.outcome_resolution_cache.propose',
                   return_value={'id': 'a' * 64}) as record:
            reply = service._discuss(self.store, binding, message, 'alice',
                                     'owner/repo', may_operate=False, inquiry_only=True,
                                     resolution_source=self.root / 'issue-42/source')
        self.assertEqual('assistant_response', reply.kind)
        self.assertIn('Proposta registrata come candidata', reply.text)
        self.assertEqual(proposal, record.call_args.args[4])
        with patch.object(service, '_run', return_value=output):
            with self.assertRaisesRegex(ConversationError, 'lacks a verified investigation source'):
                service._discuss(self.store, binding, message, 'alice',
                                 'owner/repo', may_operate=False, inquiry_only=True)

    def test_investigate_error_reads_notice_and_never_starts_work(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from ai_evo_skills.discord_channel import discord_command_text
        service=ConversationService(self.root,self.root/'identities.json',
                                    ConversationConfig('chat','supervise','codex'),Mock())
        channel=ChannelRef('discord','thread')
        binding=IssueBinding(42,self.root/'issue-42','discord','thread')
        identities=Mock();identities.assignee.return_value=True
        self.store.initialize_owner(channel.channel_key)
        message=InboundMessage(channel,'investigate','alice',discord_command_text('!investigate-error'),NOW.isoformat())
        with patch.object(service,'_current_supervisor_notice',return_value={'reason':'finding is not grounded','attempt':'attempt-01','profile':'supervised-draft-prs'}), \
             patch.object(service,'_discuss',return_value=OutboundMessage(channel,'assistant_response','Diagnosis','investigate','result')) as discuss:
            reply=service._handle_authorized(self.store,binding,message,
                {'repository':'owner/repo','assignees':['alice']},identities,SimpleNamespace(developer_id='alice'))
        self.assertEqual('assistant_response',reply.kind)
        self.assertIn('finding is not grounded',discuss.call_args.args[2].text)
        self.assertFalse(discuss.call_args.kwargs['may_operate'])
        self.assertTrue(discuss.call_args.kwargs['inquiry_only'])
        self.assertIsNone(self.store.snapshot()['active_work'])

    def test_investigate_error_passes_verified_fallback_source_to_ai(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from ai_evo_skills.discord_channel import discord_command_text
        service = ConversationService(self.root, self.root / 'identities.json',
                                      ConversationConfig('chat', 'supervise', 'codex'), Mock())
        channel = ChannelRef('discord', 'thread')
        binding = IssueBinding(42, self.root / 'issue-42', 'discord', 'thread')
        identities = Mock(); identities.assignee.return_value = True
        self.store.initialize_owner(channel.channel_key)
        source = self.root / 'issue-42/attempt-01/host-recipe-001'
        message = InboundMessage(channel, 'investigate-source', 'alice',
                                 discord_command_text('!investigate-error'), NOW.isoformat())
        with patch.object(service, '_current_supervisor_notice',
                          return_value={'reason': 'typed stop', 'attempt': 'attempt-01',
                                        'profile': 'supervised-local'}), \
             patch('ai_evo_skills.outcome_resolution_cache.latest_source', return_value=source), \
             patch.object(service, '_discuss', return_value=OutboundMessage(
                 channel, 'assistant_response', 'Diagnosis', 'investigate', 'result')) as discuss:
            service._handle_authorized(self.store, binding, message,
                {'repository': 'owner/repo', 'assignees': ['alice']},
                identities, SimpleNamespace(developer_id='alice'))
        self.assertEqual(source, discuss.call_args.kwargs['resolution_source'])
        self.assertIn('typed_resolution_source', discuss.call_args.args[2].text)

    def test_investigation_resolution_requires_preview_and_fresh_confirmation(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from ai_evo_skills.discord_channel import discord_command_text
        contexts = SimpleNamespace(project=self.root,
                                   bound_issue=lambda _: {'coordinator_root': str(self.root)})
        service = ConversationService(self.root, self.root/'identities.json',
                                      ConversationConfig('chat', 'supervise', 'codex'), Mock(), contexts)
        channel = ChannelRef('discord', 'thread')
        binding = IssueBinding(42, self.root/'issue-42', 'discord', 'thread')
        identities = Mock(); identities.assignee.return_value = True
        developer = SimpleNamespace(developer_id='alice')
        self.store.initialize_owner(channel.channel_key)
        preview = {'schema_version': 1, 'status': 'ready', 'issue': 42, 'attempt': 1,
                   'snapshot_id': 'a'*64, 'base_branch': 'main', 'base_oid': 'b'*40,
                   'changes': [{'field': 'risks', 'old': 'old', 'new': 'new'}], 'summary': 'Correct stale plan'}
        applied = {'schema_version': 1, 'status': 'applied', 'issue': 42, 'attempt': 1,
                   'plan_json_sha256': 'c'*64, 'plan_sha256': 'd'*64, 'next_command': '!plan-info'}
        def send(command, number):
            message = InboundMessage(channel, str(number), 'alice', discord_command_text(command), NOW.isoformat())
            return service._handle_authorized(self.store, binding, message,
                {'repository': 'owner/repo', 'assignees': ['alice']}, identities, developer)
        with patch.object(service, '_current_supervisor_notice', return_value={
                 'reason': 'finding is not grounded', 'attempt': 'attempt-01', 'profile': 'supervised-draft-prs'}), \
             patch.object(service, '_discuss', return_value=OutboundMessage(channel, 'assistant_response',
                 'Diagnosis', 'investigate', 'result')), \
             patch('ai_evo_skills.conversation_service.investigation_resolution',
                   side_effect=[preview, preview, preview, preview, applied]) as resolution:
            diagnosis = send('!investigate-error', 1)
            self.assertIn('Azione verificata', diagnosis.text)
            action = diagnosis.actions[0]['command']
            identity = action.split()[1]
            with self.assertRaises(ConversationError):
                send(f'!resolve-error {identity} yes', 2)
            question = send(action, 3)
            self.assertIn('Prima: old', question.text)
            self.assertEqual(2, len(question.actions))
            result = send(f'!resolve-error {identity} yes', 4)
        self.assertIn('digest JSON', result.text)
        self.assertIsNone(self.store.investigation_resolution())
        self.assertIsNone(self.store.snapshot()['active_work'])
        self.assertEqual('a'*64, resolution.call_args.args[-1])

    def test_investigation_resolution_rejects_changed_snapshot(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from ai_evo_skills.discord_channel import discord_command_text
        contexts = SimpleNamespace(project=self.root,
                                   bound_issue=lambda _: {'coordinator_root': str(self.root)})
        service = ConversationService(self.root, self.root/'identities.json',
                                      ConversationConfig('chat', 'supervise', 'codex'), Mock(), contexts)
        channel = ChannelRef('discord', 'thread')
        binding = IssueBinding(42, self.root/'issue-42', 'discord', 'thread')
        identities = Mock(); identities.assignee.return_value = True
        self.store.initialize_owner(channel.channel_key)
        self.store.set_investigation_resolution({'id': 'e'*24, 'snapshot_id': 'a'*64,
            'adapter': 'discord', 'session': 'thread', 'actor': 'alice', 'previewed': True,
            'expires_at': (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat()})
        message = InboundMessage(channel, 'stale', 'alice',
            discord_command_text('!resolve-error ' + 'e'*24 + ' yes'), NOW.isoformat())
        with patch('ai_evo_skills.conversation_service.investigation_resolution',
                   return_value={'status': 'ready', 'snapshot_id': 'b'*64}) as resolution:
            with self.assertRaisesRegex(ConversationError, 'base o il piano sono cambiati'):
                service._handle_authorized(self.store, binding, message,
                    {'repository': 'owner/repo', 'assignees': ['alice']}, identities,
                    SimpleNamespace(developer_id='alice'))
        self.assertEqual(1, resolution.call_count)
        self.assertIsNone(self.store.investigation_resolution())

    def test_investigation_resolution_rejects_expired_confirmation(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from ai_evo_skills.discord_channel import discord_command_text
        contexts = SimpleNamespace(project=self.root,
                                   bound_issue=lambda _: {'coordinator_root': str(self.root)})
        service = ConversationService(self.root, self.root/'identities.json',
                                      ConversationConfig('chat', 'supervise', 'codex'), Mock(), contexts)
        channel = ChannelRef('discord', 'thread')
        binding = IssueBinding(42, self.root/'issue-42', 'discord', 'thread')
        identities = Mock(); identities.assignee.return_value = True
        self.store.initialize_owner(channel.channel_key)
        self.store.set_investigation_resolution({'id': 'e'*24, 'snapshot_id': 'a'*64,
            'adapter': 'discord', 'session': 'thread', 'actor': 'alice', 'previewed': True,
            'expires_at': (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()})
        message = InboundMessage(channel, 'expired', 'alice',
            discord_command_text('!resolve-error ' + 'e'*24 + ' yes'), NOW.isoformat())
        with patch('ai_evo_skills.conversation_service.investigation_resolution') as resolution:
            with self.assertRaisesRegex(ConversationError, 'scaduta'):
                service._handle_authorized(self.store, binding, message,
                    {'repository': 'owner/repo', 'assignees': ['alice']}, identities,
                    SimpleNamespace(developer_id='alice'))
            resolution.assert_not_called()
        self.assertIsNone(self.store.investigation_resolution())

    def test_issue_toolbar_categories_fit_discord(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from ai_evo_skills.discord_channel import ISSUE_TOOLBAR_CATEGORIES, ISSUE_TOOLBAR_COMMANDS, discord_command_text
        service = ConversationService(self.root, self.root/'identities.json',
                                      ConversationConfig('chat','supervise','codex'), Mock())
        channel = ChannelRef('discord','thread')
        binding = IssueBinding(42,self.root/'issue-42','discord','thread')
        identities = Mock(); identities.assignee.return_value = True
        responses = []
        requests = ('!toolbar', *(f'!toolbar {category}' for category in ISSUE_TOOLBAR_CATEGORIES))
        for number, content in enumerate(requests, 1):
            message = InboundMessage(channel,str(number),'alice',discord_command_text(content),NOW.isoformat())
            response = service._handle_authorized(self.store,binding,message,
                {'repository':'owner/repo','assignees':['alice']},identities,SimpleNamespace(developer_id='alice'))
            self.assertLessEqual(len(response.actions),25)
            responses.append(response)
        self.assertEqual({f'!toolbar {category}' for category in ISSUE_TOOLBAR_CATEGORIES},
                         {action['command'] for action in responses[0].actions})
        commands = [action['command'] for response in responses[1:] for action in response.actions]
        self.assertEqual(set(ISSUE_TOOLBAR_COMMANDS),set(commands)-{'!toolbar'})
        self.assertIn('!sync-base',commands)
        self.assertIn('!autopilot enable', [action['command'] for action in responses[4].actions])
        self.assertEqual(4, next(action['style'] for action in responses[3].actions if action['command']=='!stop'))
        self.assertEqual(2, next(action['style'] for action in responses[4].actions if action['command']=='!toolbar'))
        self.assertEqual('settings',parse_command('/toolbar settings').argument)
        with self.assertRaises(ConversationError):
            parse_command('/toolbar 2')
        client=Mock();client.find_message.return_value=None;client.send_message.return_value='sent'
        sink=DiscordConversationSink(client)
        for response in responses: sink.send(response)
        self.assertEqual(len(requests),client.send_message.call_count)

    def test_discord_sink_attaches_guided_buttons_only_to_last_part(self):
        from unittest.mock import Mock
        client = Mock()
        client.find_message.return_value = None
        client.send_message.side_effect = ["1", "2"]
        sink = DiscordConversationSink(client)
        message = OutboundMessage(ChannelRef("discord", "12345678901234567"), "input_request",
                                  "Long text. " * 200, "turn", "guided-buttons", actions=(
                                      {"label": "Proceed", "command": "!choose 0123456789abcdef proceed"},
                                      {"label": "Discuss", "command": "!discuss-choice 0123456789abcdef"}))
        sink.send(message)
        self.assertGreater(client.send_message.call_count, 1)
        for call in client.send_message.call_args_list[:-1]:
            self.assertNotIn("components", call.kwargs)
        components = client.send_message.call_args_list[-1].kwargs["components"]
        self.assertEqual(2, len(components[0]["components"]))
        self.assertEqual("ai-evo:command:!choose 0123456789abcdef proceed",
                         components[0]["components"][0]["custom_id"])
        client.send_message.reset_mock()
        client.send_message.side_effect = ["3"]
        choice = OutboundMessage(ChannelRef("discord", "12345678901234567"), "command_result",
                                 "Select branch", "turn-branch", "branch-buttons", actions=(
                                     {"label": "feature/foo", "command": "!revise-plan pick " + "a" * 16 + " base_branch 2 " + "b" * 12},))
        sink.send(choice)
        self.assertIn("!revise-plan pick", client.send_message.call_args.kwargs["components"][0]["components"][0]["custom_id"])
        client.send_message.reset_mock()
        client.send_message.side_effect = ["4"]
        context = OutboundMessage(ChannelRef("discord", "12345678901234567"), "command_result",
                                  "Select context", "turn-context", "context-buttons", actions=(
                                      {"label": "Context", "command": "!revise-plan choices context 1"},
                                      {"label": "php83", "command": "!revise-plan pick " + "a" * 16 + " context 1 " + "b" * 12}))
        sink.send(context)
        buttons = client.send_message.call_args.kwargs["components"][0]["components"]
        self.assertEqual("ai-evo:command:!revise-plan choices context 1", buttons[0]["custom_id"])
        self.assertIn(" context 1 ", buttons[1]["custom_id"])
        client.send_message.reset_mock()
        client.send_message.side_effect = ["5"]
        approval = OutboundMessage(ChannelRef("discord", "12345678901234567"), "workflow_result",
                                   "Review plan", "turn-approval", "plan-approval", actions=(
                                       {"label": "Conferma approvazione", "command": "!approve-plan " + "a" * 64},))
        sink.send(approval)
        self.assertEqual("ai-evo:command:!approve-plan " + "a" * 64,
                         client.send_message.call_args.kwargs["components"][0]["components"][0]["custom_id"])
        client.send_message.reset_mock()
        client.send_message.side_effect = ["6"]
        run_choices = OutboundMessage(ChannelRef("discord", "12345678901234567"), "command_result",
                                      "Choose implementation mode", "turn-run", "run-menu", actions=(
                                          {"label": "Solo branch", "command": "!run supervised-branch-only"},
                                          {"label": "PR draft", "command": "!run supervised-draft-prs"}))
        sink.send(run_choices)
        self.assertEqual(["ai-evo:command:!run supervised-branch-only",
                          "ai-evo:command:!run supervised-draft-prs"],
                         [button["custom_id"] for button in
                          client.send_message.call_args.kwargs["components"][0]["components"]])

    def test_guided_actions_survive_outbound_replay(self):
        actions = ({"label": "Proceed", "command": "!choose 0123456789abcdef proceed"},)
        self.store.append_outbound("discord", "thread", event_id="answer:response",
                                   kind="input_request", content="Choose one", actions=actions)
        recorded = self.store.find_event("discord", "thread", "answer:response")
        self.assertEqual(list(actions), recorded["actions"])

    def test_decision_interaction_requires_our_message_and_managed_thread(self):
        from types import SimpleNamespace
        from ai_evo_skills.discord_gateway import _decision_interaction_raw
        channel = SimpleNamespace(id=300, parent_id=200)
        interaction = SimpleNamespace(
            data={"custom_id": "ai-evo:command:!choose 0123456789abcdef proceed"},
            message=SimpleNamespace(author=SimpleNamespace(id=900)), channel=channel,
            guild=SimpleNamespace(id=100), id=400,
            user=SimpleNamespace(id=500, bot=False), created_at=NOW)
        raw = _decision_interaction_raw(interaction, parent_id="200", bot_user_id="900")
        self.assertEqual("!choose 0123456789abcdef proceed", raw["content"])
        self.assertTrue(raw["_interaction"])
        self.assertIsNone(_decision_interaction_raw(interaction, parent_id="201", bot_user_id="900"))
        self.assertIsNone(_decision_interaction_raw(interaction, parent_id="200", bot_user_id="901"))
        interaction.data = {"custom_id": "ai-evo:command:!switch-ai claude"}
        self.assertEqual("!switch-ai claude", _decision_interaction_raw(
            interaction, parent_id="200", bot_user_id="900")["content"])
        interaction.data = {"custom_id": "ai-evo:command:!switch-ai-catalog claude"}
        self.assertEqual("!switch-ai-catalog claude", _decision_interaction_raw(
            interaction, parent_id="200", bot_user_id="900")["content"])
        interaction.data = {"custom_id": "ai-evo:command:!revise-plan choices base_branch 1"}
        self.assertEqual("!revise-plan choices base_branch 1", _decision_interaction_raw(
            interaction, parent_id="200", bot_user_id="900")["content"])
        interaction.data = {"custom_id": "ai-evo:command:!revise-plan choices context 1"}
        self.assertEqual("!revise-plan choices context 1", _decision_interaction_raw(
            interaction, parent_id="200", bot_user_id="900")["content"])
        interaction.data = {"custom_id": "ai-evo:command:!revise-plan pick " + "a" * 16 + " context 1 " + "b" * 12}
        self.assertIn(" context 1 ", _decision_interaction_raw(
            interaction, parent_id="200", bot_user_id="900")["content"])
        interaction.data = {"custom_id": "ai-evo:command:!approve invalid"}
        self.assertIsNone(_decision_interaction_raw(interaction, parent_id="200", bot_user_id="900"))
        interaction.data = {"custom_id": "ai-evo:command:!approve " + "a" * 24}
        self.assertEqual("!approve " + "a" * 24, _decision_interaction_raw(
            interaction, parent_id="200", bot_user_id="900")["content"])
        interaction.data = {"custom_id": "ai-evo:command:!revoke " + "a" * 24}
        self.assertEqual("!revoke " + "a" * 24, _decision_interaction_raw(
            interaction, parent_id="200", bot_user_id="900")["content"])
        interaction.data = {"custom_id": "ai-evo:command:!approve-plan " + "a" * 64}
        self.assertEqual("!approve-plan " + "a" * 64, _decision_interaction_raw(
            interaction, parent_id="200", bot_user_id="900")["content"])
        interaction.data = {"custom_id": "ai-evo:command:!run supervised-draft-prs"}
        self.assertEqual("!run supervised-draft-prs", _decision_interaction_raw(
            interaction, parent_id="200", bot_user_id="900")["content"])

    def test_decision_interaction_acknowledges_before_queuing(self):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock

        bridge = object.__new__(DiscordGatewayBridge)
        bridge.parent_id = "200"
        bridge.bot_user_id = "900"
        order = []
        response = AsyncMock()
        response.send_message.side_effect = lambda *args, **kwargs: order.append("ack")
        bridge._enqueue = AsyncMock(side_effect=lambda raw: order.append("enqueue"))
        interaction = SimpleNamespace(
            data={"custom_id": "ai-evo:command:!choose 0123456789abcdef proceed"},
            message=SimpleNamespace(author=SimpleNamespace(id=900)),
            channel=SimpleNamespace(id=300, parent_id=200), guild=SimpleNamespace(id=100),
            id=400, user=SimpleNamespace(id=500, bot=False), created_at=NOW,
            response=response)

        asyncio.run(bridge.handle_decision_interaction(interaction))

        self.assertEqual(["ack", "enqueue"], order)
        self.assertFalse(response.send_message.call_args.kwargs["ephemeral"])
        self.assertIn("!queue", response.send_message.call_args.args[0])
        self.assertIn("Scelta ricevuta: `!choose 0123456789abcdef proceed`",
                      response.send_message.call_args.args[0])
        self.assertEqual("!choose 0123456789abcdef proceed",
                         bridge._enqueue.call_args.args[0]["content"])

    def test_italian_status_translates_saved_supervisor_question_once(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import Mock

        service = ConversationService(self.root, self.root / "identities.json",
                                      ConversationConfig("chat", "supervise", "codex"), Mock())
        binding = IssueBinding(42, self.root / "issue-42", "discord", "thread")
        channel = ChannelRef("discord", "thread")
        metadata = {"repository": "owner/repo", "assignees": ["alice"]}
        identities = Mock()
        identities.assignee.return_value = True
        developer = SimpleNamespace(developer_id="alice")
        original = ("How do you want to proceed with #12906?\n\n"
                    "- Rebase onto `feature/php8-migration` after #12929 merges.\n"
                    "- Proceed manually with the existing branch.\n\n"
                    "The local recipe has finished; the next step requires a decision.")
        italian = ("Come vuoi procedere con #12906?\n\n"
                   "- Esegui il rebase su `feature/php8-migration` dopo il merge di #12929.\n"
                   "- Procedi manualmente con il branch esistente.\n\n"
                   "La recipe locale è terminata; il prossimo passo richiede una decisione.")
        self.store.set_supervisor_notice(original, waiting=True, profile="supervised-local")

        def status(event_id: str) -> OutboundMessage:
            message = InboundMessage(channel, event_id, "alice", "/status", NOW.isoformat(),
                                     language="it")
            return service._handle_authorized(self.store, binding, message, metadata,
                                              identities, developer)

        with patch.object(service, "_run", return_value={"status": "answered",
                "response": italian, "proposed_action": None}) as run:
            first = status("status-it-1")
            second = status("status-it-2")
        self.assertIn(italian, first.text)
        self.assertIn(italian, second.text)
        self.assertNotIn("How do you want", first.text)
        self.assertEqual(1, run.call_count)
        self.assertTrue(run.call_args.kwargs["read_only"])
        self.assertFalse(run.call_args.kwargs["lock_work"])
        self.assertEqual("it", run.call_args.args[4]["response_language"])
        self.assertEqual(original, self.store.supervisor_notice()["reason"])

    def test_status_uses_original_reason_when_translation_needs_clarification(self) -> None:
        from unittest.mock import Mock

        service = ConversationService(self.root, self.root / "identities.json",
                                      ConversationConfig("chat", "supervise", "codex"), Mock())
        message = InboundMessage(ChannelRef("discord", "thread"), "status", "alice", "/status",
                                 NOW.isoformat(), language="it")
        reason = "La recipe 03 attende la scelta tra single e stacked."
        with patch.object(service, "_run", return_value={"status": "clarification-required",
                                                           "response": "Come vuoi procedere?"}) as run:
            self.assertEqual(reason, service._status_reason(self.store, message, "alice", "owner/repo", reason))
            self.assertEqual(reason, service._status_reason(self.store, message, "alice", "owner/repo", reason))
        self.assertEqual(1, run.call_count)
        other_reason = "La recipe 03 è in pausa."
        with patch.object(service, "_run", side_effect=ConversationError("translation failed")):
            self.assertEqual(other_reason, service._status_reason(
                self.store, message, "alice", "owner/repo", other_reason))

    def test_saved_file_decision_resumes_original_profile_with_scoped_instructions(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        service = ConversationService(self.root, self.root / "identities.json",
                                      ConversationConfig("chat", "supervise", "codex"), Mock())
        binding = IssueBinding(42, self.root / "issue-42", "discord", "thread")
        channel = ChannelRef("discord", "thread")
        identities = Mock()
        identities.assignee.return_value = True
        developer = SimpleNamespace(developer_id="alice")
        metadata = {"repository": "owner/repo", "assignees": ["alice"]}
        self.store.initialize_owner(channel.channel_key)
        self.store.set_supervisor_notice("Adopt, discard or move the untracked files?", waiting=True,
                                         profile="supervised-draft-prs")
        message = InboundMessage(channel, "answer", "alice", "scartarli",
                                 (datetime.now(timezone.utc) + timedelta(seconds=1)).isoformat())
        with patch.object(service, "_supervise", return_value="resumed") as resume:
            self.assertEqual("resumed", service._handle_authorized(
                self.store, binding, message, metadata, identities, developer))
        self.assertEqual("supervised-draft-prs", resume.call_args.args[-1])
        instruction = json.loads(resume.call_args.kwargs["developer_instructions"])
        self.assertEqual("scartarli", instruction["developer_reply"])
        self.assertIn("untracked files", instruction["pending_question"])
        from dataclasses import replace
        with patch.object(service, "_discuss", return_value="discussion") as discuss, patch.object(service, "_supervise") as resume:
            for answer in ("perché?", "non scartarli"):
                self.assertEqual("discussion", service._handle_authorized(
                    self.store, binding, replace(message, text=answer), metadata, identities, developer))
            resume.assert_not_called()
            (self.root / "issue-42/attempt-02").mkdir()
            self.assertEqual("discussion", service._handle_authorized(
                self.store, binding, message, metadata, identities, developer))
            resume.assert_not_called()

    def test_exact_commands_do_not_guess_natural_intent(self) -> None:
        self.assertEqual("run", parse_command("/run supervised-local").name)
        self.assertEqual("supervised-branch-only", parse_command("/run supervised-branch-only").argument)
        self.assertEqual("rebase-branch", parse_command("/rebase-branch").name)
        self.assertEqual("take", parse_command("/take").name)
        self.assertEqual("revoke", parse_command("/revoke request-123").name)
        self.assertIsNone(parse_command("Puoi fare /take dopo?"))
        self.assertTrue(explicit_opposition("Mi oppongo al cambio"))
        self.assertFalse(explicit_opposition("non so se oppormi"))
        self.assertEqual("a" * 64, parse_command("/approve-plan " + "a" * 64).argument)
        self.assertEqual("approve-plan", parse_command("/approve-plan").name)
        for text in ("/take please", "/run anything", "/rebase-branch now", "/approve", "/approve ",
                     "/approve-plan " + "A" * 64):
            with self.subTest(text=text), self.assertRaises(ConversationError):
                parse_command(text)

    def test_conflicting_context_allows_diagnosis_but_not_work(self) -> None:
        class Agent:
            def __init__(self):
                self.calls = []

            def run(self, turn_id, command, adapter, inputs, artifacts, **options):
                self.calls.append((command, inputs, options))
                return {"status": "action-proposed", "response": "The trunk advanced.",
                        "proposed_action": {"kind": "run_supervisor", "profile": "supervised-local", "issue": 42}}

        worklog = self.root / "issue-42"
        (worklog / "issue-metadata.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "repository": "owner/repo", "assignees": ["alice-gh"]}))
        identity_dir = self.root / "conversations"
        identity_dir.mkdir(mode=0o700)
        identities_path = identity_dir / "identities.json"
        identities_path.write_text(json.dumps({"schema_version": 1, "identities": [{
            "developer_id": "alice", "display_name": "Alice", "github_login": "alice-gh",
            "git_emails": [], "git_names": [], "external_accounts": [
                {"adapter": "discord", "external_user_id": "user-1"},
                {"adapter": "discord", "external_user_id": "user-2"}],
            "role": "developer", "enabled": True, "can_create_issue": True,
            "repository_allowlist": ["owner/repo"]}]}))
        identities_path.chmod(0o600)
        agent = Agent()
        service = ConversationService(self.root, identities_path,
                                      ConversationConfig("chat", "supervise", "codex"), agent)
        binding = IssueBinding(42, worklog, "discord", "thread-1")
        channel = ChannelRef("discord", "thread-1")

        def send(message_id, text, user="user-1"):
            return service.handle(binding, InboundMessage(channel, message_id, user, text,
                                                          "2026-11-30T12:00:00Z"))

        class Contexts:
            project = self.root

            def evidence(self, issue):
                return {"status": "conflict", "reason": "wrong_trunk", "sources": []}

            def bound_issue(self, issue):
                raise ConversationError("issue context evidence conflicts; reconcile before continuing")

        service.contexts = Contexts()
        # Even a pending input must not turn diagnostic free text into a supervisor run.
        self.store.set_pending({"schema_version": 1, "issue": 42, "kind": "supervisor_input",
                               "profile": "supervised-local", "missing_inputs": ["branch"],
                               "question_at": "2026-11-30T11:00:00Z"})
        reply = send("diagnose", "Implement the fix for this issue")[0]
        self.assertEqual("assistant_response", reply.kind)
        self.assertIn("The trunk advanced.", reply.text)
        self.assertIn("read-only diagnosis", reply.text)
        self.assertEqual(1, len(agent.calls))
        command, inputs, options = agent.calls[0]
        self.assertEqual("chat", command)
        self.assertTrue(options["read_only"])
        self.assertFalse(options["conversation_required"])
        self.assertEqual(self.root, options["project_root"])
        self.assertIn("wrong_trunk", inputs["conversation_context"])
        self.assertIsNotNone(self.store.get_pending())
        self.assertIsNone(self.store.snapshot()["active_work"])
        reply = send("run-blocked", "/run supervised-local")[0]
        self.assertEqual("error", reply.kind)
        self.assertIn("conflicts", reply.text)
        self.assertEqual(1, len(agent.calls))
        with patch("ai_evo_skills.conversation_service.project_skill_names",
                   side_effect=lambda project, kind, query: [query] if kind == "recipe" else []):
            reply = send("skill-blocked", "/example-recipe")[0]
        self.assertEqual("error", reply.kind)
        self.assertIn("conflicts", reply.text)
        self.assertEqual(1, len(agent.calls))
        with patch.object(agent, "run", return_value={
                "status": "out-of-issue", "response": "A separate task.",
                "proposed_action": {"kind": "record_followup"}}):
            with patch("ai_evo_skills.conversation_service.record_followup") as record:
                reply = send("followup-blocked", "Record this as a follow-up")[0]
                record.assert_not_called()
                self.assertEqual("assistant_response", reply.kind)

    def test_autopilot_commands_enable_then_run_and_enforce_ownership(self):
        class Agent:
            def __init__(self):
                self.calls = []

            def run(self, turn_id, command, adapter, inputs, artifacts, **options):
                self.calls.append(inputs)
                return {"status": "completed-draft-prs", "issue": 42,
                        "profile": inputs["profile"], "reason": "Done"}

        worklog = self.root / "issue-42"
        (worklog / "issue-metadata.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "repository": "owner/repo", "assignees": ["alice-gh"]}))
        identity_dir = self.root / "conversations"
        identity_dir.mkdir(mode=0o700)
        identities_path = identity_dir / "identities.json"
        identities_path.write_text(json.dumps({"schema_version": 1, "identities": [{
            "developer_id": "alice", "display_name": "Alice", "github_login": "alice-gh",
            "git_emails": [], "git_names": [], "external_accounts": [
                {"adapter": "discord", "external_user_id": "user-1"},
                {"adapter": "discord", "external_user_id": "user-2"}],
            "role": "developer", "enabled": True, "can_create_issue": True,
            "repository_allowlist": ["owner/repo"]}]}))
        identities_path.chmod(0o600)
        agent = Agent()
        service = ConversationService(self.root, identities_path,
                                      ConversationConfig("chat", "supervise", "codex"), agent)
        binding = IssueBinding(42, worklog, "discord", "thread-1")
        channel = ChannelRef("discord", "thread-1")

        def send(message_id, text, user="user-1"):
            return service.handle(binding, InboundMessage(channel, message_id, user, discord_command_text(text),
                                                          "2026-11-30T12:00:00Z"))

        from types import SimpleNamespace
        from ai_evo_skills.autopilot import status
        project = self.root / "project"
        project.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=project, check=True)
        (project / ".ai-evo").mkdir()
        (project / ".ai-evo-work").symlink_to(self.root, target_is_directory=True)
        service.contexts = SimpleNamespace(project=project,
            bound_issue=lambda issue: {"coordinator_root": str(project)})
        self.assertEqual("enable", parse_command("/autopilot enable").argument)
        self.assertEqual("status", parse_command("/autopilot").argument)
        with self.assertRaises(ConversationError):
            parse_command("/autopilot enable draft-pr")
        self.assertIn("awaiting-goal", send("enable", "!autopilot enable")[0].text)
        self.assertFalse(status(project, 42)["enabled"])
        self.assertIn("language: English (en); autopilot: off", send("status-before-goal", "!status")[0].text)
        self.assertFalse(agent.calls)
        self.assertIn("awaiting-goal", send("check", "!autopilot status")[0].text)
        self.assertEqual("workflow_result", send("run", "/run supervised-draft-prs")[0].kind)
        self.assertTrue(status(project, 42)["enabled"])
        self.assertEqual("draft-pr", status(project, 42)["goal"])
        self.assertIn("language: English (en); autopilot: on", send("status-enabled", "!status")[0].text)
        self.assertIn("goal_conflict", send("other-goal", "/run supervised-branch-only")[0].text)
        self.assertEqual(1, len(agent.calls))
        self.assertIn("disabled", send("disable", "!autopilot disable")[0].text)
        self.assertFalse(status(project, 42)["enabled"])
        self.assertIn("autopilot: off", send("status-disabled", "!status")[0].text)
        metadata = worklog / "issue-metadata.json"
        data = json.loads(metadata.read_text())
        data["assignees"] = []
        metadata.write_text(json.dumps(data))
        self.assertEqual("error", send("unauthorized", "/autopilot enable")[0].kind)
        self.assertFalse(status(project, 42)["enabled"])
        self.assertEqual("command_result", send("observer-status", "/autopilot status")[0].kind)

    def test_service_authorizes_issue_turn_and_keeps_chat_read_only(self) -> None:
        class Agent:
            def __init__(self):
                self.calls = []
                self.forced_status = None
                self.forced_missing_inputs = None

            def run(self, turn_id, command, adapter, inputs, artifacts, *, read_only=False,
                    on_start=None, on_finish=None, catalog_adapter=None):
                self.calls.append((command, inputs, read_only))
                if read_only:
                    response = ("Reply about the issue." if inputs["response_language"] == "en"
                                else "Risposta sulla issue.")
                    return {"status": "answered", "response": response,
                            "proposed_action": None}
                reason = ("Work completed." if inputs["response_language"] == "en"
                          else "Lavoro concluso.")
                return {"status": (self.forced_status or {
                    "supervised-local": "completed-local",
                    "supervised-draft-prs": "completed-draft-prs",
                    "supervised-branch-only": "completed-branch-only",
                }[inputs["profile"]]), "issue": 42,
                        "profile": inputs["profile"], "reason": reason,
                        "missing_inputs": self.forced_missing_inputs}

        worklog = self.root / "issue-42"
        (worklog / "issue-metadata.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "repository": "owner/repo", "assignees": ["alice-gh"]}))
        identity_dir = self.root / "conversations"
        identity_dir.mkdir(mode=0o700)
        identities_path = identity_dir / "identities.json"
        identities_path.write_text(json.dumps({"schema_version": 1, "identities": [{
            "developer_id": "alice", "display_name": "Alice", "github_login": "alice-gh",
            "git_emails": [], "git_names": [], "external_accounts": [
                {"adapter": "discord", "external_user_id": "user-1"},
                {"adapter": "discord", "external_user_id": "user-2"}],
            "role": "developer", "enabled": True, "can_create_issue": True,
            "repository_allowlist": ["owner/repo"]}]}))
        identities_path.chmod(0o600)
        agent = Agent()
        service = ConversationService(self.root, identities_path,
                                      ConversationConfig("chat", "supervise", "codex"), agent)
        binding = IssueBinding(42, worklog, "discord", "thread-1")
        channel = ChannelRef("discord", "thread-1")

        def send(message_id, text, user="user-1"):
            return service.handle(binding, InboundMessage(channel, message_id, user, text,
                                                          "2026-11-30T12:00:00Z"))

        from ai_evo_skills.conversation_help import COMMAND_HELP
        typo = send("typo-progress", discord_command_text("!pregress"))[0]
        self.assertEqual("error", typo.kind)
        self.assertIn("Did you mean /progress?", typo.text)
        self.assertIn("!progress?", render_parts(typo)[0][0])
        self.store.set_language(channel, "it")
        self.assertIn("Intendevi /progress?",
                      send("typo-progress-it", discord_command_text("!pregress"))[0].text)
        self.store.set_language(channel, "en")
        self.assertFalse(agent.calls)
        before = self.store.snapshot()
        for name in COMMAND_HELP:
            with self.subTest(help=name):
                command = parse_command(f"/{name} --help")
                self.assertEqual("command-help", command.name)
                self.assertEqual(name, command.argument)
                with patch.object(service, "contexts") as contexts:
                    contexts.bound_issue.side_effect = AssertionError("Help must not resolve context")
                    contexts.evidence.side_effect = AssertionError("Help must not probe context")
                    reply = send(f"help-{name}", discord_command_text(f"!{name} --help"))[0]
                self.assertEqual("command_result", reply.kind)
                self.assertIn(f"!{name}", reply.text)
        self.assertFalse(agent.calls)
        self.assertEqual(before, self.store.snapshot())
        reply = send("help-run-profile", "/run supervised-draft-prs --help")[0]
        self.assertIn("supervised-local", reply.text)
        self.assertIn("supervised-branch-only", reply.text)
        self.assertEqual("command-help", parse_command("/autopilot enable --help").name)
        status_reply = send("msg-0", "/status")[0]
        self.assertIn("Core AI: codex; catalog AI: codex", status_reply.text)
        self.assertIn({"label": "Codex ✓", "command": "!switch-ai-catalog codex"}, status_reply.actions)
        idle_status = send("msg-0-workflow", "/status")[0].text
        self.assertIn("- 🔵 Conversation: Owner channel: discord; active turn: no", idle_status)
        self.assertIn("- ⚪ Workflow: no recorded activity", idle_status)
        help_reply = send("msg-help", "/help")[0]
        help_text = help_reply.text
        self.assertGreaterEqual(len(render_parts(help_reply)), 1)
        self.assertIn("`!language en|it` — Set this conversation's language", help_text)
        self.assertIn("`!run [supervised-local|supervised-branch-only|supervised-draft-prs]` — Without a profile, shows the available modes", help_text)
        self.assertIn("`!rebase-branch` — Resume", help_text)
        self.assertIn("`!resume` — Resume", help_text)
        self.assertIn("`!progress` — Show the run", help_text)
        self.assertIn("`!progressbar` — Estimate completed stations", help_text)
        self.assertIn("`!queue` — Show waiting Discord messages", help_text)
        self.assertNotIn("`!switch-ai-core", help_text)
        self.assertIn("`!switch-ai-catalog [codex|claude]`", help_text)
        self.assertNotIn("!new-issue", help_text)
        from ai_evo_skills.conversation_help import ISSUE_COMMAND_ORDER
        self.assertEqual(set(COMMAND_HELP) - {"issues", "overview", "usage", "toolbar", "new-issue", "issue", "import-issue", "switch-ai", "switch-ai-core"},
                         set(ISSUE_COMMAND_ORDER))
        for name in ISSUE_COMMAND_ORDER:
            self.assertEqual(1, len(re.findall(rf"`!{name}(?:`| )", help_text)))
        self.assertEqual("Lingua impostata su it per questa conversazione.",
                         send("msg-language", "/language it")[0].text)
        italian_help = send("msg-help-it", "/help")[0].text
        self.assertIn("Comandi della issue:", italian_help)
        self.assertIn("`!queue` — Mostra messaggi Discord in attesa", italian_help)
        self.assertIn("`!progress` — Mostra run", italian_help)
        self.assertIn("`!progressbar` — Stima le stazioni", italian_help)
        italian_status = send("msg-status-it", "/status")[0].text
        self.assertIn("IA core: codex; IA catalogo: codex", italian_status)
        self.assertIn("lingua: italiano (it)", italian_status)
        self.assertEqual("Usa /language en oppure /language it.",
                         send("msg-language-invalid", "/language fr")[0].text)
        self.assertEqual("Risposta sulla issue.", send("msg-chat-it", "Come siamo messi?")[0].text)
        self.assertEqual("Language set to en for this conversation.",
                         send("msg-language-en", "/language en")[0].text)
        english_status = send("msg-status-en", "/status")[0].text
        self.assertIn("Owner channel: discord", english_status)
        self.assertIn("language: English (en)", english_status)
        self.assertEqual("Reply about the issue.", send("msg-1", "How is it going?")[0].text)
        self.assertEqual("Reply about the issue.", send("msg-1", "How is it going?")[0].text)
        calls_before_run_menu = len(agent.calls)
        run_menu = send("msg-2", "/run")[0]
        self.assertEqual("command_result", run_menu.kind)
        self.assertIn("Choose the implementation mode", run_menu.text)
        self.assertEqual(["!run supervised-local", "!run supervised-branch-only",
                          "!run supervised-draft-prs"],
                         [action["command"] for action in run_menu.actions])
        self.assertEqual(calls_before_run_menu, len(agent.calls))
        self.assertEqual("Work completed.", send("msg-2-choice", discord_command_text(
            run_menu.actions[0]["command"]))[0].text)
        self.assertEqual("Work completed.", send("msg-3", "/run supervised-draft-prs")[0].text)
        self.assertEqual("Work completed.", send("msg-4", "/run supervised-branch-only")[0].text)
        self.assertEqual("supervised-branch-only", agent.calls[-1][1]["profile"])
        agent.forced_status = "completed-draft-prs"
        self.assertIn("supervisor status does not match the requested profile",
                      send("msg-5", "/run supervised-branch-only")[0].text)
        agent.forced_status = "completed-branch-only"
        self.assertIn("supervisor status does not match the requested profile",
                      send("msg-6", "/run supervised-draft-prs")[0].text)
        self.assertEqual([True, True, False, False, False, False, False],
                         [call[2] for call in agent.calls])
        agent.forced_status = "handoff-required"
        agent.forced_missing_inputs = ["publication_authorized"]
        handoff = send("msg-7", "/run supervised-branch-only")[0]
        self.assertEqual("input_request", handoff.kind)
        self.assertTrue(render_parts(handoff)[0][0].startswith("🟣"))
        self.assertEqual("Work completed.", handoff.text)
        agent.forced_status = "completed-branch-only"
        self.assertIn("supervisor status does not match the requested profile",
                      send("msg-8", "/run supervised-branch-only")[0].text)
        self.assertIn("No branch rebase is awaiting authorization", send("msg-rebase-early", "/rebase-branch")[0].text)

        run_dir = worklog / "supervisor/runs/run-001"
        run_dir.mkdir(parents=True)
        (worklog / "supervisor/state.json").write_text(json.dumps({
            "issue": 42, "status": "released", "current_assignment": "run-001",
            "profile": "supervised-branch-only"}))
        (run_dir / "run.json").write_text(json.dumps({"status": "released", "events": 1}))
        event_path = run_dir / "001-event.json"
        event_path.write_text(json.dumps({"sequence": 1, "event": {
            "type": "handoff", "reason": "Trunk advanced; rebase required.",
            "report": {"issue": 42, "status": "stack-rebase-required",
                       "missing_inputs": ["publication_authorized"]}}}))
        status = send("msg-status-rebase", "/status")[0].text
        self.assertIn("Trunk advanced; rebase required.", status)
        self.assertIn("/rebase-branch", status)
        agent.forced_status = "handoff-required"
        self.assertEqual("input_request", send("msg-rebase", "/rebase-branch")[0].kind)
        self.assertEqual("rebase-branch", agent.calls[-1][1]["requested_action"])
        self.assertEqual({"publication_authorized": "true"},
                         json.loads(agent.calls[-1][1]["input_overrides"]))
        self.assertEqual("supervised-branch-only", agent.calls[-1][1]["profile"])
        event_path.write_text(json.dumps({"sequence": 1, "event": {
            "type": "handoff", "reason": "Another publication is blocked.",
            "report": {"issue": 42, "status": "branch-publish-required",
                       "missing_inputs": ["publication_authorized"]}}}))
        calls = len(agent.calls)
        self.assertIn("No branch rebase is awaiting authorization", send("msg-rebase-wrong", "/rebase-branch")[0].text)
        self.assertEqual(calls, len(agent.calls))
        event_path.write_text(json.dumps({"sequence": 1, "event": {
            "type": "waiting", "reason": "Branch republished; review remains."}}))
        waiting = send("msg-status-waiting", "/status")[0].text
        self.assertIn("Branch republished; review remains.", waiting)
        self.assertIn("/run supervised-branch-only", waiting)
        self.assertIn("No branch rebase is awaiting authorization", send("msg-rebase-repeat", "/rebase-branch")[0].text)
        self.assertIsNone(self.store.snapshot()["active_work"])

    def test_identity_ciphertext_roundtrip_and_tamper_rejection(self) -> None:
        directory = self.root / "conversations"
        directory.mkdir(mode=0o700)
        path = directory / "identities.json"
        path.write_text(json.dumps({"schema_version": 1, "identities": []}))
        path.chmod(0o600)
        encrypted = encrypt_identities(path, "secret-passphrase")
        path.unlink()
        self.assertEqual(path, decrypt_identities(encrypted, "secret-passphrase"))
        self.assertEqual((), IdentityDirectory.load(path).developers)
        path.unlink()
        value = json.loads(encrypted.read_text())
        value["ciphertext"] = value["ciphertext"][:-4] + "AAAA"
        encrypted.write_text(json.dumps(value))
        with self.assertRaises(ConversationError):
            decrypt_identities(encrypted, "secret-passphrase")

    def test_discord_sink_fragments_and_reconciles_lost_receipt(self) -> None:
        class Client:
            def __init__(self):
                self.messages = {}
                self.posts = 0

            def find_message(self, thread, marker, after):
                return self.messages.get(marker)

            def send_message(self, thread, content):
                self.posts += 1
                marker = content.splitlines()[-1]
                self.messages[marker] = str(self.posts)
                return str(self.posts)

        message = OutboundMessage(ChannelRef("discord", "12345678901234567"), "assistant_response",
                                  "Una risposta lunga. " * 300, "turn-1", "reply-1")
        self.assertGreater(len(render_parts(message)), 1)
        client = Client()
        sink = DiscordConversationSink(client)
        first = sink.send(message)
        self.assertEqual(first, sink.send(message))
        self.assertEqual(len(first.message_ids), client.posts)

    def test_discord_sink_keeps_short_paragraphs_together(self) -> None:
        cards = [f"**S{number}** " + "dettaglio " * 24 for number in range(1, 16)]
        message = OutboundMessage(ChannelRef("discord", "12345678901234567"), "command_result",
                                  "\n\n".join(cards), "turn-2", "reply-2")
        parts = render_parts(message)
        self.assertGreater(len(parts), 1)
        for card in cards:
            self.assertTrue(any(card.strip() in content for content, _ in parts), card[:10])

    def test_discord_reconciliation_ignores_user_spoofed_marker(self) -> None:
        client = DiscordRestClient("test-token")
        thread = "33333333333333333"
        bot = "66666666666666666"
        marker = "[ai-evo:conversation:marker:1/1]"
        user_message = {"id": "44444444444444444", "content": marker,
                        "author": {"id": "55555555555555555"}}
        bot_message = {"id": "44444444444444445", "content": marker,
                       "author": {"id": bot}}
        with patch.object(client, "_request", return_value=[user_message]):
            self.assertIsNone(client.find_message(thread, marker, None, expected_author_id=bot))
        with patch.object(client, "_request", return_value=[user_message, bot_message]):
            self.assertEqual(bot_message["id"], client.find_message(
                thread, marker, None, expected_author_id=bot))

    def test_discord_normalizer_ignores_bot_and_parent_channel(self) -> None:
        raw = {"guild_id": "11111111111111111", "channel_id": "33333333333333333",
               "id": "44444444444444444", "author": {"id": "55555555555555555", "bot": False},
               "content": "ciao", "timestamp": "2026-11-30T12:00:00Z"}
        message = normalize_discord_message(raw, parent_id="22222222222222222",
                                            guild_id="11111111111111111", bot_user_id="66666666666666666")
        self.assertEqual("ciao", message.text)
        self.assertEqual("/language it", normalize_discord_message(
            {**raw, "content": "!language it"}, parent_id="22222222222222222",
            guild_id="11111111111111111", bot_user_id="66666666666666666").text)
        self.assertEqual("/status", normalize_discord_message(
            {**raw, "content": "/status"}, parent_id="22222222222222222",
            guild_id="11111111111111111", bot_user_id="66666666666666666").text)
        self.assertEqual("/status", discord_command_text("! status"))
        self.assertEqual("/rebase-branch", normalize_discord_message(
            {**raw, "content": "!rebase-branch"}, parent_id="22222222222222222",
            guild_id="11111111111111111", bot_user_id="66666666666666666").text)
        self.assertEqual("!ordinary text", normalize_discord_message(
            {**raw, "content": "!ordinary text"}, parent_id="22222222222222222",
            guild_id="11111111111111111", bot_user_id="66666666666666666").text)
        help_message = OutboundMessage(message.channel, "command_result",
                                       "Commands: /help, /language en|it, /run supervised-local.",
                                       "help-1", "help-1")
        self.assertIn("!help, !language en|it, !run supervised-local", render_parts(help_message)[0][0])
        self.assertEqual("/new-issue", normalize_discord_message(
            {**raw, "channel_id": "22222222222222222", "content": "!new-issue"},
            parent_id="22222222222222222", guild_id="11111111111111111",
            bot_user_id="66666666666666666", allow_parent=True).text)
        self.assertIsNone(normalize_discord_message({**raw, "channel_id": "22222222222222222"},
                                                    parent_id="22222222222222222",
                                                    guild_id="11111111111111111", bot_user_id="66666666666666666"))

    def test_discord_pin_notification_is_ignored_but_reply_is_processed(self) -> None:
        raw = {"guild_id": "11111111111111111", "channel_id": "33333333333333333",
               "id": "44444444444444444", "author": {"id": "55555555555555555", "bot": False},
               "content": "", "timestamp": "2026-11-30T12:00:00Z"}
        options = {"parent_id": "22222222222222222", "guild_id": raw["guild_id"],
                   "bot_user_id": "66666666666666666"}

        self.assertIsNone(normalize_discord_message({**raw, "type": 6}, **options))
        self.assertIsNone(normalize_discord_message({**raw, "type": 21}, **options))
        reply = normalize_discord_message({**raw, "type": 19, "content": "!status"}, **options)
        self.assertEqual("/status", reply.text)

    def test_remote_effect_confirmation_is_single_use_and_scoped(self) -> None:
        (self.root / "issue-42" / "issue-metadata.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "repository": "owner/repo", "assignees": ["alice-gh"]}))
        gate = RemoteEffectGate(self.root.parent, self.root, 42)
        target = "owner/repo:refs/heads/fix"
        version = "a" * 64
        with patch("ai_evo_skills.remote_effects.require_operation", side_effect=AutopilotDenied("disabled")):
            with self.assertRaisesRegex(ConversationError, "coordinates"):
                gate.request("attempt-01", "pr_create", "owner/repo:pr/51", version, now=NOW)
            with self.assertRaisesRegex(ConversationError, "another repository"):
                gate.request("attempt-01", "push_branch", "other/repo:refs/heads/fix", version, now=NOW)
            gate._check("attempt-01", "push_branch",
                        "owner/repo:refs/heads/php8/feature/18.17_#12553_example/00_layer", version)
            gate._check("attempt-01", "pr_create",
                        "owner/repo:pr/head/php8/feature/18.17_#12553_example/00_layer/base/main", "b" * 64)
            request = gate.request("attempt-01", "push_branch", target, version, now=NOW)
            self.assertEqual("pending", request["status"])
            self.assertTrue(explicit_remote_confirmation(
                "Autorizzo il push per issue #42, tentativo attempt-01", request))
            self.assertFalse(explicit_remote_confirmation("sì, va bene", request))
            self.assertFalse(explicit_remote_confirmation(
                "Non autorizzo il push per issue #42, attempt-01", request))
            self.assertTrue(explicit_remote_confirmation(
                "Autorizzo aggiornamento PR per issue #42, attempt-01",
                {**request, "effect": "pr_update"}))
            self.assertTrue(explicit_remote_confirmation(
                "Autorizzo la creazione della PR per issue #42, attempt-01",
                {**request, "effect": "pr_create"}))
            self.assertTrue(explicit_remote_confirmation(
                "Autorizzo la conversione in draft della PR per issue #42, attempt-01",
                {**request, "effect": "pr_draft"}))
            approved = gate.approve(request["request_id"], "alice", now=NOW + timedelta(minutes=1))
            self.assertEqual("alice", approved["approved_by"])
            self.assertEqual(request["request_id"], gate.request(
                "attempt-01", "push_branch", target, version, now=NOW + timedelta(minutes=1))["request_id"])
            with self.assertRaises(ConversationError):
                gate.consume(request["request_id"], "attempt-01", "push_branch",
                             target, "b" * 64, now=NOW + timedelta(minutes=2))
            gate.consume(request["request_id"], "attempt-01", "push_branch",
                         target, version, now=NOW + timedelta(minutes=2))
            self.assertEqual("consumed", gate.status()["status"])
            with self.assertRaisesRegex(ConversationError, "uncertain"):
                gate.request("attempt-01", "pr_create", "owner/repo:pr/head/fix/base/main",
                             "c" * 64, now=NOW + timedelta(minutes=3))
            with self.assertRaises(ConversationError):
                gate.consume(request["request_id"], "attempt-01", "push_branch",
                             target, version, now=NOW + timedelta(minutes=3))
            self.assertEqual("completed", gate.complete(
                request["request_id"], "attempt-01", "push_branch", target, version)["status"])
            with self.assertRaisesRegex(ConversationError, "already completed"):
                gate.request("attempt-01", "push_branch", target, version,
                             now=NOW + timedelta(minutes=4))
            next_request = gate.request(
                "attempt-01", "pr_create", "owner/repo:pr/head/fix/base/main",
                "c" * 64, now=NOW + timedelta(minutes=4))
            self.assertEqual("pending", next_request["status"])
            self.assertEqual("revoked", gate.revoke(next_request["request_id"], "alice")["status"])
            with self.assertRaises(ConversationError):
                gate.approve(next_request["request_id"], "alice")
            self.assertNotEqual(next_request["request_id"], gate.request(
                "attempt-01", "pr_create", "owner/repo:pr/head/fix/base/main",
                "c" * 64, now=NOW + timedelta(minutes=5))["request_id"])

    def test_creation_requires_distinct_text_and_remote_approval_and_never_replays_write(self) -> None:
        directory = self.root / "conversations"
        directory.mkdir(mode=0o700)
        identities = directory / "identities.json"
        identities.write_text(json.dumps({"schema_version": 1, "identities": [{
            "developer_id": "alice", "display_name": "Alice", "github_login": "alice-gh",
            "git_emails": [], "git_names": [], "external_accounts": [
                {"adapter": "discord", "external_user_id": "user-1"}],
            "role": "developer", "enabled": True, "can_create_issue": True,
            "repository_allowlist": ["owner/repo"]}]}))
        identities.chmod(0o600)
        config = ConversationConfig("chat", "supervise", "codex", creation_step_command="design-step",
                                    creation_command="create-issue", creation_repository="owner/repo",
                                    project_chat_command="project-chat", project_repository="owner/repo",
                                    project_thread_id="12345678901234567")
        base = {"schema_version": 1, "facts": [], "title": "Fix parser", "body": "Details",
                "assignees": ["alice-gh"]}
        class FakeAgent:
            def __init__(self):
                self.steps = [
                    {"schema_version": 1, "status": "draft-review", "response": "Approve text?",
                     "draft_context": {**base, "stage": "draft-review", "text_approved": False},
                     "approved_draft": None},
                    {"schema_version": 1, "status": "creation-approval", "response": "Create remotely?",
                     "draft_context": {**base, "stage": "creation-approval", "text_approved": True},
                     "approved_draft": None},
                    {"schema_version": 1, "status": "ready", "response": "Creating",
                     "draft_context": {**base, "stage": "ready", "text_approved": True},
                     "approved_draft": {"schema_version": 1, "title": "Fix parser", "body": "Details",
                                        "assignees": ["alice-gh"], "creation_authorized": True}},
                ]
                self.writes = 0
                self.adapters = []
            def run(self, _turn, command, _adapter, inputs, _artifacts, *, read_only=False):
                self.adapters.append(_adapter)
                if command == "design-step":
                    self.assert_read_only(read_only)
                    return self.steps.pop(0)
                self.writes += 1
                self.assert_read_only(not read_only)
                self.draft = json.loads(inputs["issue_draft"])
                return {"schema_version": 1, "number": 51,
                        "url": "https://github.com/owner/repo/issues/51",
                        "title": "Fix parser", "body": "Details"}
            @staticmethod
            def assert_read_only(value):
                if not value:
                    raise AssertionError("wrong command policy")
        fake = FakeAgent()
        service = IssueCreationService(self.root, identities, config, fake)
        channel = ChannelRef("discord", "12345678901234567", "guild", "12345678901234567")
        from ai_evo_skills.conversation_store import set_project_ai_selection
        set_project_ai_selection(self.root, "claude", kind="catalog")
        def message(number, content):
            return InboundMessage(channel, str(number), "user-1", content, "2026-11-30T12:00:00Z")
        with patch.object(service.agent, "run", side_effect=AssertionError("Help must not invoke AI")):
            self.assertIn("!new-issue", service.handle(message(0, "/new-issue --help"))[0].text)
        self.assertIn("Approve", service.handle(message(1, "/new-issue fix parser"))[0].text)
        proposed_approval = fake.steps[0]
        with self.assertRaisesRegex(ConversationError, "not explicitly approved"):
            service.handle(message(2, "sì"))
        fake.steps.insert(0, proposed_approval)
        self.assertIn("Create", service.handle(message(2, "Approvo il testo della bozza"))[0].text)
        self.assertIn("issues/51", service.handle(message(3, "Autorizzo la creazione della issue"))[0].text)
        self.assertEqual(1, fake.writes)
        self.assertEqual(["claude"] * 5, fake.adapters)
        unknown = InboundMessage(channel, "4", "unknown", "/new-issue", "2026-11-30T12:00:00Z")
        self.assertIn("not authorized", service.handle(unknown)[0].text)
        self.assertEqual([], service.handle(InboundMessage(
            channel, "5", "unknown", "messaggio ordinario", "2026-11-30T12:00:00Z")))
        self.assertIn("issues/51", service.handle(message(3, "Autorizzo la creazione della issue"))[0].text)
        self.assertEqual(1, fake.writes)

    def test_implementation_plan_effect_is_scoped_and_requires_explicit_confirmation(self) -> None:
        (self.root / "issue-42" / "issue-metadata.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "repository": "owner/repo", "assignees": ["alice-gh"]}))
        gate = RemoteEffectGate(self.root.parent, self.root, 42)
        version = "a" * 64
        target = "owner/repo:issue/42/implementation-plan"
        with patch("ai_evo_skills.remote_effects.require_operation", return_value=None) as delegation:
            with self.assertRaisesRegex(ConversationError, "another issue"):
                gate.request("attempt-01", "issue_implementation_plan",
                             "owner/repo:issue/43/implementation-plan", version)
            with self.assertRaisesRegex(ConversationError, "coordinates"):
                gate.request("attempt-01", "issue_implementation_plan",
                             "owner/repo:issue/42/body", version)
            request = gate.request("attempt-01", "issue_implementation_plan", target, version)
        delegation.assert_not_called()
        self.assertEqual("pending", request["status"])
        self.assertTrue(explicit_remote_confirmation(
            "Autorizzo la pubblicazione del piano di implementazione per issue #42 attempt-01", request))
        self.assertFalse(explicit_remote_confirmation("Autorizzo issue #42 attempt-01", request))

    def test_autopilot_push_still_has_single_use_resource_guard(self) -> None:
        (self.root / "issue-42" / "issue-metadata.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "repository": "owner/repo", "assignees": ["alice-gh"]}))
        gate = RemoteEffectGate(self.root.parent, self.root, 42)
        target = "owner/repo:refs/heads/fix"
        version = "a" * 64
        with patch("ai_evo_skills.remote_effects.require_operation", return_value=None):
            requested = gate.request("attempt-01", "push_branch", target, version)
            self.assertEqual("autopilot", requested["status"])
            self.assertEqual("autopilot", requested["request_id"])
            self.assertEqual("autopilot", gate.authorize(
                "autopilot", "attempt-01", "push_branch", target, version)["source"])
            with self.assertRaisesRegex(ConversationError, "uncertain"):
                gate.request("attempt-01", "push_branch", "owner/repo:refs/heads/another", "b" * 64)
            gate.complete("autopilot", "attempt-01", "push_branch", target, version)
            with self.assertRaisesRegex(ConversationError, "already completed"):
                gate.request("attempt-01", "push_branch", target, version)

    def test_autopilot_pr_rechecks_delegation_and_resource_version(self) -> None:
        (self.root / "issue-42" / "issue-metadata.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "repository": "owner/repo", "assignees": ["alice-gh"]}))
        gate = RemoteEffectGate(self.root.parent, self.root, 42)
        target = "owner/repo:pr/head/fix/base/main"
        version = "a" * 64
        with patch("ai_evo_skills.remote_effects.require_operation", return_value=None) as check:
            requested = gate.request("attempt-01", "pr_create", target, version)
            self.assertEqual("autopilot", requested["status"])
            with self.assertRaisesRegex(ConversationError, "does not match"):
                gate.authorize("autopilot", "attempt-01", "pr_create", target, "b" * 64)
            check.side_effect = AutopilotDenied("disabled")
            with self.assertRaisesRegex(ConversationError, "disabled"):
                gate.authorize("autopilot", "attempt-01", "pr_create", target, version)
            check.side_effect = None
            self.assertEqual("autopilot", gate.authorize(
                "autopilot", "attempt-01", "pr_create", target, version)["source"])
            gate.complete("autopilot", "attempt-01", "pr_create", target, version)

    def test_remote_effect_rejects_stale_attempt_even_with_stale_autopilot_record(self) -> None:
        (self.root / "issue-42" / "issue-metadata.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "repository": "owner/repo", "assignees": ["alice-gh"]}))
        (self.root / "issue-42" / "attempt-02").mkdir()
        gate = RemoteEffectGate(self.root.parent, self.root, 42)
        with self.assertRaisesRegex(ConversationError, "another attempt"):
            gate.request("attempt-01", "push_branch", "owner/repo:refs/heads/fix", "a" * 64)
    def test_lifecycle_stops_only_its_recorded_process(self) -> None:
        lifecycle = ConversationLifecycle(self.root)
        self.assertEqual("stopped", lifecycle.status()["status"])
        started = lifecycle.start((sys.executable, "-c", "import time; time.sleep(30)"), self.root)
        self.assertEqual("running", started["status"])
        self.assertEqual("stopped", lifecycle.stop()["status"])
        self.assertEqual("stopped", lifecycle.status()["status"])

    def test_restart_refuses_to_stop_bridge_with_active_issue_turn(self) -> None:
        lifecycle = ConversationLifecycle(self.root)
        started = lifecycle.start((sys.executable, "-c", "import time; time.sleep(30)"), self.root)
        self.store.initialize_owner("discord")
        self.store.start_work("discord", "alice", "turn-1")
        try:
            busy = lifecycle.stop(refuse_active=True)
            self.assertEqual({"status": "busy", "pid": started["pid"],
                              "recovery_issues": [42]}, busy)
            self.assertEqual("running", lifecycle.status()["status"])
        finally:
            self.store.finish_work("turn-1")
            lifecycle.stop()

    def test_stop_signals_only_verified_issue_owner_process(self) -> None:
        worklog = self.root / "issue-42"
        (worklog / "issue-metadata.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "repository": "owner/repo", "assignees": ["alice-gh"]}))
        directory = self.root / "conversations"
        directory.mkdir(mode=0o700)
        identities = directory / "identities.json"
        identities.write_text(json.dumps({"schema_version": 1, "identities": [{
            "developer_id": "alice", "display_name": "Alice", "github_login": "alice-gh",
            "git_emails": [], "git_names": [], "external_accounts": [
                {"adapter": "discord", "external_user_id": "user-1"}],
            "role": "developer", "enabled": True, "can_create_issue": False,
            "repository_allowlist": ["owner/repo"]}]}))
        identities.chmod(0o600)
        service = ConversationService(self.root, identities,
                                      ConversationConfig("chat", "supervise", "codex"), object())
        binding = IssueBinding(42, worklog, "discord", "thread-1")
        message = InboundMessage(ChannelRef("discord", "thread-1"), "stop-1", "user-1", "/stop",
                                 "2026-11-30T12:00:00Z")
        self.store.initialize_owner("discord")
        self.store.start_work("discord", "alice", "turn-1")
        approval = RemoteEffectGate(self.root.parent, self.root, 42).request(
            "attempt-01", "pr_create", "owner/repo:pr/head/fix/base/main", "a" * 64)
        self.assertEqual("pending", approval["status"])
        process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"],
                                   start_new_session=True)
        try:
            self.store.attach_process("turn-1", process.pid, int(_birth(process.pid)))
            self.assertEqual("cancellation-requested", service.signal_stop(binding, message))
            self.assertEqual("revoked", RemoteEffectGate(
                self.root.parent, self.root, 42).status()["status"])
            process.wait(timeout=5)
            self.assertIsNotNone(self.store.cancel_request())
            self.assertIn(42, ConversationLifecycle(self.root).status()["recovery_issues"])
            with self.assertRaisesRegex(ConversationError, "process tree completion cannot be proven"):
                service.recover_issue(42)
            self.assertEqual("interrupted", service.recover_issue(
                42, process_tree_verified_dead=True)["status"])
            self.assertIsNone(self.store.snapshot()["active_work"])
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()

    def test_dead_turn_recovers_after_older_supervisor_was_interrupted(self) -> None:
        service = ConversationService(
            self.root, self.root / "identities.json",
            ConversationConfig("chat", "supervise", "codex", "scripts/fake-supervisor"), object())
        self.store.initialize_owner("discord")
        self.store.start_work("discord", "alice", "later-turn")
        self.store.attach_supervisor_owner("later-turn", "conversation:discord:alice:later-turn")
        self.store.attach_process("later-turn", 999999999, 1)
        self.store.mark_execution_finished("later-turn", 1)
        with patch("ai_evo_skills.conversation_service.ProjectSupervisorControl") as control:
            control.return_value.inspect.return_value = {
                "status": "interrupted", "assignment_id": "run-001",
                "owner": "conversation:discord:alice:earlier-turn", "turn_id": "earlier-turn"}
            self.assertEqual("interrupted", service.recover_issue(42)["status"])
            control.return_value.interrupt_owned.assert_not_called()
        self.assertIsNone(self.store.snapshot()["active_work"])

    def test_dead_turn_cannot_recover_another_active_supervisor(self) -> None:
        service = ConversationService(
            self.root, self.root / "identities.json",
            ConversationConfig("chat", "supervise", "codex", "scripts/fake-supervisor"), object())
        self.store.initialize_owner("discord")
        self.store.start_work("discord", "alice", "later-turn")
        self.store.attach_supervisor_owner("later-turn", "conversation:discord:alice:later-turn")
        self.store.attach_process("later-turn", 999999999, 1)
        self.store.mark_execution_finished("later-turn", 1)
        with patch("ai_evo_skills.conversation_service.ProjectSupervisorControl") as control:
            control.return_value.inspect.return_value = {
                "status": "active", "assignment_id": "run-002",
                "owner": "conversation:discord:bob:other-turn", "turn_id": "other-turn"}
            with self.assertRaisesRegex(ConversationError, "another supervisor owns"):
                service.recover_issue(42)
            control.return_value.interrupt_owned.assert_not_called()
        self.assertIsNotNone(self.store.snapshot()["active_work"])

    def test_dead_turn_can_recover_legacy_actor_owner_only_for_resume(self) -> None:
        service = ConversationService(
            self.root, self.root / "identities.json",
            ConversationConfig("chat", "supervise", "codex", "scripts/fake-supervisor"), object())
        self.store.initialize_owner("discord")
        self.store.start_work("discord", "alice", "old-turn")
        self.store.attach_supervisor_owner("old-turn", "conversation:discord:alice:old-turn")
        self.store.attach_process("old-turn", 999999999, 1)
        self.store.mark_execution_finished("old-turn", 124)
        with patch("ai_evo_skills.conversation_service.ProjectSupervisorControl") as control:
            control.return_value.inspect.return_value = {
                "status": "active", "assignment_id": "run-002", "owner": "alice", "turn_id": "old-turn"}
            with self.assertRaisesRegex(ConversationError, "another supervisor owns"):
                service.recover_issue(42)
            self.assertEqual("interrupted", service.recover_issue(42, allow_actor_owner=True)["status"])
            control.return_value.interrupt_owned.assert_called_once_with(42, "run-002", "alice", "old-turn")
        self.assertIsNone(self.store.snapshot()["active_work"])

    def test_resume_reconciles_finished_turn_before_ordinary_reentry(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import Mock

        service = ConversationService(self.root, self.root / "identities.json",
                                      ConversationConfig("chat", "supervise", "codex"), Mock())
        self.store.initialize_owner("discord")
        self.store.start_work("discord", "alice", "old-turn")
        self.store.attach_process("old-turn", 999999999, 1)
        self.store.mark_execution_finished("old-turn", 124)
        with patch("ai_evo_skills.conversation_service._supervisor_status", return_value=("active", "")):
            hint = service._status_recovery_hint(self.store, self.store.snapshot(),
                InboundMessage(ChannelRef("discord", "thread"), "status", "alice", "/status", NOW.isoformat()),
                is_assignee=True)
        self.assertIn("/resume", hint)
        binding = IssueBinding(42, self.root / "issue-42", "discord", "thread")
        message = InboundMessage(ChannelRef("discord", "thread"), "resume", "alice",
                                 "/resume", NOW.isoformat())
        identities = Mock()
        identities.assignee.return_value = True
        with patch.object(service, "recover_issue", side_effect=lambda *a, **k: self.store.finish_work("old-turn")) as recover, \
             patch.object(service, "_resumable_supervisor_profile", return_value="supervised-draft-prs"), \
             patch.object(service, "_ordinary_reentry_after_interruption", return_value=True), \
             patch.object(service, "_supervise", return_value="continued") as supervise:
            self.assertEqual("continued", service._handle_authorized(
                self.store, binding, message, {"repository": "owner/repo"}, identities,
                SimpleNamespace(developer_id="alice")))
        recover.assert_called_once_with(42, allow_actor_owner=True)
        self.assertIsNone(supervise.call_args.kwargs["requested_action"])

    def test_bridge_can_start_for_finished_turn_waiting_for_resume(self) -> None:
        lifecycle = ConversationLifecycle(self.root)
        self.store.initialize_owner("discord")
        self.store.start_work("discord", "alice", "old-turn")
        self.store.attach_process("old-turn", 999999999, 1)
        self.assertFalse(lifecycle._deferred_resume_allowed(42))
        self.store.mark_execution_finished("old-turn", 124)
        self.assertTrue(lifecycle._deferred_resume_allowed(42))

    def test_ordinary_reentry_requires_mapped_interrupted_recipe(self) -> None:
        from types import SimpleNamespace

        service = ConversationService(self.root, self.root / "identities.json",
                                      ConversationConfig("chat", "supervise", "codex"), object(),
                                      contexts=SimpleNamespace(project=self.root))
        supervisor = self.root / "issue-42/supervisor"
        run = supervisor / "runs/run-020"
        run.mkdir(parents=True)
        (supervisor / "state.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "status": "interrupted", "current_assignment": "run-020"}))
        event = run / "001-event.json"
        event.write_text(json.dumps({"schema_version": 1, "sequence": 1, "event": {
            "type": "decision", "recipe": "project-correction-recipe"}}))
        with patch("ai_evo_skills.conversation_service.project_handoff_skill",
                   return_value=("recipe", "project-correction-recipe")):
            self.assertTrue(service._ordinary_reentry_after_interruption(self.store))
            event.write_text(json.dumps({"schema_version": 1, "sequence": 1, "event": {
                "type": "decision", "recipe": "other-recipe"}}))
            self.assertFalse(service._ordinary_reentry_after_interruption(self.store))

    def test_supervisor_control_rejects_other_owner_and_verifies_interruption(self) -> None:
        project = self.root / "project"
        worklog = project / ".ai-evo-work"
        directory = worklog / "issue-42" / "supervisor"
        assignment_dir = directory / "runs" / "run-001"
        assignment_dir.mkdir(parents=True)
        assignment = {"schema_version": 1, "issue": 42, "assignment_id": "run-001",
                      "status": "active", "supervisor": "conversation:discord:alice:turn-1",
                      "owner": "conversation:discord:alice:turn-1", "profile": "supervised-draft-prs",
                      "turn_id": "turn-1"}
        state = {"schema_version": 1, "issue": 42, "current_assignment": "run-001",
                 "status": "active", "supervisor": assignment["supervisor"]}
        (directory / "state.json").write_text(json.dumps(state))
        (assignment_dir / "assignment.json").write_text(json.dumps(assignment))
        scripts = project / "scripts"
        scripts.mkdir()
        script = scripts / "fake-supervisor"
        script.write_text("""#!/usr/bin/env python3
import json
import sys
from pathlib import Path
base = Path.cwd() / '.ai-evo-work/issue-42/supervisor'
assignment_path = base / 'runs/run-001/assignment.json'
assignment = json.loads(assignment_path.read_text())
if sys.argv[1] == 'inspect':
    print(json.dumps({key: assignment[key] for key in
                      ('schema_version', 'issue', 'status', 'assignment_id', 'owner',
                       'supervisor', 'profile', 'turn_id')}))
elif sys.argv[1] == 'interrupt-owned':
    if (sys.argv[5] != assignment['assignment_id'] or sys.argv[7] != assignment['owner']
            or sys.argv[9] != assignment['turn_id']):
        raise SystemExit(1)
    assignment['status'] = 'interrupted'
    assignment_path.write_text(json.dumps(assignment))
    print(json.dumps({'schema_version': 1, 'issue': 42, 'status': 'interrupted',
                      'assignment_id': assignment['assignment_id'], 'owner': assignment['owner'],
                      'turn_id': assignment['turn_id'], 'interrupted_at': '2026-11-30T12:00:00Z'}))
""")
        script.chmod(0o700)
        control = ProjectSupervisorControl(project, worklog, "scripts/fake-supervisor")
        with self.assertRaises(ConversationError):
            control.interrupt_owned(42, "run-001", "other-owner", "turn-1")
        self.assertEqual("active", control.inspect(42)["status"])
        self.assertEqual("interrupted", control.interrupt_owned(
            42, "run-001", assignment["supervisor"], "turn-1")["status"])

    def test_supervisor_control_uses_catalog_link_with_external_worklog(self) -> None:
        project = self.root / "linked-project"
        catalog = self.root / "catalog"
        worklog = self.root / "shared-worklog"
        project.mkdir()
        (worklog / "issue-42").mkdir(parents=True)
        scripts = catalog / "scripts"
        scripts.mkdir(parents=True)
        script = scripts / "fake-supervisor"
        script.write_text("""#!/usr/bin/env python3
import json
print(json.dumps({'schema_version': 1, 'issue': 42, 'status': 'unassigned',
                  'assignment_id': None, 'owner': None, 'supervisor': None,
                  'profile': None, 'turn_id': None}))
""")
        script.chmod(0o700)
        (project / ".ai-evo-prj").symlink_to(catalog, target_is_directory=True)
        (project / ".ai-evo-work").symlink_to(worklog, target_is_directory=True)
        control = ProjectSupervisorControl(project, worklog, "scripts/fake-supervisor")
        self.assertIsNone(control.inspect(42))

    def test_followup_requires_explicit_request_and_is_idempotent(self) -> None:
        path = self.root / "OPEN-FOLLOWUPS.md"
        self.assertTrue(explicit_followup_request("Annota nel follow-up questa attività"))
        self.assertFalse(explicit_followup_request("Che cosa faresti dopo?"))
        self.assertTrue(record_followup(path, issue=42, actor="alice", source_event="discord:1:2",
                                        text="Annota nel follow-up un'altra issue sul parser"))
        self.assertFalse(record_followup(path, issue=42, actor="alice", source_event="discord:1:2",
                                         text="Annota nel follow-up un'altra issue sul parser"))
        self.assertIn("from issue #42", path.read_text())
        self.assertEqual(1, len(path.read_text().splitlines()))

    def test_catalog_runner_rejects_chat_command_without_read_only_policy(self) -> None:
        project = self.root / "project"
        project.mkdir()
        fake = project / "fake-cli"
        fake.write_text("""#!/usr/bin/env python3
import json
print(json.dumps({'application': {'mode': 'delegated', 'executor': 'codex',
    'output_contract': {'format': 'json-object', 'schema': {'type': 'object'}},
    'execution_policy': {'workspace': 'read-write', 'network': 'enabled'}}}))
""")
        fake.chmod(0o700)
        runner = CatalogAgentRunner(project, executable=(str(fake),))
        with self.assertRaisesRegex(ConversationError, "read-only"):
            runner.run("turn-1", "chat-command", "codex", {"issue": "42"},
                       project / "artifacts" / "turn-1", read_only=True)

    def test_catalog_runner_plans_and_executes_a_structured_turn(self) -> None:
        project = self.root / "project"
        project.mkdir()
        fake = project / "fake-cli"
        fake.write_text("""#!/usr/bin/env python3
import json
import os
import sys
if sys.argv[1:4] == ['runtime', 'command', 'plan']:
    assert '--input' not in sys.argv
    assert json.load(sys.stdin) == {'issue': '42'}
    print(json.dumps({'with': {'issue': '42'}, 'application': {'mode': 'delegated', 'executor': 'codex',
        'cli_arguments': [],
        'output_contract': {'format': 'json-object', 'schema': {'type': 'object'}},
        'execution_policy': {'workspace': 'read-only', 'network': 'disabled', 'capabilities': []}}}))
else:
    plan = json.load(sys.stdin)
    assert os.environ['AI_EVO_CATALOG_ADAPTER'] == 'claude'
    assert plan['application']['mode'] == 'delegated'
    assert plan['application']['cli_arguments'] == ['--model', 'gpt-fast', '-c', 'model_reasoning_effort="low"']
    assert plan['application']['conversation_presentation']['response_language'] == 'it'
    assert 'response_language' not in plan['with']
    assert plan['application']['conversation_presentation']['output_adapter'] == 'discord'
    assert 'output_adapter' not in plan['with']
    assert '--conversation-origin' in sys.argv
    print(json.dumps({'status': 'answered', 'response': 'ok'}))
""")
        fake.chmod(0o700)
        runner = CatalogAgentRunner(project, executable=(str(fake),))
        result = runner.run("turn-1", "chat-command", "codex", {"issue": "42", "response_language": "it",
                                                                  "output_adapter": "discord"},
                            project / "artifacts" / "turn-1", read_only=True,
                            model="gpt-fast", reasoning="low", catalog_adapter="claude")
        self.assertEqual("ok", result.value["response"])
        with self.assertRaisesRegex(ConversationError, "invalid conversation model"):
            runner.run("turn-2", "chat-command", "codex", {"issue": "42"},
                       project / "artifacts" / "turn-2", model="--unsafe")
        with self.assertRaisesRegex(ConversationError, "invalid conversation reasoning"):
            runner.run("turn-2", "chat-command", "codex", {"issue": "42"},
                       project / "artifacts" / "turn-2", reasoning="extreme")

    def test_catalog_runner_keeps_enforced_command_model_over_role_model(self) -> None:
        project = self.root / "project"
        project.mkdir()
        fake = project / "fake-cli"
        fake.write_text("""#!/usr/bin/env python3
import json, sys
if 'plan' in sys.argv:
    print(json.dumps({'with': {}, 'application': {'mode': 'delegated', 'executor': 'claude',
        'cli_arguments': ['--model', 'sonnet', '--effort', 'medium'],
        'output_contract': {'format': 'json-object', 'schema': {'type': 'object'}},
        'execution_policy': {'workspace': 'read-only', 'network': 'disabled', 'capabilities': []}}}))
else:
    plan = json.load(sys.stdin)
    assert plan['application']['cli_arguments'] == ['--model', 'sonnet', '--effort', 'medium']
    print(json.dumps({'status': 'answered', 'response': 'ok'}))
""")
        fake.chmod(0o700)
        runner = CatalogAgentRunner(project, executable=(str(fake),))
        result = runner.run("turn-1", "chat-command", "claude", {},
                            project / "artifacts" / "turn-1", model="opus", reasoning="high")
        self.assertEqual("ok", result.value["response"])

    def test_catalog_runner_applies_role_reasoning_to_claude_profile(self) -> None:
        project = self.root / "project"
        project.mkdir()
        fake = project / "fake-cli"
        fake.write_text("""#!/usr/bin/env python3
import json, sys
if 'plan' in sys.argv:
    print(json.dumps({'with': {}, 'application': {'mode': 'delegated', 'executor': 'claude',
        'cli_arguments': ['--effort', 'medium'],
        'profile': {'instructions': ['Use medium reasoning effort.'],
                    'delegated_cli_arguments': ['--effort', 'medium']},
        'output_contract': {'format': 'json-object', 'schema': {'type': 'object'}},
        'execution_policy': {'workspace': 'read-only', 'network': 'disabled', 'capabilities': []}}}))
else:
    plan = json.load(sys.stdin)
    assert plan['application']['cli_arguments'] == ['--effort', 'high']
    assert plan['application']['profile']['instructions'][0] == 'Use high reasoning effort.'
    assert plan['application']['profile']['delegated_cli_arguments'] == ['--effort', 'high']
    print(json.dumps({'status': 'answered', 'response': 'ok'}))
""")
        fake.chmod(0o700)
        runner = CatalogAgentRunner(project, executable=(str(fake),))
        result = runner.run("turn-1", "chat-command", "claude", {},
                            project / "artifacts" / "turn-1", reasoning="high")
        self.assertEqual("ok", result.value["response"])

    def test_catalog_runner_reports_verified_native_usage_exhaustion(self) -> None:
        project = self.root / "project"
        project.mkdir()
        fake = project / "fake-cli"
        fake.write_text("""#!/usr/bin/env python3
import json, pathlib, sys
if 'plan' in sys.argv:
    print(json.dumps({'with': {}, 'application': {'mode': 'delegated', 'executor': 'codex',
        'output_contract': {'format': 'json-object', 'schema': {'type': 'object'}},
        'execution_policy': {'workspace': 'read-only', 'network': 'disabled'}}}))
else:
    target = pathlib.Path(sys.argv[sys.argv.index('--artifacts-dir') + 1])
    target.mkdir()
    (target / 'native.stderr').write_text("You've hit your usage limit. Try again later.")
    sys.exit(1)
""")
        fake.chmod(0o700)
        notices = []
        runner = CatalogAgentRunner(project, executable=(str(fake),),
                                    on_usage_exhausted=lambda adapter, turn: notices.append((adapter, turn)))
        with self.assertRaisesRegex(ConversationError, "conversation command failed"):
            runner.run("turn-limited", "chat-command", "codex", {},
                       project / "artifacts" / "turn-limited", read_only=True)
        self.assertEqual([("codex", "turn-limited")], notices)
        with self.assertRaises(ConversationError):
            runner.run("turn-limited-again", "chat-command", "codex", {},
                       project / "artifacts" / "turn-limited-again", read_only=True)
        self.assertEqual(1, len(notices))
        runner._mark_usage_available("codex")
        with self.assertRaises(ConversationError):
            runner.run("turn-limited-after-reset", "chat-command", "codex", {},
                       project / "artifacts" / "turn-limited-after-reset", read_only=True)
        self.assertEqual(2, len(notices))

    def test_usage_detection_ignores_generic_failures_and_reads_recipe_steps(self) -> None:
        from ai_evo_skills.agent_runner import _usage_limit_in_artifacts

        artifacts = self.root / "recipe-artifacts"
        step = artifacts / "step-001"
        step.mkdir(parents=True)
        (step / "native.stderr").write_text("Connection timed out")
        self.assertFalse(_usage_limit_in_artifacts(artifacts))
        (step / "native.stderr").write_text("Credit balance is too low")
        self.assertTrue(_usage_limit_in_artifacts(artifacts))

    def test_discord_history_recovers_oldest_first_without_cursor(self) -> None:
        base = 12345678901234567

        class Rest(DiscordRestClient):
            def _request(self, method, path, payload=None, query=None):
                values = [{"id": str(base + n)} for n in range(102)]
                if "after" in query:
                    return [item for item in values if int(item["id"]) > int(query["after"])][:query["limit"]]
                if "before" in query:
                    values = [item for item in values if int(item["id"]) < int(query["before"])]
                return list(reversed(values[-query["limit"]:]))

        rest = Rest("fake-token")
        all_messages = rest.messages_after(str(base + 200), None, max_messages=102)
        self.assertEqual(102, len(all_messages))
        self.assertEqual(str(base), all_messages[0]["id"])
        self.assertEqual(str(base + 101), all_messages[-1]["id"])
        recent = rest.messages_after(str(base + 200), str(base + 99))
        self.assertEqual([str(base + 100), str(base + 101)], [item["id"] for item in recent])

    def test_issue_rate_limit_is_persistent_and_windowed(self) -> None:
        self.assertTrue(self.store.admit_request("alice", now=NOW, limit=2))
        fresh = IssueConversationStore(self.root, 42)
        self.assertTrue(fresh.admit_request("alice", now=NOW + timedelta(seconds=1), limit=2))
        self.assertFalse(fresh.admit_request("alice", now=NOW + timedelta(seconds=2), limit=2))
        self.assertTrue(fresh.admit_request("alice", now=NOW + timedelta(seconds=61), limit=2))

    def test_gateway_recovers_managed_thread_and_advances_cursor(self) -> None:
        parent, thread, guild = ("22222222222222222", "33333333333333333", "11111111111111111")
        discord_dir = self.root / "issue-42" / "discord"
        discord_dir.mkdir()
        published = {"schema_version": 1, "issue": 42, "thread": {
            "id": thread, "channel_id": parent, "name": "issue-42",
            "archived": False, "locked": False, "confirmed_at": "2026-11-30T12:00:00Z"}}
        (discord_dir / "state.json").write_text(json.dumps(published))
        raw = {"id": "44444444444444444", "author": {"id": "55555555555555555", "bot": False},
               "content": "/status", "timestamp": "2026-11-30T12:00:00Z"}
        later = {**raw, "id": "44444444444444445"}

        class Rest:
            def list_threads(self, channel):
                return [{"id": thread, "parent_id": parent, "archived": False, "locked": False}]

            def messages_after(self, channel, cursor, *, max_messages=1000):
                return [raw] if cursor is None else [later] if cursor == raw["id"] else []

            def get_thread(self, channel):
                return {"id": thread, "parent_id": parent, "archived": False, "locked": False}

        class Service:
            def __init__(self):
                self.messages = []
                self.queue_snapshots = []

            def handle(self, binding, message, *, queue_snapshot=None):
                self.messages.append(message.message_id)
                self.queue_snapshots.append(queue_snapshot)
                return []

        service = Service()
        bridge = DiscordGatewayBridge(self.root, parent, guild, Rest(), service)
        bridge.bot_user_id = "66666666666666666"
        bridge.queue.put_nowait({"channel_id": thread, "content": "!resume"})
        bridge.queue.put_nowait({"channel_id": "another-thread", "content": "other"})
        self.assertEqual({"total": 2, "issue": 1, "next": ["resume"]},
                         bridge.queue_snapshot(thread))
        bridge.queue.get_nowait()
        bridge.queue.get_nowait()
        run_raw = {**raw, "guild_id": guild, "channel_id": thread,
                   "content": "!run supervised-branch-only"}
        acknowledgment = bridge.run_acknowledgement(run_raw)
        self.assertIsNotNone(acknowledgment)
        self.assertIn("Work request received", acknowledgment.text)
        self.assertEqual(acknowledgment.idempotency_key,
                         bridge.run_acknowledgement(run_raw).idempotency_key)
        rebase_ack = bridge.run_acknowledgement({**run_raw, "content": "!rebase-branch"})
        self.assertIsNotNone(rebase_ack)
        self.assertIn("Rebase and branch republication request received", rebase_ack.text)
        self.assertNotEqual(acknowledgment.idempotency_key, rebase_ack.idempotency_key)
        resume_ack = bridge.run_acknowledgement({**run_raw, "content": "!resume"})
        self.assertIsNotNone(resume_ack)
        self.assertIn("Resume request received", resume_ack.text)
        self.assertNotEqual(acknowledgment.idempotency_key, resume_ack.idempotency_key)
        plan_ack = bridge.run_acknowledgement({**run_raw, "content": "!plan-info"})
        self.assertIsNotNone(plan_ack)
        self.assertIn("Skill request received", plan_ack.text)
        self.assertNotEqual(acknowledgment.idempotency_key, plan_ack.idempotency_key)
        short_plan_ack = bridge.run_acknowledgement({**run_raw, "content": "!plan-progress"})
        self.assertIsNotNone(short_plan_ack)
        self.assertIn("Skill request received", short_plan_ack.text)
        question = {**run_raw, "content": "spiegami testualmente l'implementazione"}
        message_ack = bridge.message_acknowledgement(question)
        self.assertIsNotNone(message_ack)
        self.assertIn("Message received", message_ack.text)
        self.assertEqual(message_ack.idempotency_key,
                         bridge.message_acknowledgement(question).idempotency_key)
        self.assertIsNone(bridge.message_acknowledgement({**run_raw, "content": "!plan-info"}))
        self.assertIsNone(bridge.run_acknowledgement({**run_raw, "author": {
            "id": "66666666666666666", "bot": True}}))
        recovered = bridge.recover()
        self.assertEqual(0, len(recovered))
        self.assertEqual(raw["id"], self.store.inbound_cursor("discord", thread))
        recovered = bridge.recover()
        self.assertEqual(1, len(recovered))
        bridge.process_raw(recovered[0])
        self.assertEqual([later["id"]], service.messages)
        bridge.process_raw({**recovered[0], "id": "44444444444444446", "content": "!queue"},
                           advance_cursor=False, queue_snapshot={"total": 2, "issue": 1,
                                                                 "next": ["resume"]})
        self.assertEqual(2, service.queue_snapshots[-1]["total"])
        self.assertEqual(later["id"], self.store.inbound_cursor("discord", thread))
        self.assertEqual([], bridge.recover())

    def test_gateway_skips_pinned_message_event_and_advances_cursor(self) -> None:
        parent, thread, guild = ("22222222222222222", "33333333333333333", "11111111111111111")
        (self.root / "issue-42/discord").mkdir()
        (self.root / "issue-42/discord/state.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "thread": {
                "id": thread, "channel_id": parent, "name": "issue-42",
                "archived": False, "locked": False, "confirmed_at": NOW.isoformat()}}))

        class Rest:
            @staticmethod
            def get_thread(channel):
                return {"id": channel, "parent_id": parent, "archived": False, "locked": False}

        class Service:
            @staticmethod
            def handle(*_args, **_kwargs):
                raise AssertionError("a pin notification must not reach the conversation")

        bridge = DiscordGatewayBridge(self.root, parent, guild, Rest(), Service())
        bridge.bot_user_id = "66666666666666666"
        pin = {"guild_id": guild, "channel_id": thread, "id": "44444444444444444",
               "author": {"id": "55555555555555555", "bot": False}, "type": 6,
               "content": "", "timestamp": NOW.isoformat()}

        bridge.process_raw(pin)

        self.assertEqual(pin["id"], self.store.inbound_cursor("discord", thread))

    def test_gateway_distinguishes_unknown_commands_from_catalog_skills(self) -> None:
        from types import SimpleNamespace

        service = SimpleNamespace(contexts=SimpleNamespace(project=self.root), config=None)
        bridge = DiscordGatewayBridge(self.root, "22222222222222222", "11111111111111111",
                                      object(), service)
        def names(_project, kind, query):
            return ["valid-skill"] if kind == "cmd" and query == "valid-skill" else []

        with patch("ai_evo_skills.discord_gateway.project_skill_names", side_effect=names):
            self.assertTrue(bridge.unknown_project_skill("/pregress"))
            self.assertFalse(bridge.unknown_project_skill("/valid-skill"))
            self.assertFalse(bridge.unknown_project_skill("/progress"))

        async def immediately(callback, *args, **kwargs):
            return callback(*args, **kwargs)

        raw = {"content": "!pregress", "channel_id": "33333333333333333"}
        with (patch("ai_evo_skills.discord_gateway.asyncio.to_thread", side_effect=immediately),
              patch.object(bridge, "unknown_project_skill", return_value=True),
              patch.object(bridge, "process_raw") as process):
            self.assertTrue(asyncio.run(bridge._answer_unknown_project_skill(raw, "/pregress")))
            process.assert_called_once_with(raw, advance_cursor=False)
            self.assertFalse(asyncio.run(bridge._answer_unknown_project_skill(raw, "/progress")))

    def test_gateway_routes_questions_during_work_to_read_only_turn(self) -> None:
        parent, thread, guild = ("22222222222222222", "33333333333333333", "11111111111111111")
        (self.root / "issue-42/discord").mkdir()
        (self.root / "issue-42/discord/state.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "thread": {
                "id": thread, "channel_id": parent, "name": "issue-42",
                "archived": False, "locked": False, "confirmed_at": "2026-11-30T12:00:00Z"}}))
        self.store.initialize_owner("discord")
        self.store.start_work("discord", "alice", "implementation-turn")
        bridge = DiscordGatewayBridge(self.root, parent, guild, object(), object())
        raw = {"channel_id": thread, "content": "sei bloccato?"}
        self.assertTrue(bridge.inquiry_during_work(raw))
        self.assertFalse(bridge.inquiry_during_work({**raw, "content": "avvia la review?"}))
        self.assertFalse(bridge.inquiry_during_work({**raw, "content": "Autorizzo la pubblicazione"}))
        self.assertFalse(bridge.inquiry_during_work({**raw, "content": "!run supervised-local"}))
        class Rest:
            @staticmethod
            def get_thread(channel):
                return {"id": channel, "parent_id": parent, "archived": False, "locked": False}

        class Service:
            def __init__(self):
                self.modes = []

            def handle(self, binding, message, *, inquiry_only=False):
                self.modes.append(inquiry_only)
                return []

        bridge.rest = Rest()
        bridge.service = Service()
        bridge.bot_user_id = "66666666666666666"
        complete = {**raw, "id": "44444444444444444", "guild_id": guild,
                    "author": {"id": "55555555555555555", "bot": False},
                    "timestamp": "2026-11-30T12:00:00Z"}
        bridge.process_raw(complete, inquiry_only=True, advance_cursor=False)
        self.assertIsNone(self.store.inbound_cursor("discord", thread))
        bridge.process_raw(complete)
        self.assertEqual([True, False], bridge.service.modes)
        self.assertEqual(complete["id"], self.store.inbound_cursor("discord", thread))
        self.store.finish_work("implementation-turn")
        self.assertFalse(bridge.inquiry_during_work(raw))

    def test_inquiry_uses_separate_read_only_ai_turn_without_releasing_work(self) -> None:
        worklog = self.root / "issue-42"
        (worklog / "issue-metadata.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "repository": "owner/repo", "assignees": ["alice-gh"]}))
        identities = self.root / "conversations/identities.json"
        identities.parent.mkdir(mode=0o700)
        identities.write_text(json.dumps({"schema_version": 1, "identities": [{
            "developer_id": "alice", "display_name": "Alice", "github_login": "alice-gh",
            "git_emails": [], "git_names": [], "external_accounts": [
                {"adapter": "discord", "external_user_id": "user-1"}],
            "role": "developer", "enabled": True, "can_create_issue": False,
            "repository_allowlist": ["owner/repo"]}]}))
        identities.chmod(0o600)

        class Agent:
            def __init__(self):
                self.calls = []
                self.propose = False

            def run(self, turn_id, command, adapter, inputs, artifacts, **options):
                self.calls.append((turn_id, command, inputs, options))
                if self.propose:
                    return {"status": "action-proposed", "response": "Potrei avviare un'altra ricetta.",
                            "proposed_action": {"kind": "run_supervisor", "profile": "supervised-local",
                                                "issue": 42}}
                return {"status": "answered", "response": "Il lavoro è in corso.",
                        "proposed_action": None}

        agent = Agent()
        service = ConversationService(self.root, identities,
                                      ConversationConfig("chat", "supervise", "codex"), agent)
        binding = IssueBinding(42, worklog, "discord", "thread-1")
        channel = ChannelRef("discord", "thread-1")
        self.store.initialize_owner("discord")
        self.store.start_work("discord", "alice", "implementation-turn")
        message = InboundMessage(channel, "question-1", "user-1", "sei bloccato?",
                                 "2026-11-30T12:00:00Z")
        reply = service.handle(binding, message, inquiry_only=True)[0]
        self.assertEqual("Il lavoro è in corso.", reply.text)
        self.assertEqual("implementation-turn", self.store.snapshot()["active_work"]["turn_id"])
        self.assertEqual("chat", agent.calls[0][1])
        self.assertTrue(agent.calls[0][3]["read_only"])
        self.assertIsNone(agent.calls[0][3]["on_start"])
        self.assertIn("implementation-turn", agent.calls[0][2]["conversation_context"])
        self.assertEqual(reply.text, service.handle(binding, message)[0].text)
        self.assertEqual(1, len(agent.calls))
        agent.propose = True
        second = InboundMessage(channel, "question-2", "user-1", "Come va?",
                                "2026-11-30T12:00:01Z")
        proposal = service.handle(binding, second, inquiry_only=True)[0]
        self.assertEqual("assistant_response", proposal.kind)
        self.assertEqual("Potrei avviare un'altra ricetta.", proposal.text)
        self.assertEqual("implementation-turn", self.store.snapshot()["active_work"]["turn_id"])
        self.assertTrue(all(call[1] == "chat" for call in agent.calls))

    def test_gateway_notification_skips_other_issue_with_missing_metadata(self) -> None:
        parent, guild = "22222222222222222", "11111111111111111"
        (self.root / "issue-41/discord").mkdir(parents=True)
        (self.root / "issue-42/discord").mkdir(parents=True)
        for issue in (41, 42):
            state = {"schema_version": 1, "issue": issue, "thread": {
                "id": str(33333333333333300 + issue), "channel_id": parent, "name": f"issue-{issue}",
                "archived": False, "locked": False, "confirmed_at": "2026-11-30T12:00:00Z"}}
            (self.root / f"issue-{issue}/discord/state.json").write_text(json.dumps(state))

        class Service:
            def __init__(self):
                self.seen = []

            def advance_handoff(self, issue):
                self.seen.append(issue)
                if issue == 41:
                    raise ConversationError("issue metadata is missing")

        service = Service()
        bridge = DiscordGatewayBridge(self.root, parent, guild, object(), service)
        bridge.bot_user_id = "66666666666666666"
        bridge.tick_handoffs()
        self.assertEqual([41, 42], service.seen)

    def test_gateway_remote_push_question_has_scoped_approval_button(self) -> None:
        from types import SimpleNamespace
        # Catalog questions also resolve the project/worklog layout during the tick.
        project = self.root
        (project / '.ai-evo').mkdir()
        self.root = project / '.ai-evo-work'
        self.root.mkdir()
        (self.root / 'issue-42').mkdir()
        parent, guild = "22222222222222222", "11111111111111111"
        issue_root = self.root / "issue-42"
        (issue_root / "attempt-01").mkdir(exist_ok=True)
        (issue_root / "issue-metadata.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "repository": "owner/repo", "assignees": ["alice"]}))
        discord = issue_root / "discord"
        discord.mkdir(exist_ok=True)
        (discord / "state.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "thread": {
                "id": "33333333333333342", "channel_id": parent, "name": "issue-42",
                "archived": False, "locked": False, "confirmed_at": "2026-11-30T12:00:00Z"}}))
        pending = RemoteEffectGate(self.root.parent, self.root, 42).request(
            "attempt-01", "push_branch", "owner/repo:refs/heads/issue-42", "a" * 64,
            require_explicit=True)
        messages = []
        bridge = DiscordGatewayBridge(self.root, parent, guild, object(),
                                      SimpleNamespace(advance_handoff=lambda issue: None))
        bridge.bot_user_id = "66666666666666666"
        bridge.sink = SimpleNamespace(send=messages.append)
        bridge.tick_handoffs()
        approval = next(message for message in messages if message.kind == "approval_request")
        self.assertIn("owner/repo:refs/heads/issue-42", approval.text)
        self.assertEqual(({"label": "Approva push", "command": "!approve " + pending["request_id"]},),
                         approval.actions)

    def test_cli_status_presents_catalog_remote_question_without_approving(self):
        from test_native_remote_confirmation import fixture, install_template
        from ai_evo_skills.conversation_binding import IssueBinding
        gate,request=fixture(self.root)
        install_template(self.root)
        gate.prepare_question(request['request_id'])
        work=self.root/'.ai-evo-work'
        service=ConversationService(work,work/'conversations/identities.json',
                                    ConversationConfig('chat','supervise','codex'),object())
        binding=IssueBinding(4,work/'issue-4','cli','terminal-4')
        message=InboundMessage(ChannelRef('cli','terminal-4'),'status-clear','alice@example.test','/status',
                               datetime.now(timezone.utc).isoformat())
        response=service.handle(binding,message)[-1]
        self.assertIn('Publish plan for #4?',response.text)
        self.assertIn('/approve '+request['request_id'],response.text)
        self.assertIn('/revoke '+request['request_id'],response.text)
        self.assertEqual('pending',gate.status()['status'])

    def test_gateway_catalog_effect_question_has_explicit_scoped_choices(self) -> None:
        from types import SimpleNamespace
        # Catalog questions also resolve the project/worklog layout during the tick.
        project = self.root
        (project / '.ai-evo').mkdir()
        self.root = project / '.ai-evo-work'
        self.root.mkdir()
        (self.root / 'issue-42').mkdir()
        parent, guild = "22222222222222222", "11111111111111111"
        issue_root = self.root / "issue-42"
        (issue_root / "attempt-01").mkdir(exist_ok=True)
        (issue_root / "issue-metadata.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "repository": "owner/repo", "assignees": ["alice"]}))
        discord = issue_root / "discord"
        discord.mkdir(exist_ok=True)
        (discord / "state.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "thread": {
                "id": "33333333333333342", "channel_id": parent, "name": "issue-42",
                "archived": False, "locked": False, "confirmed_at": "2026-11-30T12:00:00Z"}}))
        pending = RemoteEffectGate(self.root.parent, self.root, 42).request(
            "attempt-01", "push_branch", "owner/repo:refs/heads/issue-42", "a" * 64,
            require_explicit=True)
        from test_native_remote_confirmation import install_template
        path = install_template(project)
        template = json.loads(path.read_text())
        template['effects']['push_branch'] = template['effects']['issue_implementation_plan']
        path.write_text(json.dumps(template))
        pending = RemoteEffectGate(project, self.root, 42).prepare_question(pending['request_id'])
        messages = []
        bridge = DiscordGatewayBridge(self.root, parent, guild, object(),
                                      SimpleNamespace(advance_handoff=lambda issue: None))
        bridge.bot_user_id = "66666666666666666"
        bridge.sink = SimpleNamespace(send=messages.append)
        bridge.tick_handoffs()
        approval = next(message for message in messages if message.kind == "approval_request")
        self.assertIn("owner/repo:refs/heads/issue-42", approval.text)
        self.assertIn('Publish plan for #42?', approval.text)
        self.assertEqual(({'label':'Publish plan','command':'!approve '+pending['request_id']},
                          {'label':'Do not publish','command':'!revoke '+pending['request_id']}), approval.actions)
        self.assertEqual('pending',RemoteEffectGate(project,self.root,42).status()['status'])

    def test_gateway_parent_creation_uses_separate_cursor_and_skips_old_history(self) -> None:
        parent, guild = "22222222222222222", "11111111111111111"
        (self.root / "conversations").mkdir(mode=0o700)
        old = {"id": "44444444444444444", "author": {"id": "55555555555555555", "bot": False},
               "content": "/new-issue old", "timestamp": "2026-11-30T12:00:00Z"}
        new = {**old, "id": "44444444444444445", "content": "/new-issue new"}
        class Rest:
            def list_threads(self, _channel):
                return []
            def messages_after(self, _channel, cursor, *, max_messages=1000):
                return [old] if cursor is None else [new] if cursor == old["id"] else []
        class Service:
            config = ConversationConfig("chat", "supervise", "codex",
                                        creation_step_command="design-step",
                                        creation_command="create-issue", creation_repository="owner/repo")
            identities_path = Path("unused")
            agent = object()
        bridge = DiscordGatewayBridge(self.root, parent, guild, Rest(), Service())
        bridge.bot_user_id = "66666666666666666"
        seen = []
        class Creation:
            def handle(self, message):
                seen.append(message.message_id)
                return []
        bridge.creation = Creation()
        self.assertEqual([], bridge.recover())
        self.assertEqual(old["id"], bridge._parent_cursor())
        recovered = bridge.recover()
        self.assertEqual(1, len(recovered))
        bridge.process_raw(recovered[0])
        self.assertEqual([new["id"]], seen)
        self.assertEqual(new["id"], bridge._parent_cursor())
        invalid = {**new, "id": "44444444444444446", "attachments": [{"id": "1"}]}
        bridge.process_raw({**invalid, "guild_id": guild, "channel_id": parent})
        self.assertEqual([new["id"]], seen)
        self.assertEqual(invalid["id"], bridge._parent_cursor())

    def test_service_never_runs_other_issue_or_non_assignee_proposal(self) -> None:
        worklog = self.root / "issue-42"
        (worklog / "issue-metadata.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "repository": "owner/repo", "assignees": ["alice-gh"]}))
        directory = self.root / "conversations"
        directory.mkdir(mode=0o700)
        identities = directory / "identities.json"
        records = []
        for name in ("alice", "bob"):
            records.append({"developer_id": name, "display_name": name.title(),
                            "github_login": f"{name}-gh", "git_emails": [], "git_names": [],
                            "external_accounts": [{"adapter": "discord", "external_user_id": f"{name}-id"}],
                            "role": "developer", "enabled": True, "can_create_issue": False,
                            "repository_allowlist": ["owner/repo"]})
        identities.write_text(json.dumps({"schema_version": 1, "identities": records}))
        identities.chmod(0o600)

        class Agent:
            def __init__(self):
                self.supervisor_calls = 0
                self.supervisor_inputs = []

            def run(self, turn_id, command, adapter, inputs, artifacts, *, read_only=False,
                    on_start=None, on_finish=None, catalog_adapter=None):
                if read_only:
                    return {"status": "action-proposed", "response": "Posso procedere.",
                            "proposed_action": {"kind": "run_supervisor", "profile": "supervised-local",
                                                "issue": 42}}
                self.supervisor_calls += 1
                assert catalog_adapter == "codex"
                self.supervisor_inputs.append(inputs)
                return {"status": "completed-local", "issue": 42, "profile": "supervised-local",
                        "reason": "Lavoro eseguito", "missing_inputs": []}

        agent = Agent()
        service = ConversationService(self.root, identities,
                                      ConversationConfig("chat", "supervise", "codex"), agent)
        binding = IssueBinding(42, worklog, "discord", "thread")

        def send(who, message_id, content):
            value = InboundMessage(ChannelRef("discord", "thread"), message_id, f"{who}-id", content,
                                   datetime.now(timezone.utc).isoformat())
            return service.handle(binding, value)[0].text

        self.assertIn("not listed among the Assignees", send("bob", "m1", "Implementa la issue"))
        self.assertIn("/run", send("alice", "m2", "Implementa issue 99"))
        self.assertEqual(0, agent.supervisor_calls)
        self.assertEqual("Lavoro eseguito", send("alice", "m3", "Implementa la issue"))
        self.assertEqual(1, agent.supervisor_calls)
        self.assertEqual("Implementa la issue", agent.supervisor_inputs[0]["developer_instructions"])
        request = "Avvia la scomposizione 03 della issue #42 con lo stack L1/L2"
        self.assertEqual("Lavoro eseguito", send("alice", "m4", request))
        self.assertEqual(request, agent.supervisor_inputs[1]["developer_instructions"])


if __name__ == "__main__":
    unittest.main()
