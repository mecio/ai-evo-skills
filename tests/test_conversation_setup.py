from __future__ import annotations

import json
import tempfile
import unittest
from argparse import Namespace
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ai_evo_skills.conversation_identity import IdentityDirectory
from ai_evo_skills.connector_identities import (identity_value, migrate_connector_layout,
                                                write_connector_identities)
from ai_evo_skills.conversation_crypto import encrypt_identities, decrypt_identities
from ai_evo_skills.conversation_models import ChannelRef, ConversationError
from ai_evo_skills.conversation_model_routing import ModelRouting, default_value
from ai_evo_skills.conversation_service import ConversationConfig
from ai_evo_skills.conversation_setup import ConversationSetupError, _catalog_commands, _preflight, guided_setup
from ai_evo_skills.conversation_store import IssueConversationStore, _default_control
from ai_evo_skills.cli import cmd_conversation_lifecycle, parser
from ai_evo_skills.service_supervisor import ConversationLifecycle
from progression_fixture import write_progression


class ConversationSetupTest(unittest.TestCase):
    def test_setup_accepts_valid_catalog_question_template_and_rejects_invalid(self):
        from test_native_remote_confirmation import install_template
        index=self.project/'.ai-evo-prj/skills/config/conversation-routing.yaml'
        original=index.read_text()
        index.unlink()
        # Preserve the existing setup fixture while installing just the presentation mapping.
        catalog=self.project/'.ai-evo-prj'
        temp=self.project/'template-fixture';temp.mkdir()
        path=install_template(temp)
        (catalog/'question.json').write_text(path.read_text())
        index.write_text(original+'handoffs:\n  remote_effect_questions: {kind: json-template, path: question.json, protocol: 1}\n')
        self.assertEqual('demo-cmd-discuss-github-issue',_catalog_commands(self.project)[0])
        (catalog/'question.json').write_text('{}')
        with self.assertRaises((ConversationSetupError, ConversationError)):
            _catalog_commands(self.project)

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.project = Path(temporary.name)
        self.root = self.project / ".ai-evo-work"
        self.root.mkdir()
        commands = self.project / ".ai-evo-prj/skills/catalog/commands"
        for name in ("demo-cmd-discuss-github-issue", "demo-cmd-supervise-github-issue-workflow"):
            path = commands / name
            path.mkdir(parents=True)
            policy = "read-only\n  network: disabled" if "discuss" in name else "read-write\n  network: enabled"
            (path / "SKILL.md").write_text(
                f"# Example\n```yaml ai-evo-interface\ninputs: {{}}\nexecution-policy:\n  workspace: {policy}\n```\n")
        index = self.project / ".ai-evo-prj/skills/config/conversation-routing.yaml"
        index.parent.mkdir(parents=True)
        index.write_text("schema_version: 1\ncommands:\n"
                         "  issue_discussion: demo-cmd-discuss-github-issue\n"
                         "  issue_supervision: demo-cmd-supervise-github-issue-workflow\n"
                         "supervisor_control_script: scripts/demo-supervisor-github-issue-workflow\n")
        write_progression(self.project)
        scripts = self.project / ".ai-evo-prj/scripts"
        scripts.mkdir(parents=True)
        script = scripts / "demo-supervisor-github-issue-workflow"
        script.write_text("#!/bin/sh\n")
        script.chmod(0o755)
        self.defaults = {
            ("gh", "api", "user", "--jq", ".login"): "sample-dev",
            ("gh", "repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner"): "demo/project",
            ("git", "config", "--get", "user.email"): "dev@example.test",
            ("git", "config", "--get", "user.name"): "Sample Dev",
        }

    def test_routing_schema_rejects_unknown_role_and_wrong_issue_creation_kind(self) -> None:
        index = self.project / ".ai-evo-prj/skills/config/conversation-routing.yaml"
        original = index.read_text()
        for entry in (
                "unknown_role: {kind: recipe, name: demo-recipe-create-issue}",
                "issue_creation: {kind: cmd, name: demo-cmd-discuss-github-issue}"):
            with self.subTest(entry=entry):
                index.write_text(original + "handoffs:\n  " + entry + "\n")
                with self.assertRaisesRegex(ConversationSetupError, "invalid catalog handoff mapping"):
                    _catalog_commands(self.project)

    def test_setup_accepts_mapped_issue_creation_recipe(self) -> None:
        recipe = self.project / ".ai-evo-prj/skills/catalog/recipes/demo-recipe-create-issue"
        recipe.mkdir(parents=True)
        (recipe / "SKILL.md").write_text("# Example issue creation recipe\n")
        index = self.project / ".ai-evo-prj/skills/config/conversation-routing.yaml"
        with index.open("a") as stream:
            stream.write("handoffs:\n"
                         "  issue_creation: {kind: recipe, name: demo-recipe-create-issue}\n")
        self.assertEqual("demo-cmd-discuss-github-issue", _catalog_commands(self.project)[0])

    def test_old_conversation_mapping_name_is_rejected(self) -> None:
        index = self.project / ".ai-evo-prj/skills/config/conversation-routing.yaml"
        old_index = index.with_name("conversations.yaml")
        index.rename(old_index)
        with self.assertRaisesRegex(ConversationSetupError, "conversation-routing.yaml"):
            _catalog_commands(self.project)
        self.assertTrue(old_index.is_file())
        self.assertFalse(index.exists())

    def probe(self, command: tuple[str, ...], _project: Path) -> str | None:
        return self.defaults.get(command)

    def test_setup_validates_project_oracle_and_existing_recovery_handoffs(self) -> None:
        index = self.project / ".ai-evo-prj/skills/config/conversation-routing.yaml"
        config = index.parent
        for name in ("demo-investigation", "demo-recovery"):
            script = self.project / ".ai-evo-prj/scripts" / name
            script.write_text("#!/bin/sh\n")
            script.chmod(0o755)
        recipe = self.project / ".ai-evo-prj/skills/catalog/recipes/demo-recipe-recovery/SKILL.md"
        recipe.parent.mkdir(parents=True)
        recipe.write_text("# Recovery\n")
        policy = {"schema_version": 1, "allowed_declared_actions": [],
                  "rules": [{"status": "blocked", "reason_code": "blocked",
                             "next_actions": ["investigate_error"]}]}
        (config / "steps.json").write_text(json.dumps(policy))
        with index.open("a") as stream:
            stream.write("handoffs:\n"
                         "  next_step_oracle: {kind: json-policy, path: skills/config/steps.json, protocol: 1}\n"
                         "  investigation_resolution: {kind: local-script, path: scripts/demo-investigation, protocol: 1}\n"
                         "  implementation_recovery: {kind: local-script, path: scripts/demo-recovery, protocol: 1}\n"
                         "  implementation_recovery_recipe: {kind: recipe, name: demo-recipe-recovery}\n")
        self.assertEqual("demo-cmd-supervise-github-issue-workflow", _catalog_commands(self.project)[1])
        (config / "steps.json").write_text("{}")
        with self.assertRaisesRegex(ConversationSetupError, "oracle policy"):
            _catalog_commands(self.project)

    def test_catalog_handoff_mapping_requires_existing_skill(self) -> None:
        index = self.project / ".ai-evo-prj/skills/config/conversation-routing.yaml"
        with index.open("a") as stream:
            stream.write("handoffs:\n  implementation_plan: {kind: recipe, name: demo-recipe-plan}\n")
        with self.assertRaisesRegex(ConversationSetupError, "handoff.*missing"):
            _catalog_commands(self.project)
        skill = self.project / ".ai-evo-prj/skills/catalog/recipes/demo-recipe-plan/SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text("# Demo\n")
        self.assertEqual(("demo-cmd-discuss-github-issue", "demo-cmd-supervise-github-issue-workflow",
                          "scripts/demo-supervisor-github-issue-workflow"), _catalog_commands(self.project))

    def test_conversation_setup_requires_progression_mapping(self) -> None:
        (self.project / ".ai-evo-prj/skills/config/progression.yaml").unlink()
        with self.assertRaisesRegex(ConversationSetupError, "progression mapping is missing"):
            _catalog_commands(self.project)

    def test_plan_validation_handoff_requires_local_executable(self) -> None:
        index = self.project / ".ai-evo-prj/skills/config/conversation-routing.yaml"
        with index.open("a") as stream:
            stream.write("handoffs:\n  plan_validation: {kind: local-script, "
                         "path: scripts/demo-plan-validation, protocol: 1}\n")
        with self.assertRaisesRegex(ConversationSetupError, "plan_validation"):
            _catalog_commands(self.project)
        script = self.project / ".ai-evo-prj/scripts/demo-plan-validation"
        script.write_text("#!/bin/sh\n")
        script.chmod(0o755)
        self.assertEqual("scripts/demo-supervisor-github-issue-workflow",
                         _catalog_commands(self.project)[2])
        index.write_text(index.read_text().replace("plan_validation", "implementation_plan"))
        self.assertEqual("scripts/demo-supervisor-github-issue-workflow",
                         _catalog_commands(self.project)[2])

    def test_plan_revision_apply_handoff_requires_local_executable(self) -> None:
        index = self.project / ".ai-evo-prj/skills/config/conversation-routing.yaml"
        with index.open("a") as stream:
            stream.write("handoffs:\n  plan_revision_apply: {kind: local-script, "
                         "path: scripts/demo-plan-apply, protocol: 1}\n")
        with self.assertRaisesRegex(ConversationSetupError, "plan_revision_apply"):
            _catalog_commands(self.project)
        script = self.project / ".ai-evo-prj/scripts/demo-plan-apply"
        script.write_text("#!/bin/sh\n")
        script.chmod(0o755)
        self.assertEqual("scripts/demo-supervisor-github-issue-workflow",
                         _catalog_commands(self.project)[2])

    @staticmethod
    def prompt(question: str) -> str:
        return "123456789012345678" if question.startswith("Discord user ID") else ""

    def test_migrates_existing_provider_files_without_changing_values(self) -> None:
        (self.root / ".git").mkdir()
        conversations = self.root / "conversations"
        conversations.mkdir(mode=0o700)
        legacy_mapping = conversations / "identities.json"
        legacy_mapping.write_text(json.dumps({"schema_version": 1, "identities": [{
            "developer_id": "alice", "display_name": "Alice", "github_login": "alice-gh",
            "git_emails": ["alice@example.test"], "git_names": ["Alice"],
            "external_accounts": [{"adapter": "discord", "external_user_id": "123456789012345678"}],
            "role": "developer", "enabled": True, "can_create_issue": False,
            "repository_allowlist": ["owner/repo"]}]}))
        legacy_mapping.chmod(0o600)
        old_discord = self.root / "discord"
        old_discord.mkdir(mode=0o700)
        for name, body in (("config.json", '{"schema_version":1,"enabled":true,"channel_id":"123456789012345678"}'),
                           ("secrets.json", '{"schema_version":1,"bot_token":"test-token"}'),
                           ("config.json.enc", "encrypted-copy")):
            path = old_discord / name
            path.write_text(body)
            path.chmod(0o600)
        before = identity_value(IdentityDirectory.load(legacy_mapping))

        moved = migrate_connector_layout(self.root)

        self.assertEqual(["integrations/connectors/discord", "integrations/connectors/github/config.json",
                          "integrations/connectors/discord/accounts.json"], moved)
        self.assertEqual(before, identity_value(IdentityDirectory.load(legacy_mapping)))
        self.assertFalse(legacy_mapping.exists())
        self.assertFalse(old_discord.exists())
        self.assertEqual("encrypted-copy", (self.root / "integrations/connectors/discord/config.json.enc").read_text())
        self.assertEqual("test-token", json.loads(
            (self.root / "integrations/connectors/discord/secrets.json").read_text())["bot_token"])
        ignores = (self.root / ".gitignore").read_text()
        self.assertIn("/integrations/connectors/github/config.json", ignores)
        self.assertIn("/integrations/connectors/discord/secrets.json", ignores)
        self.assertEqual([], migrate_connector_layout(self.root))

    def test_connector_identity_encrypted_backup_roundtrip(self) -> None:
        (self.root / "conversations").mkdir(mode=0o700)
        write_connector_identities(self.root, {"schema_version": 1, "identities": []})
        source = self.root / "conversations/identities.json"

        encrypted = encrypt_identities(source, "secret-passphrase")

        self.assertEqual(self.root / "integrations/connectors/identities.json.enc", encrypted)
        (self.root / "integrations/connectors/github/config.json").unlink()
        (self.root / "integrations/connectors/discord/accounts.json").unlink()
        self.assertEqual(self.root / "integrations/connectors/github/config.json",
                         decrypt_identities(encrypted, "secret-passphrase"))
        self.assertEqual((), IdentityDirectory.load(source).developers)

    def test_moves_previous_connector_directory_with_encrypted_files(self) -> None:
        write_connector_identities(self.root, {"schema_version": 1, "identities": []})
        current = self.root / "integrations/connectors"
        (current / "discord/config.json.enc").write_text("encrypted-copy")
        previous = self.root / "connectors"
        current.rename(previous)

        moved = migrate_connector_layout(self.root)

        self.assertEqual(["integrations/connectors"], moved)
        self.assertFalse(previous.exists())
        self.assertEqual("encrypted-copy", (current / "discord/config.json.enc").read_text())
        self.assertEqual((), IdentityDirectory.load(self.root / "conversations/identities.json").developers)

    @patch("ai_evo_skills.conversation_setup._preflight")
    def test_first_conversation_setup_moves_legacy_discord_directory(self, _preflight) -> None:
        legacy = self.root / "discord"
        legacy.mkdir(mode=0o700)
        (legacy / "config.json").write_text(json.dumps({
            "schema_version": 1, "enabled": True,
            "channel_id": "123456789012345678"}))

        result = guided_setup(self.project, self.root, prompt=self.prompt, probe=self.probe, start=False)

        self.assertIn("integrations/connectors/discord", result["updated"])
        self.assertFalse(legacy.exists())
        self.assertTrue((self.root / "integrations/connectors/discord/config.json").is_file())
        self.assertEqual(1, len(IdentityDirectory.load(
            self.root / "conversations/identities.json").developers))

    @patch("ai_evo_skills.conversation_setup.importlib.util.find_spec", side_effect=[None, object()])
    @patch("ai_evo_skills.conversation_setup.subprocess.run", return_value=SimpleNamespace(returncode=0))
    @patch("ai_evo_skills.conversation_setup.load_secrets")
    @patch("ai_evo_skills.conversation_setup.load_global_config", return_value={"enabled": True})
    def test_preflight_installs_missing_discord_extra(self, _config, _secrets, run, _spec) -> None:
        _preflight(self.project, self.root)
        run.assert_called_once_with(
            ("uv", "sync", "--frozen", "--extra", "discord", "--project",
             str(self.project / ".ai-evo")), cwd=self.project, check=False)

    @patch("ai_evo_skills.conversation_setup.importlib.util.find_spec", return_value=None)
    @patch("ai_evo_skills.conversation_setup.subprocess.run", return_value=SimpleNamespace(returncode=2))
    def test_preflight_reports_failed_discord_install(self, _run, _spec) -> None:
        with self.assertRaisesRegex(ConversationSetupError, "Resolve the uv error"):
            _preflight(self.project, self.root)

    def test_setup_without_start_is_available_and_init_is_removed(self) -> None:
        arguments = parser().parse_args(["work", "conversations", "setup", "--no-start"])
        self.assertTrue(arguments.no_start)
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as failure:
            parser().parse_args(["work", "conversations", "init"])
        self.assertEqual(2, failure.exception.code)

    def test_start_status_repairs_open_issue_state_permissions(self) -> None:
        directory = self.root / "issue-42/conversations"
        directory.mkdir(parents=True)
        control = directory / "control.json"
        control.write_text(json.dumps(_default_control(42)))
        control.chmod(0o664)

        lifecycle = ConversationLifecycle(self.root)
        with self.assertRaisesRegex(ConversationError, "invalid conversation state file"):
            lifecycle.status()
        self.assertEqual(0o664, control.stat().st_mode & 0o777)
        self.assertEqual("stopped", lifecycle.status(repair_permissions=True)["status"])
        self.assertEqual(0o600, control.stat().st_mode & 0o777)
        self.assertEqual(_default_control(42), json.loads(control.read_text()))

    def test_start_status_reports_failed_state_permission_repair(self) -> None:
        directory = self.root / "issue-42/conversations"
        directory.mkdir(parents=True)
        control = directory / "control.json"
        control.write_text(json.dumps(_default_control(42)))
        control.chmod(0o664)

        with patch("ai_evo_skills.conversation_store.os.fchmod", side_effect=PermissionError("denied")):
            with self.assertRaisesRegex(ConversationError, "cannot repair conversation state file permissions"):
                ConversationLifecycle(self.root).status(repair_permissions=True)
        self.assertEqual(0o664, control.stat().st_mode & 0o777)

    def test_start_status_does_not_repair_symlinked_state(self) -> None:
        directory = self.root / "issue-42/conversations"
        directory.mkdir(parents=True)
        target = self.root / "other.json"
        target.write_text(json.dumps(_default_control(42)))
        target.chmod(0o664)
        (directory / "control.json").symlink_to(target)

        with self.assertRaisesRegex(ConversationError, "invalid conversation state file"):
            ConversationLifecycle(self.root).status(repair_permissions=True)
        self.assertEqual(0o664, target.stat().st_mode & 0o777)

    @patch("ai_evo_skills.cli.repo_root")
    @patch("ai_evo_skills.cli.resolve_worklog_root")
    @patch("ai_evo_skills.cli.guided_conversation_setup")
    def test_status_and_restart_repair_pid_before_reading_it(self, guided, resolve_root, repo_root) -> None:
        repo_root.return_value = self.project
        resolve_root.return_value = self.root
        runtime = self.root / "conversations/runtime"
        runtime.mkdir(parents=True)
        pid = runtime / "discord.pid"
        pid.write_text(json.dumps({"schema_version": 1, "pid": 999999999,
                                   "start_ticks": 1}), encoding="utf-8")
        issue_state = self.root / "issue-42/conversations/control.json"
        issue_state.parent.mkdir(parents=True)
        issue_state.write_text(json.dumps(_default_control(42)), encoding="utf-8")
        for action in ("status", "restart"):
            with self.subTest(action=action):
                pid.chmod(0o664)
                issue_state.chmod(0o664)
                output = StringIO()
                with redirect_stdout(output):
                    cmd_conversation_lifecycle(Namespace(conversation_command=action))
                self.assertEqual("stopped", json.loads(output.getvalue())["status"])
                self.assertEqual(0o600, pid.stat().st_mode & 0o777)
                self.assertEqual(0o600, issue_state.stat().st_mode & 0o777)
        guided.assert_called_once()

    @patch("ai_evo_skills.conversation_setup._preflight")
    def test_setup_repairs_existing_issue_conversation_files(self, _preflight) -> None:
        directory = self.root / "issue-42/conversations"
        transcript = directory / "transcripts/turn-1"
        transcript.mkdir(parents=True)
        paths = (directory / "languages.json", directory / "inbound-cursors.json",
                 transcript / "events.jsonl")
        bodies = (json.dumps({"schema_version": 1, "channels": {}}),
                  json.dumps({"schema_version": 1, "cursors": {}}), "existing transcript\n")
        for path, body in zip(paths, bodies):
            path.write_text(body)
            path.chmod(0o664)
        directory.chmod(0o775)
        transcript.chmod(0o775)

        result = guided_setup(self.project, self.root, prompt=self.prompt, probe=self.probe, start=False)

        self.assertEqual("configured", result["status"])
        for path, body in zip(paths, bodies):
            self.assertEqual(0o600, path.stat().st_mode & 0o777)
            self.assertEqual(body, path.read_text())
        self.assertEqual(0o700, directory.stat().st_mode & 0o777)
        self.assertEqual(0o700, transcript.stat().st_mode & 0o777)
        channel = ChannelRef("discord", "123456789012345678", "guild", "parent")
        self.assertEqual("en", IssueConversationStore(self.root, 42).language(channel))

    @patch("ai_evo_skills.conversation_setup._preflight")
    def test_setup_refuses_symlinked_issue_conversation_file(self, _preflight) -> None:
        directory = self.root / "issue-42/conversations"
        directory.mkdir(parents=True)
        target = self.root / "other.json"
        target.write_text("existing state\n")
        target.chmod(0o664)
        (directory / "languages.json").symlink_to(target)

        with self.assertRaisesRegex(ConversationSetupError, "unsafe conversation state path"):
            guided_setup(self.project, self.root, prompt=self.prompt, probe=self.probe, start=False)
        self.assertEqual(0o664, target.stat().st_mode & 0o777)

    @patch("ai_evo_skills.conversation_setup._preflight")
    def test_setup_reports_failed_issue_permission_repair(self, _preflight) -> None:
        directory = self.root / "issue-42/conversations"
        directory.mkdir(parents=True)
        directory.chmod(0o700)
        path = directory / "languages.json"
        path.write_text("existing state\n")
        path.chmod(0o664)

        with patch("ai_evo_skills.conversation_setup.os.fchmod", side_effect=PermissionError("denied")):
            with self.assertRaisesRegex(ConversationSetupError, str(path)):
                guided_setup(self.project, self.root, prompt=self.prompt, probe=self.probe, start=False)
        self.assertEqual(0o664, path.stat().st_mode & 0o777)

    @patch("ai_evo_skills.conversation_setup._preflight")
    def test_guides_first_setup_and_preserves_existing_files(self, _preflight) -> None:
        prompts = []

        def answer(question: str) -> str:
            prompts.append(question)
            return self.prompt(question)

        result = guided_setup(self.project, self.root, prompt=answer, probe=self.probe, start=False)
        self.assertFalse(any("command" in question.lower() or "script" in question.lower()
                             for question in prompts))
        self.assertEqual(["config.json", "integrations/connectors/github/config.json",
                          "integrations/connectors/discord/accounts.json",
                          "integrations/connectors/claude/model-routing.json",
                          "integrations/connectors/codex/model-routing.json"], result["created"])
        directory = self.root / "conversations"
        self.assertEqual(0o700, directory.stat().st_mode & 0o777)
        github_path = self.root / "integrations/connectors/github/config.json"
        discord_path = self.root / "integrations/connectors/discord/accounts.json"
        self.assertEqual(0o600, github_path.stat().st_mode & 0o777)
        self.assertEqual(0o600, discord_path.stat().st_mode & 0o777)
        routing = self.root / "integrations/connectors/claude/model-routing.json"
        codex_routing = self.root / "integrations/connectors/codex/model-routing.json"
        for path in (directory / "config.json", routing, codex_routing, github_path, discord_path):
            contents = path.read_text(encoding="utf-8")
            self.assertIn("\n  \"", contents)
            self.assertTrue(contents.endswith("\n"))
        config = ConversationConfig.load(directory / "config.json")
        self.assertEqual("demo-cmd-discuss-github-issue", config.chat_command)
        self.assertEqual(default_value("claude"), json.loads(routing.read_text()))
        self.assertEqual(default_value("codex"), json.loads(codex_routing.read_text()))
        self.assertEqual(0o600, routing.stat().st_mode & 0o777)
        customized = json.loads(routing.read_text())
        customized["routes"]["inquiry"] = "claude-haiku-test"
        customized["reasoning"]["inquiry"] = "low"
        routing.write_text(json.dumps(customized))
        self.assertEqual("claude-haiku-test", ModelRouting.load(self.root, "claude").model("inquiry"))
        self.assertEqual("low", ModelRouting.load(self.root, "claude").reasoning_level("inquiry"))
        identity = IdentityDirectory.load(directory / "identities.json").developers[0]
        self.assertEqual(("demo/project",), identity.repository_allowlist)
        self.assertFalse(identity.can_create_issue)
        before = (github_path.read_bytes(), discord_path.read_bytes())
        result = guided_setup(self.project, self.root, prompt=lambda _: self.fail("unexpected prompt"),
                              probe=self.probe, start=False)
        self.assertEqual([], result["created"])
        self.assertEqual(before, (github_path.read_bytes(), discord_path.read_bytes()))
        self.assertEqual(customized, json.loads(routing.read_text()))

    def test_existing_model_routing_without_reasoning_remains_valid(self) -> None:
        routing = self.root / "integrations/connectors/codex/model-routing.json"
        routing.parent.mkdir(mode=0o700, parents=True)
        legacy = default_value("codex")
        del legacy["reasoning"]
        routing.write_text(json.dumps(legacy))
        routing.chmod(0o600)
        loaded = ModelRouting.load(self.root, "codex")
        self.assertIsNone(loaded.reasoning_level("discussion"))
        self.assertEqual(legacy, json.loads(routing.read_text()))

    def test_invalid_reasoning_level_is_rejected(self) -> None:
        routing = self.root / "integrations/connectors/codex/model-routing.json"
        routing.parent.mkdir(mode=0o700, parents=True)
        value = default_value("codex")
        value["reasoning"]["inquiry"] = "maximum"
        routing.write_text(json.dumps(value))
        routing.chmod(0o600)
        with self.assertRaisesRegex(ConversationError, "invalid model routing for codex"):
            ModelRouting.load(self.root, "codex")

    @patch("ai_evo_skills.conversation_setup._preflight")
    def test_invalid_discord_id_does_not_write_configuration(self, _preflight) -> None:
        with self.assertRaisesRegex(ConversationSetupError, "numeric ID"):
            guided_setup(self.project, self.root, prompt=lambda question:
                         "not-an-id" if question.startswith("Discord user ID") else "",
                         probe=self.probe, start=False)
        self.assertFalse((self.root / "conversations/config.json").exists())
        self.assertFalse((self.root / "integrations/connectors/github/config.json").exists())

    @patch("ai_evo_skills.conversation_setup._preflight")
    def test_setup_rejects_invalid_existing_model_routing_without_overwrite(self, _preflight) -> None:
        routing = self.root / "integrations/connectors/claude/model-routing.json"
        routing.parent.mkdir(mode=0o700, parents=True)
        routing.write_text(json.dumps({"schema_version": 1, "adapter": "claude",
                                       "routes": {"inquiry": "--unsafe"}}))
        routing.chmod(0o600)
        with self.assertRaisesRegex(ConversationError, "invalid model routing for claude"):
            guided_setup(self.project, self.root, prompt=self.prompt, probe=self.probe, start=False)
        self.assertFalse((self.root / "conversations/config.json").exists())
        self.assertEqual("--unsafe", json.loads(routing.read_text())["routes"]["inquiry"])

    @patch("ai_evo_skills.conversation_setup._preflight")
    def test_missing_catalog_index_stops_before_prompt_or_write(self, _preflight) -> None:
        (self.project / ".ai-evo-prj/skills/config/conversation-routing.yaml").unlink()
        with self.assertRaisesRegex(ConversationSetupError, "catalog conversation index"):
            guided_setup(self.project, self.root, prompt=lambda _: self.fail("unexpected prompt"),
                         probe=self.probe, start=False)
        self.assertFalse((self.root / "conversations/config.json").exists())

    @patch("ai_evo_skills.conversation_setup._preflight")
    def test_discussion_policy_must_be_read_only(self, _preflight) -> None:
        skill = self.project / ".ai-evo-prj/skills/catalog/commands/demo-cmd-discuss-github-issue/SKILL.md"
        skill.write_text(skill.read_text().replace("workspace: read-only", "workspace: read-write"))
        with self.assertRaisesRegex(ConversationSetupError, "issue_discussion must be read-only"):
            guided_setup(self.project, self.root, prompt=lambda _: self.fail("unexpected prompt"),
                         probe=self.probe, start=False)
        self.assertFalse((self.root / "conversations/config.json").exists())

    @patch("ai_evo_skills.conversation_setup.ConversationLifecycle")
    @patch("ai_evo_skills.conversation_setup._preflight")
    def test_first_launch_occurs_after_valid_private_files(self, _preflight, lifecycle) -> None:
        lifecycle.return_value.status.return_value = {"status": "stopped"}

        def answer(question: str) -> str:
            if question.startswith("Discord user ID"):
                return "123456789012345678"
            return ""  # Accept all discovered defaults and the start prompt.

        result = guided_setup(self.project, self.root, prompt=answer, probe=self.probe)
        self.assertEqual("running", result["status"])
        lifecycle.return_value.status.assert_called_with(repair_permissions=True)
        lifecycle.return_value.start.assert_called_once()
        self.assertEqual(0o600, (self.root / "conversations/config.json").stat().st_mode & 0o777)
        self.assertEqual(0o600, (self.root / "integrations/connectors/github/config.json").stat().st_mode & 0o777)

    @patch("ai_evo_skills.conversation_setup.ConversationLifecycle")
    @patch("ai_evo_skills.conversation_setup._preflight")
    def test_start_can_complete_first_setup_without_second_launch_question(self, _preflight, lifecycle) -> None:
        lifecycle.return_value.status.return_value = {"status": "stopped"}
        asked = []

        def answer(question: str) -> str:
            asked.append(question)
            return self.prompt(question)

        result = guided_setup(self.project, self.root, prompt=answer, probe=self.probe,
                              confirm_start=False)
        self.assertEqual("running", result["status"])
        self.assertFalse(any("Start Discord" in question for question in asked))
        lifecycle.return_value.start.assert_called_once()

    @patch("ai_evo_skills.conversation_setup._preflight")
    def test_explicit_override_updates_adapter_and_selected_identity_only(self, _preflight) -> None:
        guided_setup(self.project, self.root, prompt=self.prompt, probe=self.probe, start=False)
        directory = self.root / "conversations"
        config_path = directory / "config.json"
        config = json.loads(config_path.read_text())
        config["followups_path"] = ".ai-evo-work/OPEN-FOLLOWUPS.md"
        config_path.write_text(json.dumps(config))
        identities_path = directory / "identities.json"
        identities = identity_value(IdentityDirectory.load(identities_path))
        identities["identities"][0]["can_create_issue"] = True
        identities["identities"][0]["git_emails"].append("alternate@example.test")
        identities["identities"][0]["repository_allowlist"].append("demo/other-project")
        identities["identities"][0]["external_accounts"].append(
            {"adapter": "discord", "external_user_id": "423456789012345678"})
        second = json.loads(json.dumps(identities["identities"][0]))
        second.update({"developer_id": "other-dev", "github_login": "other-dev",
                       "display_name": "Other Dev", "git_emails": ["other@example.test"],
                       "git_names": ["Other Dev"],
                       "external_accounts": [{"adapter": "discord", "external_user_id": "223456789012345678"}]})
        identities["identities"].append(second)
        write_connector_identities(self.root, identities)

        def answer(question: str) -> str:
            if question.startswith("AI adapter"):
                return "claude"
            if question.startswith("Update your Discord identity"):
                return "y"
            if question.startswith("Discord user ID"):
                return "323456789012345678"
            return ""

        result = guided_setup(self.project, self.root, prompt=answer, probe=self.probe,
                              start=False, override=True)
        self.assertEqual(["config.json", "integrations/connectors/github/config.json",
                          "integrations/connectors/discord/accounts.json"], result["updated"])
        saved = ConversationConfig.load(config_path)
        self.assertEqual("claude", saved.ai_adapter)
        self.assertEqual(".ai-evo-work/OPEN-FOLLOWUPS.md", saved.followups_path)
        records = identity_value(IdentityDirectory.load(identities_path))["identities"]
        self.assertTrue(records[0]["can_create_issue"])
        self.assertEqual("323456789012345678", records[0]["external_accounts"][0]["external_user_id"])
        self.assertIn("alternate@example.test", records[0]["git_emails"])
        self.assertIn("demo/other-project", records[0]["repository_allowlist"])
        self.assertEqual("423456789012345678", records[0]["external_accounts"][1]["external_user_id"])
        self.assertEqual(second, records[1])

    @patch("ai_evo_skills.cli.ConversationLifecycle")
    @patch("ai_evo_skills.cli.guided_conversation_setup")
    @patch("ai_evo_skills.cli.resolve_worklog_root")
    @patch("ai_evo_skills.cli.repo_root")
    def test_start_routes_through_setup(self, repo_root, resolve_root, guided, lifecycle) -> None:
        repo_root.return_value = self.project
        resolve_root.return_value = self.root
        lifecycle.return_value.status.return_value = {"status": "running"}
        with redirect_stdout(StringIO()):
            cmd_conversation_lifecycle(Namespace(conversation_command="start"))
        self.assertFalse(guided.call_args.kwargs["confirm_start"])
        lifecycle.return_value.start.assert_not_called()

    @patch("ai_evo_skills.cli.ConversationLifecycle")
    @patch("ai_evo_skills.cli.guided_conversation_setup")
    @patch("ai_evo_skills.cli.resolve_worklog_root")
    @patch("ai_evo_skills.cli.repo_root")
    def test_restart_stops_then_starts_and_respects_recovery(self, repo_root, resolve_root,
                                                              guided, lifecycle) -> None:
        repo_root.return_value = self.project
        resolve_root.return_value = self.root
        instance = lifecycle.return_value
        instance.stop.return_value = {"status": "stopped", "pid": None, "recovery_issues": []}
        instance.status.return_value = {"status": "running", "pid": 123}
        parsed = parser().parse_args(["work", "conversations", "restart", "--adapter", "discord"])
        self.assertEqual("restart", parsed.conversation_command)
        output = StringIO()
        with redirect_stdout(output):
            cmd_conversation_lifecycle(parsed)
        instance.stop.assert_called_once_with(refuse_active=True)
        self.assertFalse(guided.call_args.kwargs["confirm_start"])
        self.assertEqual("running", json.loads(output.getvalue())["status"])

        instance.stop.return_value = {"status": "busy", "pid": 123,
                                      "recovery_issues": [42]}
        guided.reset_mock()
        output = StringIO()
        with redirect_stdout(output):
            cmd_conversation_lifecycle(parsed)
        guided.assert_not_called()
        self.assertEqual("busy", json.loads(output.getvalue())["status"])

        instance.stop.return_value = {"status": "recovery-required", "pid": None,
                                      "recovery_issues": [42]}
        guided.reset_mock()
        output = StringIO()
        with redirect_stdout(output):
            cmd_conversation_lifecycle(parsed)
        guided.assert_not_called()
        self.assertEqual([42], json.loads(output.getvalue())["recovery_issues"])


if __name__ == "__main__":
    unittest.main()
