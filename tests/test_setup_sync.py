from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from ai_evo_skills.setup_sync import SetupSyncError, synchronize, workspace_root
from ai_evo_skills.discord_publisher import validate_local_workspace


class SetupSyncTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        (self.root / ".ai-evo").mkdir()
        (self.root / ".ai-evo-prj").mkdir()

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def manifest(self, *, required: bool = False) -> None:
        (self.root / ".ai-evo-prj/setup.yaml").write_text(
            f'version: "1.0"\nsetups:\n  - id: discord-publisher\n    required: {str(required).lower()}\n',
            encoding="utf-8",
        )

    def invoke(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "ai_evo_skills.cli", "workspace", "setup", *arguments],
            cwd=self.root, text=True, capture_output=True, check=False,
        )

    def test_skip_is_current_run_only_and_writes_nothing(self) -> None:
        self.manifest()
        skipped = synchronize(self.root, skipped={"discord-publisher"})
        self.assertEqual((0, "skipped"), (skipped.exit_code, skipped.results[0].status))
        self.assertFalse((self.root / ".ai-evo-work").exists())
        self.assertEqual([], synchronize(self.root).results)
        next_run = synchronize(self.root, selected={"discord-publisher"})
        self.assertEqual((2, "missing"), (next_run.exit_code, next_run.results[0].status))
        self.assertTrue((self.root / ".ai-evo-work/integrations/connectors/discord/secrets.json").is_file())

    def test_optional_discord_is_not_checked_without_local_use(self) -> None:
        self.manifest()
        result = self.invoke()
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertIn("READY    no local setup is required", result.stdout)
        self.assertFalse((self.root / ".ai-evo-work").exists())

    def test_cli_skip_exits_successfully_without_state_or_secret_files(self) -> None:
        self.manifest()
        result = self.invoke("--skip", "discord-publisher")
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertIn("SKIPPED  discord-publisher: skipped for this run", result.stdout)
        self.assertIn("analysis may continue", result.stdout)
        self.assertFalse((self.root / ".ai-evo-work").exists())

    def test_missing_setup_prepares_secure_skeleton_and_points_to_guide(self) -> None:
        self.manifest()
        result = self.invoke("--provider", "discord-publisher")
        self.assertEqual(2, result.returncode, result.stderr)
        self.assertIn("MISSING  discord-publisher", result.stdout)
        self.assertIn(".ai-evo/docs/discord-publisher.md#discord-bot-token", result.stdout)
        directory = self.root / ".ai-evo-work/integrations/connectors/discord"
        path = directory / "secrets.json"
        self.assertEqual({"schema_version": 1, "bot_token": None}, json.loads(path.read_text(encoding="utf-8")))
        self.assertEqual((0o700, 0o600), (directory.stat().st_mode & 0o777, path.stat().st_mode & 0o777))

    def test_completed_setup_repairs_permissions_and_becomes_ready(self) -> None:
        self.manifest()
        self.invoke("--provider", "discord-publisher")
        directory = self.root / ".ai-evo-work/integrations/connectors/discord"
        path = directory / "secrets.json"
        path.write_text(json.dumps({"schema_version": 1, "bot_token": "private"}), encoding="utf-8")
        directory.parent.parent.chmod(0o755)
        directory.parent.chmod(0o755)
        directory.chmod(0o755)
        path.chmod(0o644)
        result = self.invoke()
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertIn("FIXED", result.stdout)
        self.assertIn("analysis may continue", result.stdout)
        self.assertNotIn("private", result.stdout)
        self.assertEqual((0o700, 0o700, 0o700, 0o600),
                         (directory.parent.parent.stat().st_mode & 0o777,
                          directory.parent.stat().st_mode & 0o777,
                          directory.stat().st_mode & 0o777, path.stat().st_mode & 0o777))

    def test_explicit_skip_does_not_repair_existing_files(self) -> None:
        self.manifest()
        directory = self.root / ".ai-evo-work/discord"
        directory.mkdir(parents=True, mode=0o755)
        path = directory / "secrets.json"
        path.write_text(json.dumps({"schema_version": 1, "bot_token": "private"}), encoding="utf-8")
        path.chmod(0o644)
        result = self.invoke("--skip", "discord-publisher")
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual((0o755, 0o644), (directory.stat().st_mode & 0o777, path.stat().st_mode & 0o777))

    def test_required_setup_cannot_be_skipped(self) -> None:
        self.manifest(required=True)
        with self.assertRaisesRegex(SetupSyncError, "cannot be skipped"):
            synchronize(self.root, skipped={"discord-publisher"})

    def test_selected_provider_cannot_be_skipped(self) -> None:
        with self.assertRaisesRegex(SetupSyncError, "selected and skipped"):
            synchronize(self.root, selected={"discord-publisher"}, skipped={"discord-publisher"})

    def test_global_config_auto_detects_discord_without_manifest(self) -> None:
        config = self.root / ".ai-evo-work/discord/config.json"
        config.parent.mkdir(parents=True)
        config.write_text(json.dumps({
            "schema_version": 1, "enabled": True, "channel_id": "200000000000000000",
        }), encoding="utf-8")
        report = synchronize(self.root, skipped={"discord-publisher"})
        self.assertEqual("skipped", report.results[0].status)
        self.assertTrue(config.exists())
        self.assertFalse((config.parent / "secrets.json").exists())

    def test_setup_moves_ready_legacy_discord_configuration(self) -> None:
        legacy = self.root / ".ai-evo-work/discord"
        legacy.mkdir(parents=True, mode=0o700)
        (legacy / "secrets.json").write_text(json.dumps({
            "schema_version": 1, "bot_token": "private"}), encoding="utf-8")
        (legacy / "secrets.json").chmod(0o600)
        (legacy / "config.json").write_text(json.dumps({
            "schema_version": 1, "enabled": True,
            "channel_id": "200000000000000000"}), encoding="utf-8")

        report = synchronize(self.root)

        self.assertEqual((0, "fixed"), (report.exit_code, report.results[0].status))
        self.assertFalse(legacy.exists())
        current = self.root / ".ai-evo-work/integrations/connectors/discord"
        self.assertEqual("private", json.loads((current / "secrets.json").read_text())["bot_token"])
        self.assertTrue((current / "config.json").is_file())

    def test_setup_moves_previous_connector_directory(self) -> None:
        previous = self.root / ".ai-evo-work/connectors/discord"
        previous.mkdir(parents=True, mode=0o700)
        secret = previous / "secrets.json"
        secret.write_text(json.dumps({"schema_version": 1, "bot_token": "private"}))
        secret.chmod(0o600)

        report = synchronize(self.root)

        self.assertEqual((0, "fixed"), (report.exit_code, report.results[0].status))
        self.assertFalse((self.root / ".ai-evo-work/connectors").exists())
        self.assertTrue((self.root / ".ai-evo-work/integrations/connectors/discord/secrets.json").is_file())

    def test_discord_check_reports_conflicting_connector_layouts(self) -> None:
        root = self.root / ".ai-evo-work"
        (root / "discord").mkdir(parents=True)
        (root / "integrations/connectors/discord").mkdir(parents=True)

        report = validate_local_workspace(root)

        self.assertTrue(any("both old and new Discord connector directories" in item["error"]
                            for item in report["errors"]))

    def test_setup_moves_legacy_claude_sessions(self) -> None:
        legacy = self.root / ".ai-evo-work/claude-activity"
        legacy.mkdir(parents=True)
        lock = legacy / ".lock"
        lock.write_text("")
        lock.chmod(0o664)
        session = legacy / "session-1.json"
        session.write_text('{"counter":1}')

        report = synchronize(self.root)

        self.assertEqual((0, "fixed"), (report.exit_code, report.results[0].status))
        target = self.root / ".ai-evo-work/integrations/sessions/claude"
        self.assertFalse(legacy.exists())
        self.assertEqual('{"counter":1}', (target / "session-1.json").read_text())
        self.assertEqual(0o600, (target / ".lock").stat().st_mode & 0o777)

    def test_nested_archived_issue_state_auto_detects_discord_without_manifest(self) -> None:
        state = self.root / ".ai-evo-work/archive/release/18.19.0/issue-42/discord/state.json"
        state.parent.mkdir(parents=True)
        state.write_text(json.dumps({"schema_version": 1, "issue": 42}), encoding="utf-8")

        report = synchronize(self.root, skipped={"discord-publisher"})

        self.assertEqual((0, "skipped"), (report.exit_code, report.results[0].status))
        self.assertTrue(state.exists())
        self.assertFalse((self.root / ".ai-evo-work/discord/secrets.json").exists())

    def test_encrypted_config_auto_detects_discord_without_manifest(self) -> None:
        encrypted = self.root / ".ai-evo-work/discord/config.json.enc"
        encrypted.parent.mkdir(parents=True)
        encrypted.write_text("encrypted fixture", encoding="utf-8")
        report = synchronize(self.root, skipped={"discord-publisher"})
        self.assertEqual("skipped", report.results[0].status)
        self.assertFalse((encrypted.parent / "secrets.json").exists())

    def test_encrypted_only_setup_points_to_decrypt_without_creating_skeleton(self) -> None:
        directory = self.root / ".ai-evo-work/discord"
        directory.mkdir(parents=True, mode=0o700)
        for name in ("secrets.json.enc", "config.json.enc"):
            (directory / name).write_text("encrypted fixture", encoding="utf-8")
        result = self.invoke()
        self.assertEqual(2, result.returncode, result.stderr)
        self.assertIn("config decrypt", result.stdout)
        self.assertIn(".ai-evo/docs/discord-publisher.md#encrypted-copies-for-git", result.stdout)
        self.assertFalse((directory / "secrets.json").exists())
        self.assertFalse((directory / "config.json").exists())

    def test_no_declared_or_detected_setup_is_ready_without_writes(self) -> None:
        report = synchronize(self.root)
        self.assertEqual((0, []), (report.exit_code, report.results))
        self.assertFalse((self.root / ".ai-evo-work").exists())

    def test_explicit_known_skip_is_valid_before_provider_is_declared(self) -> None:
        report = synchronize(self.root, skipped={"discord-publisher"})
        self.assertEqual((0, "skipped"), (report.exit_code, report.results[0].status))
        self.assertFalse((self.root / ".ai-evo-work").exists())

    def test_discovery_does_not_cross_a_nested_git_worktree_boundary(self) -> None:
        nested = self.root / "vendor/engine"
        (nested / ".git").mkdir(parents=True)
        (nested / "bin").mkdir()
        with self.assertRaisesRegex(SetupSyncError, "not from inside .ai-evo"):
            workspace_root(nested / "bin")


if __name__ == "__main__":
    unittest.main()
