"""Read-only first-level orientation through the public launcher."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

CORE = Path(__file__).resolve().parents[1]
BIN = CORE/'bin/ai-evo-skills'

class RepositoryStatusTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='status-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        subprocess.run(['git', 'init', '-q', str(self.root)], check=True)

    def cli(self, *args):
        return subprocess.run([str(BIN), *args], cwd=self.root, capture_output=True, text=True)

    def initialize(self):
        (self.root/'.ai-evo').symlink_to(CORE)
        result = self.cli('workspace', 'init', '--namespace', 'abc', '--adapter', 'codex')
        self.assertEqual(result.returncode, 0, result.stderr)

    def snapshot(self):
        result = {}
        for path in self.root.rglob('*'):
            info = path.lstat()
            result[str(path.relative_to(self.root))] = (info.st_mode, info.st_mtime_ns,
                str(path.readlink()) if path.is_symlink() else hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None)
        return result

    def test_no_arguments_or_environment_gives_orientation_without_install(self):
        fake = self.root/'core/bin'; fake.mkdir(parents=True)
        shutil.copy2(BIN, fake/'ai-evo-skills')
        result = subprocess.run([str(fake/'ai-evo-skills')], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('status / info', result.stdout)
        self.assertNotIn('error:', result.stderr)
        self.assertFalse((fake.parent/'.venv').exists())

    def test_missing_workspace_is_reported_without_creating_files(self):
        before = self.snapshot()
        result = self.cli('status', '--format', 'json')
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertTrue(any(c['required'] and c['status'] == 'missing' for c in report['checks']))
        self.assertEqual(before, self.snapshot())

    def test_info_alias_and_required_optional_checks_are_read_only(self):
        self.initialize()
        (self.root/'changed.txt').write_text('local work')
        (self.root/'.git/MERGE_HEAD').write_text('0'*40+'\n')
        before = self.snapshot()
        status = self.cli('status', '--format', 'json')
        info = self.cli('info', '--format', 'json')
        self.assertEqual(status.returncode, 0, status.stderr)
        self.assertEqual(info.returncode, 0, info.stderr)
        self.assertEqual(status.stdout, info.stdout)
        report = json.loads(status.stdout)
        checks = {c['id']:c for c in report['checks']}
        self.assertEqual(checks['catalog']['status'], 'ready')
        self.assertFalse(checks['discord-publisher']['required'])
        self.assertNotIn('git', report)
        self.assertNotIn('workflows', report)
        self.assertFalse(any('git status' in action for action in report['next_steps']))
        self.assertEqual(before, self.snapshot())

    def test_required_provider_missing_and_invalid_manifest(self):
        self.initialize()
        manifest = self.root/'.ai-evo-prj/setup.yaml'
        manifest.write_text('version: "1.0"\nsetups:\n  - id: discord-publisher\n    required: true\n')
        report = json.loads(self.cli('status', '--format', 'json').stdout)
        provider = next(c for c in report['checks'] if c['id'] == 'discord-publisher')
        self.assertTrue(provider['required'])
        self.assertEqual(provider['status'], 'missing')
        manifest.write_text('version: "1.0"\nsetups: invalid\n')
        report = json.loads(self.cli('info', '--format', 'json').stdout)
        self.assertEqual(next(c for c in report['checks'] if c['id'] == 'setup-manifest')['status'], 'invalid')

    def test_info_ignores_issue_records_and_rejects_issue_filter(self):
        self.initialize()
        before_info = self.cli('info', '--format', 'json')
        work = self.root/'.ai-evo-work'
        (work/'issue-42').symlink_to(self.root/'missing-issue')
        (work/'archive').symlink_to(self.root/'missing-archive')
        before = self.snapshot()
        result = self.cli('info', '--format', 'json')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(before_info.stdout, result.stdout)
        readable = self.cli('info')
        self.assertNotIn('Recorded workflows', readable.stdout)
        self.assertNotIn('issue-42', readable.stdout)
        self.assertEqual(self.cli('status', '--issue', '42').returncode, 2)
        self.assertEqual(before, self.snapshot())

    def test_stale_mcp_registration_and_secret_redaction(self):
        self.initialize()
        from progression_fixture import write_progression
        write_progression(self.root)
        index = self.root/'.ai-evo-prj/skills/config/conversation-routing.yaml'
        index.write_text('schema_version: 1\n')
        codex = self.root/'.codex'; codex.mkdir(exist_ok=True)
        (codex/'config.toml').write_text('[mcp_servers.ai-evo-human-input]\ncommand="other"\nargs=[]\n')
        directory = self.root/'.ai-evo-work/integrations/connectors/discord'
        directory.mkdir(parents=True, mode=0o700)
        for folder in (directory, directory.parent, directory.parent.parent): folder.chmod(0o700)
        secret = directory/'secrets.json'
        secret.write_text(json.dumps({'schema_version': 1, 'bot_token': 'never-print-this-token'}))
        secret.chmod(0o600)
        before = self.snapshot()
        result = self.cli('status', '--format', 'json')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('never-print-this-token', result.stdout+result.stderr)
        report = json.loads(result.stdout)
        checks = {c['id']:c for c in report['checks']}
        self.assertEqual(checks['human-input-codex']['status'], 'missing')
        self.assertEqual(checks['discord-publisher']['status'], 'ready')
        self.assertEqual(before, self.snapshot())
