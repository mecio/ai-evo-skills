import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ai_evo_skills.ai_usage import codex_rate_limits, usage_status


class AIUsageTest(unittest.TestCase):
    def test_codex_reads_authenticated_app_server_rate_limits(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fake = Path(directory) / "codex"
            fake.write_text("""#!/usr/bin/env python3
import json, sys
assert sys.argv[1:] == ['app-server', '--stdio']
initialize = json.loads(sys.stdin.readline())
assert initialize['method'] == 'initialize'
print(json.dumps({'id': 1, 'result': {}}), flush=True)
request = json.loads(sys.stdin.readline())
assert request['method'] == 'account/rateLimits/read'
print(json.dumps({'id': 2, 'result': {'rateLimits': {
    'primary': {'usedPercent': 23, 'resetsAt': 1794996213}}}}), flush=True)
""")
            fake.chmod(0o700)
            with patch("ai_evo_skills.ai_usage.shutil.which", return_value=str(fake)):
                self.assertEqual(23, codex_rate_limits()["rateLimits"]["primary"]["usedPercent"])

    def test_remaining_percentage_and_unavailable_values(self) -> None:
        with patch("ai_evo_skills.ai_usage.codex_rate_limits", return_value={
            "rateLimits": {"primary": {"usedPercent": 23, "resetsAt": 1794996213}},
        }):
            self.assertIn("77% usage remaining", usage_status("codex", italian=False))
            self.assertIn("77% di utilizzo rimanente", usage_status("codex", italian=True))
        with patch("ai_evo_skills.ai_usage.codex_rate_limits", return_value=None):
            self.assertIn("non disponibile", usage_status("codex", italian=True))
        result = ("You are currently using your subscription to power your Claude Code usage\n\n"
                  "Current session: 100% used · resets Dec 3, 7:49pm (Europe/Rome)\n"
                  "Current week (all models): 67% used · resets Dec 5, 9:59am (Europe/Rome)\n")
        with patch("ai_evo_skills.ai_usage.shutil.which", return_value="/usr/bin/claude"), patch(
                "ai_evo_skills.ai_usage.subprocess.run", return_value=SimpleNamespace(
                    returncode=0, stdout=json.dumps({"local_command": "usage", "is_error": False,
                                                     "result": result}))) as run:
            status = usage_status("claude", italian=True)
        self.assertIn("sessione corrente: 0% rimanente", status)
        self.assertIn("settimana corrente (tutti i modelli): 33% rimanente", status)
        self.assertIn("si rinnova Dec 3, 7:49pm (Europe/Rome)", status)
        run.assert_called_once_with(
            ["/usr/bin/claude", "-p", "/usage", "--output-format", "json"],
            capture_output=True, text=True, timeout=15, check=False)

    def test_claude_missing_or_nonlocal_response_is_unavailable(self) -> None:
        with patch("ai_evo_skills.ai_usage.shutil.which", return_value=None):
            self.assertIn("unavailable", usage_status("claude", italian=False))
        with patch("ai_evo_skills.ai_usage.shutil.which", return_value="/usr/bin/claude"), patch(
                "ai_evo_skills.ai_usage.subprocess.run", return_value=SimpleNamespace(
                    returncode=0, stdout=json.dumps({"local_command": None, "is_error": False,
                                                     "result": "Current session: 20% used"}))):
            self.assertIn("unavailable", usage_status("claude", italian=False))
