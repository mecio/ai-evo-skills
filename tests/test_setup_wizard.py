"""Offline wizard regression tests using real workspace/setup/install commands."""
from dataclasses import replace
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import Mock

from ai_evo_skills.setup_wizard import Choices, Wizard, WizardError, bootstrap

CORE = Path(__file__).resolve().parents[1]

class SetupWizardTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='wizard-')
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.project = self.base/'app'
        self.project.mkdir()
        subprocess.run(['git', 'init', '-q', str(self.project)], check=True)
        self.choices = Choices(self.project, 'empty', 'acme', ('codex', 'claude'),
                               self.base/'catalog', self.base/'work', False,
                               False, False, False, False, False, True, False)

    def test_fresh_rerun_and_later_optional_configuration(self):
        wizard = Wizard(CORE, prompt=lambda _: '', secret=lambda _: 'offline-test-token')
        self.assertEqual(wizard.execute(self.choices), 0)
        for name in ('.ai-evo', '.ai-evo-prj', '.ai-evo-work'):
            self.assertTrue((self.project/name).is_symlink())
        questions = []
        def answer(question):
            questions.append(question)
            if question.startswith('Configure/check Discord'): return 'y'
            if question.startswith('Discord destination'): return '123456789012345678'
            return ''
        wizard.prompt = answer
        second = wizard.collect(self.project)
        self.assertTrue(second.existing)
        self.assertTrue(second.discord)
        self.assertEqual(wizard.execute(second), 0)
        directory = self.base/'work/integrations/connectors/discord'
        originals = {p.name:p.read_bytes() for p in directory.glob('*.json')}
        wizard.secret = Mock(side_effect=AssertionError('Existing token should be reused'))
        self.assertEqual(wizard.execute(second), 0)
        self.assertEqual(originals, {p.name:p.read_bytes() for p in directory.glob('*.json')})
        for label in ('GitHub', 'Discord publisher', 'conversation identities', 'encrypted Discord', 'Start Discord'):
            self.assertTrue(any(label in q for q in questions), label)

    def test_acme_selection_and_customization_protection(self):
        wizard = Wizard(CORE)
        choices = replace(self.choices, catalog='acme', publish=False)
        self.assertEqual(wizard.execute(choices), 0)
        self.assertTrue(list((self.base/'catalog/skills/catalog').glob('**/SKILL.md')))
        self.assertFalse(list((self.project/'.codex/skills').glob('acme-*')))
        self.assertFalse(list((self.project/'.claude/skills').glob('acme-*')))
        skill = next((self.base/'catalog/skills/catalog').glob('**/SKILL.md'))
        skill.write_text(skill.read_text()+'\nLocal customization\n')
        before = skill.read_bytes()
        with self.assertRaises(WizardError):
            wizard.execute(replace(choices, existing=True))
        self.assertEqual(skill.read_bytes(), before)

    def test_public_launcher_completes_interactive_empty_setup(self):
        # Default answers select the local empty scaffold and skip all integrations.
        result = subprocess.run([str(CORE/'bin/ai-evo-skills'), 'core', 'wizard',
                                 '--project-root', str(self.project)], input='\n'*20,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
        self.assertIn('Wizard complete', result.stdout)
        self.assertTrue((self.project/'.ai-evo-skills.yaml').is_file())

    def test_github_reuses_authentication_and_rechecks_after_login(self):
        run = Mock(side_effect=[subprocess.CompletedProcess([], code) for code in (1, 0, 0)])
        Wizard(CORE, run=run).configure_github(self.project)
        self.assertEqual([call.args[0][2] for call in run.call_args_list], ['status', 'login', 'status'])
        run = Mock(return_value=subprocess.CompletedProcess([], 0))
        Wizard(CORE, run=run).configure_github(self.project)
        self.assertEqual(run.call_count, 1)

    def test_conflicting_core_is_preserved_before_install(self):
        other = self.base/'other'; other.mkdir()
        (self.project/'.ai-evo').symlink_to(other)
        with self.assertRaises(WizardError): Wizard(CORE).execute(self.choices)
        self.assertEqual((self.project/'.ai-evo').resolve(), other)
        self.assertFalse((self.base/'catalog').exists())

    def test_bootstrap_refusal_does_not_install(self):
        run = Mock()
        with self.assertRaises(WizardError): bootstrap(self.base, prompt=lambda _: 'n', run=run)
        run.assert_not_called()

    def test_bootstrap_uses_existing_install_command(self):
        def install(command, **kwargs):
            self.assertEqual(command[-2:], ['core', 'install'])
            binaries = self.base/'.venv/bin'
            binaries.mkdir(parents=True)
            for name in ('python', 'ai-evo-skills'): (binaries/name).touch()
            return subprocess.CompletedProcess(command, 0)
        bootstrap(self.base, prompt=lambda _: 'y', run=install)

    def test_invalid_discord_configuration_is_retained(self):
        wizard = Wizard(CORE, prompt=lambda _: '', secret=Mock())
        self.assertEqual(wizard.execute(self.choices), 0)
        wizard.command(self.project, 'workspace', 'setup', '--provider', 'discord-publisher',
                       allowed=(0, 2), interactive=False)
        path = self.base/'work/integrations/connectors/discord/secrets.json'
        path.write_text('{invalid')
        original = path.read_bytes()
        self.assertEqual(wizard.execute(replace(self.choices, existing=True, discord=True)), 2)
        self.assertEqual(path.read_bytes(), original)
        wizard.secret.assert_not_called()

    def test_help_before_environment_install(self):
        (self.base/'bin').mkdir()
        target = self.base/'tooling/src/ai_evo_skills'; target.mkdir(parents=True)
        shutil.copy2(CORE/'bin/ai-evo-skills', self.base/'bin/ai-evo-skills')
        shutil.copy2(CORE/'tooling/src/ai_evo_skills/setup_wizard.py', target/'setup_wizard.py')
        result = subprocess.run([str(self.base/'bin/ai-evo-skills'), 'core', 'wizard', '--help'], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('--project-root', result.stdout)
        self.assertFalse((self.base/'.venv').exists())

    def test_optional_failure_blocks_bridge(self):
        wizard = Wizard(CORE)
        wizard.validate_selection = Mock()
        wizard.command = Mock()
        wizard.configure_discord = Mock(side_effect=WizardError('Invalid configuration'))
        wizard.configure_conversations = Mock()
        result = wizard.execute(replace(self.choices, discord=True, conversations=True, start_bridge=True))
        self.assertEqual(result, 2)
        wizard.configure_conversations.assert_not_called()
        self.assertFalse(any('start' in call.args for call in wizard.command.call_args_list))

if __name__ == '__main__': unittest.main()
