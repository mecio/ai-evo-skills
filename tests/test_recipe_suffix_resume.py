"""A paused final command may reuse only its verified original recipe prefix."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ai_evo_skills.recipe_suffix_resume import load
from ai_evo_skills.conversation_skill_runner import execute_resolved_recipe


class RecipeSuffixResumeTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / '.ai-evo').mkdir()
        previous = Path.cwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, previous)
        self.work = self.root / '.ai-evo-work'
        self.issue = self.work / 'issue-42'
        self.source = self.issue / 'conversations/artifacts/original'
        self.source.mkdir(parents=True)
        self.session = 'issue-42/attempt-01/01-refine-attempt-01'
        self.checkpoint = self.work / self.session / 'session.json'
        self.checkpoint.parent.mkdir(parents=True)
        (self.issue / 'attempt-01').mkdir(exist_ok=True)
        self.plan = {'recipe': 'demo-recipe-refine', 'profile': {'adapter': 'claude'},
                     'execution': {'steps': [
                         {'id': 'refine', 'with': {'worklog_session_name': self.session},
                          'application': {'output_contract': {'schema': {'x-ai-evo-output-format': 'text'}}}},
                         {'id': 'record_base', 'with': {},
                          'application': {'output_contract': {'schema': {}}}}]}}
        self.prefix = [{'step': 'refine', 'status': 'succeeded', 'output': 'original analysis'}]
        self.records = [*self.prefix, {'step': 'record_base', 'status': 'failed', 'exit_code': 3}]
        self.write(self.source / 'plan.json', self.plan)
        self.write(self.source / 'results.json', {'results': self.records})
        first = self.source / 'step-001'; first.mkdir()
        self.write(first / 'output.json', 'original analysis')
        self.write(self.checkpoint, {'session_name': self.session, 'recipe_name': 'demo-recipe-refine',
                         'status': 'completed', 'entries': [{'output_sha256': hashlib.sha256(b'original analysis').hexdigest()}]})
        step = self.source / 'step-002'; step.mkdir()
        self.write(step / 'diagnostic.json', {'code': 'command-paused', 'exit_code': 3})
        self.write(step / 'pause.json', {'status': 'input-required'})
        (step / 'output.json').write_bytes((step / 'pause.json').read_bytes())
        self.ready = {'status': 'ready', 'step': self.plan['execution']['steps'][-1]}

    @staticmethod
    def write(path, value):
        path.write_text(json.dumps(value), encoding='utf-8')

    def checked(self):
        with (patch('ai_evo_skills.recipe_suffix_resume.validate_recipe_snapshot'),
              patch('ai_evo_skills.recipe_suffix_resume.advance_recipe', return_value=self.ready),
              patch('ai_evo_skills.recipe_suffix_resume.decode_result', return_value={'status': 'input-required'})):
            return load(self.root, self.source, issue=42, recipe='demo-recipe-refine', adapter='claude')

    def test_original_plan_prefix_session_and_attempt_are_required(self):
        plan, prefix, session = self.checked()
        self.assertEqual(self.plan, plan)
        self.assertEqual(self.prefix, prefix)
        self.assertEqual(self.session, session)
        self.write(self.source / 'step-001/output.json', 'changed analysis')
        with self.assertRaisesRegex(ValueError, 'original command artifact'):
            self.checked()
        self.write(self.source / 'step-001/output.json', 'original analysis')
        self.write(self.checkpoint, {'session_name': self.session, 'recipe_name': 'demo-recipe-refine',
                         'status': 'completed', 'entries': [{'output_sha256': '0' * 64}]})
        with self.assertRaisesRegex(ValueError, 'does not match'):
            self.checked()
        self.write(self.checkpoint, {'session_name': self.session, 'recipe_name': 'demo-recipe-refine',
                         'status': 'completed', 'entries': [{'output_sha256': hashlib.sha256(b'original analysis').hexdigest()}]})
        (self.issue / 'attempt-02').mkdir()
        with self.assertRaisesRegex(ValueError, 'attempt changed'):
            self.checked()

    def test_runner_executes_only_paused_final_command(self):
        self.plan['execution']['steps'][-1]['application']['mode'] = 'current'
        self.write(self.source / 'plan.json', self.plan)
        destination = self.issue / 'conversations/artifacts/resumed'
        destination.mkdir()
        transitions = [self.ready, {'status': 'complete', 'output': '{"status":"ready"}'}]
        def core_call(arguments, **kwargs):
            self.assertEqual(('runtime', 'recipe', 'advance'), arguments)
            self.assertEqual(self.prefix if transitions[0]['status'] == 'ready' else
                             [*self.prefix, {'step': 'record_base', 'status': 'succeeded', 'output': '{}'}],
                             kwargs['supplied']['results'])
            return json.dumps(transitions.pop(0))
        with (patch('ai_evo_skills.recipe_suffix_resume.validate_recipe_snapshot'),
              patch('ai_evo_skills.recipe_suffix_resume.advance_recipe', return_value=self.ready),
              patch('ai_evo_skills.recipe_suffix_resume.decode_result', return_value={'status': 'input-required'}),
              patch('ai_evo_skills.conversation_skill_runner._call', side_effect=core_call),
              patch('ai_evo_skills.cli.validated_context', return_value=object()),
              patch('ai_evo_skills.cli.catalog_skill_role', return_value='save-command'),
              patch('ai_evo_skills.conversation_skill_runner._execute_step', return_value='{}') as run,
              patch.dict(os.environ, {'AI_EVO_HUMAN_ADAPTER': 'claude'})):
            output = execute_resolved_recipe('demo-recipe-refine', 'claude', {}, destination, 30,
                         resume_source={'artifacts': str(self.source), 'issue': 42})
        self.assertEqual('{"status":"ready"}', output)
        self.assertEqual('record_base', run.call_args.args[0]['id'])
        self.assertTrue(run.call_args.kwargs['allow_current'])
        self.assertEqual(1, run.call_count)

    def test_host_worklog_result_uses_durable_checkpoint_without_step_artifact(self):
        self.plan['execution']['steps'][0]['application']['execution'] = {
            'kind': 'host', 'handler': 'save_worklog_output'}
        self.write(self.source / 'plan.json', self.plan)
        (self.source / 'step-001/output.json').unlink()
        _, prefix, session = self.checked()
        self.assertEqual(self.prefix, prefix)
        self.assertEqual(self.session, session)
