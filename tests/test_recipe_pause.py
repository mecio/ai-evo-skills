import json
import io
from pathlib import Path
import tempfile
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest.mock import patch
from ai_evo_skills.conversation_skill_runner import _execute_step, _record_worklog_transition, execute_resolved_recipe
from ai_evo_skills.cli import cmd_command_execute

class RecipePauseTest(unittest.TestCase):
    def test_host_recovers_valid_native_output_when_only_delivery_failed(self):
        schema = {'type': 'object', 'additionalProperties': False,
                  'required': ['branch'], 'properties': {'branch': {'type': 'string'}}}
        step = {'application': {'mode': 'delegated', 'output_contract': {'schema': schema}}}
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            artifacts = directory / 'step-001'
            artifacts.mkdir()
            (artifacts / 'native.stdout').write_text('```json\n{"branch":"issue-42"}\n```\n')
            diagnostic = artifacts / 'diagnostic.json'
            diagnostic.write_text(json.dumps({'code': 'output-delivery-failed',
                                              'native_exit_code': 0, 'exit_code': 1}))
            with patch('ai_evo_skills.conversation_skill_runner._call',
                       side_effect=RuntimeError('output delivery failed')) as call:
                self.assertEqual({'branch': 'issue-42'}, json.loads(_execute_step(step, directory, 1, 30)))
                self.assertEqual(1, call.call_count)
                diagnostic.write_text(json.dumps({'code': 'execution-timeout',
                                                  'native_exit_code': None, 'exit_code': 124}))
                with self.assertRaisesRegex(Exception, 'completed native command'):
                    _execute_step(step, directory, 1, 30)

    def test_conversation_command_records_mapped_worklog_without_delegation(self):
        step = {'uses': 'project-save', 'application': {}}
        output = io.StringIO()
        context = SimpleNamespace(skill_roles={'save_worklog_output': 'project-save'})
        with patch('ai_evo_skills.cli.sys.stdin', io.StringIO(json.dumps(step))), \
             patch('ai_evo_skills.cli.validate_plan'), \
             patch('ai_evo_skills.cli.validated_context', return_value=context), \
             patch('ai_evo_skills.conversation_skill_runner._record_worklog_transition',
                   return_value='saved') as record, redirect_stdout(output):
            cmd_command_execute(SimpleNamespace(conversation_origin=True, timeout=30))
        self.assertEqual('saved\n', output.getvalue())
        record.assert_called_once_with({'status': 'ready', 'step': step}, 30)

    def test_records_mapped_worklog_transition_on_host(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            scripts = root / 'scripts'
            scripts.mkdir()
            recorder = scripts / 'record-worklog'
            recorder.write_text('#!/usr/bin/env python3\nimport sys\nprint(sys.stdin.read())\n')
            recorder.chmod(0o700)
            context = SimpleNamespace(
                project=root,
                skill_roles={'save_worklog_output': 'project-save'},
                registry={'project-save': object()},
                capability_roles={'worklog_record': 'project.worklog-record'},
                capabilities={'project.worklog-record': {
                    'script': 'record-worklog', 'operation': 'record', 'arguments': True,
                }},
            )
            transition = {'status': 'ready', 'step': {
                'id': 'save_result', 'uses': 'project-save',
                'application': {'working_directory': str(root), 'execution_policy': {
                    'workspace': 'read-write', 'network': 'disabled',
                    'capabilities': ['project.worklog-record'],
                }},
                'with': {'output': 'verified'},
            }}
            with patch('ai_evo_skills.cli.validated_context', return_value=context):
                self.assertEqual(json.dumps(transition),
                                 _record_worklog_transition(transition, 10))
                transition['step']['application']['execution_policy']['capabilities'] = []
                with self.assertRaisesRegex(RuntimeError, 'does not grant'):
                    _record_worklog_transition(transition, 10)

    def test_external_runner_stops_before_checkpoint_and_preserves_reason(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory=Path(temporary)
            step={'id':'implement_issue'}
            pause={'status':'clarification-required','reason':'missing dependency','response':'Choose base'}
            def execute(step,directory,index,timeout):
                path=directory/f'step-{index:03d}'
                path.mkdir()
                (path/'pause.json').write_text(json.dumps(pause))
                (path/'diagnostic.json').write_text(json.dumps({'code':'command-paused'}))
                raise RuntimeError('command paused')
            with patch('ai_evo_skills.conversation_skill_runner._call', side_effect=[
                '{}',json.dumps({'status':'ready','step':step})]) as call, \
                 patch('ai_evo_skills.conversation_skill_runner._execute_step',side_effect=execute):
                result=json.loads(execute_resolved_recipe('recipe','codex',{},directory,30))
            self.assertEqual('paused',result['status'])
            self.assertEqual(pause,result['output'])
            self.assertEqual(2,call.call_count)
            records=json.loads((directory/'results.json').read_text())['results']
            self.assertEqual([{'step':'implement_issue','status':'failed','exit_code':3}],records)
