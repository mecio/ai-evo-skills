from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from ai_evo_skills.discord_crypto import decrypt_discord_json, encrypt_discord_json
from ai_evo_skills.discord_publisher import ConfigurationError


class DiscordCryptoTest(unittest.TestCase):
    PASSWORD = "correct-horse-staple-2026"
    CHANNEL = "200000000000000000"
    TOKEN = "local-test-bot-token"

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.workspace = Path(self.temporary.name)
        (self.workspace / ".ai-evo").mkdir()
        self.root = self.workspace / ".ai-evo-work"
        self.directory = self.root / "discord"
        self.directory.mkdir(parents=True, mode=0o700)
        self.values = {
            "secrets": {"schema_version": 1, "bot_token": self.TOKEN},
            "config": {"schema_version": 1, "enabled": True, "channel_id": self.CHANNEL,
                       "activity_muted": False},
        }
        for kind, value in self.values.items():
            path = self.directory / f"{kind}.json"
            path.write_text(json.dumps(value), encoding="utf-8")
            path.chmod(0o600)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def test_encrypt_and_decrypt_both_files_without_exposing_plaintext(self) -> None:
        report = encrypt_discord_json(self.root, self.PASSWORD)
        self.assertEqual(["secrets.json.enc", "config.json.enc"], report["encrypted"])
        for kind in self.values:
            encrypted = self.directory / f"{kind}.json.enc"
            self.assertEqual(0o600, encrypted.stat().st_mode & 0o777)
            contents = encrypted.read_text(encoding="utf-8")
            self.assertNotIn(self.TOKEN, contents)
            self.assertNotIn(self.CHANNEL, contents)
            (self.directory / f"{kind}.json").unlink()
        self.directory.chmod(0o755)
        restored = decrypt_discord_json(self.root, self.PASSWORD)
        self.assertEqual(["secrets.json", "config.json"], restored["decrypted"])
        self.assertEqual(0o700, self.directory.stat().st_mode & 0o777)
        for kind, value in self.values.items():
            path = self.directory / f"{kind}.json"
            self.assertEqual(value, json.loads(path.read_text(encoding="utf-8")))
            self.assertEqual(0o600, path.stat().st_mode & 0o777)

    def test_password_minimum_is_six_characters(self) -> None:
        with self.assertRaisesRegex(ConfigurationError, "at least 6 characters"):
            encrypt_discord_json(self.root, "12345")
        report = encrypt_discord_json(self.root, "123456")
        self.assertEqual(["secrets.json.enc", "config.json.enc"], report["encrypted"])

    def test_same_password_and_same_plaintext_does_not_reencrypt(self) -> None:
        encrypt_discord_json(self.root, self.PASSWORD)
        before = [(self.directory / f"{kind}.json.enc").read_bytes() for kind in self.values]
        result = encrypt_discord_json(self.root, self.PASSWORD)
        self.assertEqual([], result["encrypted"])
        self.assertEqual(before, [(self.directory / f"{kind}.json.enc").read_bytes()
                                  for kind in self.values])

    def test_wrong_password_or_tampered_file_writes_no_plaintext(self) -> None:
        encrypt_discord_json(self.root, self.PASSWORD)
        for kind in self.values:
            (self.directory / f"{kind}.json").unlink()
        with self.assertRaisesRegex(ConfigurationError, "incorrect password"):
            decrypt_discord_json(self.root, "incorrect-password-2026")
        self.assertFalse((self.directory / "secrets.json").exists())
        self.assertFalse((self.directory / "config.json").exists())
        path = self.directory / "config.json.enc"
        envelope = json.loads(path.read_text(encoding="utf-8"))
        envelope["ciphertext"] = "AAAA" + envelope["ciphertext"][4:]
        path.write_text(json.dumps(envelope), encoding="utf-8")
        with self.assertRaisesRegex(ConfigurationError, "incorrect password"):
            decrypt_discord_json(self.root, self.PASSWORD)
        self.assertFalse((self.directory / "secrets.json").exists())

    def test_existing_different_plaintext_requires_force(self) -> None:
        encrypt_discord_json(self.root, self.PASSWORD)
        changed = {**self.values["config"], "activity_muted": True}
        (self.directory / "config.json").write_text(json.dumps(changed), encoding="utf-8")
        with self.assertRaisesRegex(ConfigurationError, "--force"):
            decrypt_discord_json(self.root, self.PASSWORD)
        self.assertEqual(changed, json.loads((self.directory / "config.json").read_text()))
        report = decrypt_discord_json(self.root, self.PASSWORD, force=True)
        self.assertEqual(["config.json"], report["decrypted"])
        self.assertEqual(self.values["config"], json.loads((self.directory / "config.json").read_text()))

    def test_force_can_rotate_password_and_files_are_bound_to_their_names(self) -> None:
        encrypt_discord_json(self.root, self.PASSWORD)
        replacement = "another-long-password-2026"
        with self.assertRaisesRegex(ConfigurationError, "incorrect password"):
            encrypt_discord_json(self.root, replacement)
        encrypt_discord_json(self.root, replacement, force=True)
        for kind in self.values:
            (self.directory / f"{kind}.json").unlink()
        with self.assertRaisesRegex(ConfigurationError, "incorrect password"):
            decrypt_discord_json(self.root, self.PASSWORD)
        secrets = self.directory / "secrets.json.enc"
        config = self.directory / "config.json.enc"
        secrets_data, config_data = secrets.read_bytes(), config.read_bytes()
        secrets.write_bytes(config_data)
        config.write_bytes(secrets_data)
        with self.assertRaisesRegex(ConfigurationError, "incorrect password"):
            decrypt_discord_json(self.root, replacement)
        self.assertFalse((self.directory / "secrets.json").exists())

    def test_cli_accepts_password_argument_and_stdin_without_echoing_them(self) -> None:
        command = [sys.executable, "-m", "ai_evo_skills.cli", "discord-publisher", "config"]
        encrypted = subprocess.run(command + ["encrypt", "--password", self.PASSWORD],
                                   cwd=self.workspace, text=True, capture_output=True)
        self.assertEqual(0, encrypted.returncode, encrypted.stderr)
        self.assertNotIn(self.PASSWORD, encrypted.stdout + encrypted.stderr)
        self.assertNotIn(self.TOKEN, encrypted.stdout + encrypted.stderr)
        for kind in self.values:
            (self.directory / f"{kind}.json").unlink()
        decrypted = subprocess.run(command + ["decrypt", "--password-stdin"], input=self.PASSWORD + "\n",
                                   cwd=self.workspace, text=True, capture_output=True)
        self.assertEqual(0, decrypted.returncode, decrypted.stderr)
        self.assertNotIn(self.PASSWORD, decrypted.stdout + decrypted.stderr)
        self.assertNotIn(self.TOKEN, decrypted.stdout + decrypted.stderr)


if __name__ == "__main__":
    unittest.main()
