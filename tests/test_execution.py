from __future__ import annotations

import json
import copy
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace

import yaml
import test_cli as fixtures
from ai_evo_skills.activity import make_context
from ai_evo_skills.cli import EvoError, review_worktree_directory


class ExecutionTest(unittest.TestCase):
    repository = fixtures.CliIntegrationTest.repository
    initialize = fixtures.CliIntegrationTest.initialize
    add_command = fixtures.CliIntegrationTest.add_command
    run_cli = fixtures.CliIntegrationTest.run_cli

    def test_mapped_review_runs_in_verified_issue_worktree(self):
        with tempfile.TemporaryDirectory() as temporary:
            coordinator = Path(temporary) / "coordinator"
            subprocess.run(["git", "init", "-q", "-b", "main", str(coordinator)], check=True)
            for key, value in (("user.name", "Fixture"), ("user.email", "fixture@example.invalid")):
                subprocess.run(["git", "-C", str(coordinator), "config", key, value], check=True)
            (coordinator / "file.txt").write_text("base\n")
            subprocess.run(["git", "-C", str(coordinator), "add", "file.txt"], check=True)
            subprocess.run(["git", "-C", str(coordinator), "commit", "-qm", "base"], check=True)
            assigned = coordinator / ".sub-worktrees/issues/issue-42/attempt-01"
            assigned.parent.mkdir(parents=True)
            subprocess.run(["git", "-C", str(coordinator), "worktree", "add", "-q", "-b",
                            "issue-42", str(assigned), "main"], check=True)
            context = SimpleNamespace(skill_roles={"review_issue": "abc-review",
                                                   "verify_review": "abc-verify-review",
                                                   "verify_stacked_branch": "abc-verify-branch"},
                                      registry={"abc-review": object(), "abc-verify-review": object(),
                                                "abc-verify-branch": object()})
            step = {"uses": "abc-review", "with": {"working_directory": str(assigned)}}
            self.assertEqual(str(assigned), review_worktree_directory(context, step, str(coordinator)))
            step["uses"] = "abc-verify-review"
            self.assertEqual(str(assigned), review_worktree_directory(context, step, str(coordinator)))
            step["uses"] = "abc-verify-branch"
            self.assertEqual(str(assigned), review_worktree_directory(context, step, str(coordinator)))
            step["with"]["working_directory"] = temporary
            with self.assertRaisesRegex(EvoError, "worktree root"):
                review_worktree_directory(context, step, str(coordinator))
            del context.registry["abc-review"]
            with self.assertRaisesRegex(EvoError, "missing catalog skill"):
                review_worktree_directory(context, step, str(coordinator))

    def command_plan(self, root):
        result = self.run_cli(root, 'runtime', 'command', 'plan', 'abc-inspect', '--adapter', 'codex')
        self.assertEqual(0, result.returncode, result.stderr)
        step = json.loads(result.stdout)
        step["application"]["mode"] = "delegated"
        return step

    def execute(self, root, step, *args, environment=None):
        return subprocess.run(
            fixtures.COMMAND + ['runtime', 'command', 'execute', *args], cwd=root,
            env=environment or fixtures.CLI_ENV, input=json.dumps(step), text=True, capture_output=True,
        )

    def test_complete_schema_rejects_missing_fields_before_spawning(self):
        from ai_evo_skills.execution import ExecutionError, validate_plan
        temporary, root = self.repository()
        with temporary:
            self.initialize(root, 'codex')
            self.add_command(root)
            step = self.command_plan(root)
            validate_plan(step)
            for section in ('application', 'handoff'):
                for field in step[section]:
                    if section == 'handoff' and field == 'recipe_coordinator':
                        continue  # Older resolved plans default to ordinary handoffs.
                    with self.subTest(section=section, field=field):
                        broken = copy.deepcopy(step)
                        del broken[section][field]
                        with self.assertRaises(ExecutionError):
                            validate_plan(broken)
            for section in ('profile', 'session', 'execution_policy'):
                for field in step['application'][section]:
                    with self.subTest(section=section, field=field):
                        broken = copy.deepcopy(step)
                        del broken['application'][section][field]
                        with self.assertRaises(ExecutionError):
                            validate_plan(broken)
            for field, value in (('resume_allowed', False), ('resume_supported', False)):
                broken = copy.deepcopy(step)
                broken['application']['session'][field] = value
                with self.assertRaisesRegex(ExecutionError, 'inconsistent session'):
                    validate_plan(broken)
            step['application']['command'] = [sys.executable, '-c', 'print("must not execute")']
            del step['application']['profile']
            result = self.execute(root, step)
            self.assertNotEqual(0, result.returncode)
            self.assertEqual('', result.stdout)
            self.assertIn('invalid execution plan', result.stderr)

    def test_session_translation_and_resume_authorization(self):
        temporary, root = self.repository()
        with temporary:
            self.initialize(root, 'codex')
            self.add_command(root)
            profile_path = root / '.ai-evo-prj/skills/config/effort-profiles/abc-default.yaml'
            profile = yaml.safe_load(profile_path.read_text())
            for reuse in ('never', 'correction-only', 'always'):
                with self.subTest(reuse=reuse):
                    profile['execution']['reuse-session'] = reuse
                    profile_path.write_text(yaml.safe_dump(profile))
                    step = self.command_plan(root)
                    self.assertEqual(reuse == 'never', '--ephemeral' in step['application']['cli_arguments'])
                    self.assertEqual(reuse, step['application']['session']['reuse'])
                    step['application']['command'] = [sys.executable, '-c', 'import sys; print(sys.argv[1:])']
                    denied = self.execute(root, step, '--resume-session', 'test-session')
                    self.assertEqual(reuse == 'always', denied.returncode == 0)
                    resumed = self.execute(root, step, '--resume-session', 'test-session', '--correction')
                    self.assertEqual(reuse != 'never', resumed.returncode == 0)
                    if reuse != 'never':
                        self.assertIn("'resume', 'test-session', '-'", resumed.stdout)

    def test_handoff_uses_snapshot_and_blocks_second_planning(self):
        temporary, root = self.repository()
        with temporary:
            self.initialize(root, 'codex')
            self.add_command(root)
            launcher = str(root / '.ai-evo/bin/ai-evo-skills')
            for operation in (['command', 'plan', 'abc-inspect', '--adapter', 'codex'],
                              ['recipe', 'plan', 'abc-missing', '--adapter', 'codex'],
                              ['recipe', 'advance'],
                              ['recipe', 'recover', '--source-state', 'missing', '--plan', 'missing', '--inspect'],
                              ['command', 'execute']):
                with self.subTest(operation=operation):
                    launcher_guard = subprocess.run(
                        [launcher, 'runtime', *operation], cwd=root,
                        env={**fixtures.CLI_ENV, 'AI_EVO_EXECUTION_HANDOFF': 'resolved'},
                        text=True, capture_output=True,
                    )
                    self.assertNotEqual(0, launcher_guard.returncode)
                    self.assertIn('handoff is already resolved', launcher_guard.stderr)
            step = self.command_plan(root)
            forged = copy.deepcopy(step)
            forged['handoff']['recipe_coordinator'] = True
            from ai_evo_skills.execution import ExecutionError, validate_plan
            with self.assertRaisesRegex(ExecutionError, 'does not match the command metadata'):
                validate_plan(forged)
            step['activity'] = make_context(
                42, 'issue-42/attempt-01/direct', None, None, step['command']
            )
            # Removing the catalog proves execute does not invoke the planner again.
            Path(step['skill_path']).unlink()
            probe = '''import json, os, subprocess, sys
payload = json.load(sys.stdin)
assert payload['plan']['handoff']['allow_planning'] is False
assert payload['plan']['handoff']['planning']['command'] == 'resolved'
assert payload['plan']['activity']['issue'] == 42
assert payload['plan']['activity']['session'] == 'issue-42/attempt-01/direct'
assert os.getcwd() == payload['plan']['application']['working_directory']
assert os.environ['AI_EVO_EXECUTION_HANDOFF'] == 'resolved'
for operation in ('command', 'recipe'):
    result = subprocess.run([sys.executable, '-m', 'ai_evo_skills.cli', 'runtime', operation,
                             'plan', 'abc-inspect', '--adapter', 'codex'],
                            capture_output=True, text=True)
    assert result.returncode != 0
    assert 'handoff is already resolved' in result.stderr, result.stderr
print('executed without replanning')
'''
            step['application']['command'] = [sys.executable, '-c', probe]
            result = self.execute(root, step)
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertIn('executed without replanning', result.stdout)
            step['with'] = {'target': {'type': 'ai-evo-step-output', 'step': 'previous'}}
            result = self.execute(root, step)
            self.assertNotEqual(0, result.returncode)
            self.assertIn('resolve all step output references', result.stderr)

    def test_recipe_coordinator_scope_allows_runtime_and_stays_out_of_children(self):
        temporary, root = self.repository()
        with temporary:
            self.initialize(root, 'codex')
            self.add_command(root)
            skill = root / '.ai-evo-prj/skills/catalog/commands/abc-inspect/SKILL.md'
            skill.write_text(skill.read_text().replace(
                'ai-evo-recipe-only: false',
                'ai-evo-recipe-only: false\n  ai-evo-recipe-coordinator: true',
            ))
            step = self.command_plan(root)
            self.assertIs(True, step['handoff']['recipe_coordinator'])
            probe = '''import json, os, subprocess, sys
payload = json.load(sys.stdin)
assert payload['execution_scope'] == 'recipe-coordinator'
assert os.environ['AI_EVO_EXECUTION_HANDOFF'] == 'resolved'
assert os.environ['AI_EVO_EXECUTION_SCOPE'] == 'recipe-coordinator'
base = ['.ai-evo/bin/ai-evo-skills', 'runtime']
for operation in (['recipe', 'plan', 'abc-missing', '--adapter', 'codex'],
                  ['recipe', 'advance'],
                  ['recipe', 'recover', '--source-state', 'missing', '--plan', 'missing', '--inspect'],
                  ['command', 'execute']):
    result = subprocess.run(base + operation, capture_output=True, text=True, input='{}')
    assert 'handoff is already resolved' not in result.stderr, result.stderr
result = subprocess.run(base + ['command', 'plan', 'abc-inspect', '--adapter', 'codex'],
                        capture_output=True, text=True)
assert 'handoff is already resolved' in result.stderr, result.stderr
child = payload['plan']
child['handoff']['recipe_coordinator'] = False
child['application']['command'] = [sys.executable, '-c', ''' + repr('''import json, os, subprocess, sys
payload = json.load(sys.stdin)
assert 'execution_scope' not in payload
assert os.environ['AI_EVO_EXECUTION_HANDOFF'] == 'resolved'
assert 'AI_EVO_EXECUTION_SCOPE' not in os.environ
for operation in (['recipe', 'plan', 'abc-missing', '--adapter', 'codex'],
                  ['recipe', 'advance'], ['command', 'execute']):
    result = subprocess.run(['.ai-evo/bin/ai-evo-skills', 'runtime', *operation],
                            capture_output=True, text=True, input='{}')
    assert 'handoff is already resolved' in result.stderr, result.stderr
print('child isolated')''') + ''']
result = subprocess.run(base + ['command', 'execute'], input=json.dumps(child),
                        capture_output=True, text=True)
assert result.returncode == 0, result.stderr
assert 'child isolated' in result.stdout
print('coordinator allowed')
'''
            step['application']['command'] = [sys.executable, '-c', probe]
            result = subprocess.run(
                [str(root / '.ai-evo/bin/ai-evo-skills'), 'runtime', 'command', 'execute'],
                cwd=root, env=fixtures.CLI_ENV, input=json.dumps(step),
                text=True, capture_output=True,
            )
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertIn('coordinator allowed', result.stdout)

    def test_recipe_handoff_preserves_sequence_outputs_and_failure(self):
        temporary, root = self.repository()
        with temporary:
            self.initialize(root, 'codex', 'claude')
            self.add_command(root)
            skill = root / '.ai-evo-prj/skills/catalog/commands/abc-inspect/SKILL.md'
            second = skill.parent.parent / 'abc-verify/SKILL.md'
            second.parent.mkdir()
            second.write_text(fixtures.VALID_COMMAND.replace('abc-inspect', 'abc-verify').replace('inputs: {}', 'inputs:\n  review:\n    description: Prior result\n    required: true'))
            recipe = root / '.ai-evo-prj/skills/catalog/recipes/abc-recipe-flow'
            recipe.mkdir()
            (recipe / 'SKILL.md').write_text(fixtures.VALID_FLOW_SKILL)
            (recipe / 'recipe.yaml').write_text(yaml.safe_dump({
                'version': '1.0', 'name': 'abc-recipe-flow', 'inputs': {},
                'steps': [{'id': 'review', 'uses': 'abc-inspect', 'executor': 'claude'}, {'id': 'verify', 'uses': 'abc-verify', 'executor': 'codex', 'with': {'review': '${{ steps.review.output }}'}}],
                'outputs': {'result': {'value': '${{ steps.verify.output }}'}},
            }))
            result = self.run_cli(root, 'runtime', 'recipe', 'plan', 'abc-recipe-flow', '--adapter', 'codex')
            self.assertEqual(0, result.returncode, result.stderr)
            steps = json.loads(result.stdout)['execution']['steps']
            self.assertEqual(['claude', 'codex'], [s['application']['executor'] for s in steps])
            for step in steps:
                self.assertEqual('resolved', step['handoff']['planning']['recipe'])
                self.assertIs(False, step['handoff']['recipe_coordinator'])
                self.assertEqual({'workspace': 'read-only', 'network': 'disabled'}, step['application']['execution_policy'])
            steps[0]['application']['command'] = [sys.executable, '-c',
                'import os,subprocess,sys; assert "AI_EVO_EXECUTION_SCOPE" not in os.environ; '
                'r=subprocess.run([sys.executable,"-m","ai_evo_skills.cli","runtime","recipe","advance"],capture_output=True,text=True); '
                'assert "handoff is already resolved" in r.stderr; print("review result")']
            first = self.execute(root, steps[0], environment={**fixtures.CLI_ENV,
                'AI_EVO_EXECUTION_HANDOFF': 'resolved', 'AI_EVO_EXECUTION_SCOPE': 'recipe-coordinator'})
            self.assertEqual(0, first.returncode, first.stderr)
            invalid = copy.deepcopy(steps[0])
            invalid['handoff']['recipe_coordinator'] = True
            from ai_evo_skills.execution import ExecutionError, validate_plan
            with self.assertRaisesRegex(ExecutionError, 'recipe steps cannot claim'):
                validate_plan(invalid)
            steps[1]['with']['review'] = first.stdout.strip()
            steps[1]['application']['command'] = [sys.executable, '-c', 'import json,sys; assert json.load(sys.stdin)["plan"]["with"]["review"] == "review result"; sys.exit(17)']
            second = self.execute(root, steps[1])
            self.assertEqual(17, second.returncode)
