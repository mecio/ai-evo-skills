import json
import io
from pathlib import Path
import tempfile
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace
from unittest.mock import patch
from ai_evo_skills.conversation_skill_runner import (_execute_step, _record_analysis_transition,
                                                     _record_worklog_transition, execute_resolved_recipe)
from ai_evo_skills.cli import cmd_command_execute

class RecipePauseTest(unittest.TestCase):
    def test_analysis_record_uses_mapped_host_script_only_for_ready(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            scripts = root / 'scripts'
            scripts.mkdir()
            script = scripts / 'record-analysis'
            script.write_text('''#!/usr/bin/env python3
import json, sys
from pathlib import Path
data = json.load(sys.stdin)
Path('called.json').write_text(json.dumps(data))
print(json.dumps({'schema_version': 1, 'issue_number': data['issue']['number']}))
''')
            script.chmod(0o700)
            context = SimpleNamespace(
                project=root,
                skill_roles={'issue_analysis_record': 'project-record-analysis'},
                registry={'project-record-analysis': object()},
                capability_roles={'issue_analysis_record': 'project.analysis-record'},
                capabilities={'project.analysis-record': {
                    'script': 'record-analysis', 'operation': 'record', 'arguments': True,
                }},
            )
            output_schema = {'type': 'object', 'additionalProperties': False,
                             'required': ['schema_version', 'issue_number'], 'properties': {
                                 'schema_version': {'const': 1}, 'issue_number': {'type': 'integer'}}}
            step = {'uses': 'project-record-analysis', 'with': {
                'session_name': 'issue-42/attempt-01/02-analyze-attempt-01',
                'analysis': json.dumps({'status': 'ready', 'issue': {'number': 42}}),
            }, 'application': {'working_directory': str(root), 'execution_policy': {
                'workspace': 'read-write', 'network': 'disabled',
                'capabilities': ['project.analysis-record'],
            }, 'output_contract': {'schema': output_schema}}}
            with patch('ai_evo_skills.cli.validated_context', return_value=context):
                recorded = json.loads(_record_analysis_transition({'status': 'ready', 'step': step}, 10))
                self.assertEqual(42, recorded['issue_number'])
                self.assertEqual(42, json.loads((root / 'called.json').read_text())['issue']['number'])
                (root / 'called.json').unlink()
                step['with']['analysis'] = json.dumps({'status': 'user-decision-required', 'issue': {'number': 42}})
                with self.assertRaisesRegex(RuntimeError, 'only a ready analysis'):
                    _record_analysis_transition({'status': 'ready', 'step': step}, 10)
                self.assertFalse((root / 'called.json').exists())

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
                with self.assertRaisesRegex(RuntimeError, 'output delivery failed'):
                    _execute_step(step, directory, 1, 30)
                diagnostic.unlink()
                with self.assertRaisesRegex(RuntimeError, 'output delivery failed'):
                    _execute_step(step, directory, 1, 30)
                diagnostic.write_text(json.dumps({'code': 'native-execution-failed',
                                                  'native_exit_code': 13, 'exit_code': 13}))
                with self.assertRaisesRegex(RuntimeError, 'output delivery failed'):
                    _execute_step(step, directory, 1, 30)

    def test_invalid_output_reports_original_schema_violation_without_delivery_recovery(self):
        schema = {'type': 'object', 'additionalProperties': False,
                  'properties': {'layer_id': {'type': 'string'}}}
        step = {'application': {'mode': 'delegated', 'output_contract': {'schema': schema}}}
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            artifacts = directory / 'step-001'
            artifacts.mkdir()
            (artifacts / 'diagnostic.json').write_text(json.dumps({
                'code': 'invalid-output', 'native_exit_code': 0, 'exit_code': 1}))
            (artifacts / 'native.stdout').write_text('```json\n{"layer_id":null}\n```\n')
            original = 'runtime command execute failed: output schema violation at /layer_id: None is not of type string'
            with patch('ai_evo_skills.conversation_skill_runner._call',
                       side_effect=RuntimeError(original)) as call, \
                 patch('ai_evo_skills.output_contract.recover_failed_delivery') as recover:
                with self.assertRaisesRegex(RuntimeError, 'output schema violation at /layer_id'):
                    _execute_step(step, directory, 1, 30)
                call.assert_called_once()
                recover.assert_not_called()

    def test_declared_pause_is_forwarded_to_recipe_instead_of_output_recovery(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            artifacts = directory / 'step-001'
            artifacts.mkdir()
            (artifacts / 'diagnostic.json').write_text(json.dumps({'code': 'command-paused'}))
            (artifacts / 'pause.json').write_text(json.dumps({
                'status': 'user-decision-required', 'questions': ['Choose one behavior.']}))
            step = {'application': {'mode': 'delegated', 'output_contract': {
                'schema': {'type': 'object', 'x-ai-evo-stop-statuses': ['user-decision-required']}}}}
            with patch('ai_evo_skills.conversation_skill_runner._call',
                       side_effect=RuntimeError('native command paused')):
                with self.assertRaisesRegex(RuntimeError, 'command paused'):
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
        self.assertEqual('saved', output.getvalue())
        record.assert_called_once_with({'status': 'ready', 'step': step}, 30)

    def test_conversation_command_routes_mapped_analysis_writer_to_host(self):
        step = {'uses': 'project-record-analysis', 'application': {}}
        output = io.StringIO()
        context = SimpleNamespace(skill_roles={'issue_analysis_record': 'project-record-analysis'})
        with patch('ai_evo_skills.cli.sys.stdin', io.StringIO(json.dumps(step))), \
             patch('ai_evo_skills.cli.validate_plan'), \
             patch('ai_evo_skills.cli.validated_context', return_value=context), \
             patch('ai_evo_skills.conversation_skill_runner._record_analysis_transition',
                   return_value='{"issue_number":42}') as record, redirect_stdout(output):
            cmd_command_execute(SimpleNamespace(conversation_origin=True, timeout=30))
        self.assertEqual('{"issue_number":42}\n', output.getvalue())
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
                self.assertEqual(json.dumps(transition) + '\n',
                                 _record_worklog_transition(transition, 10))
                recorder.write_text('#!/usr/bin/env python3\nimport sys,json\nsys.stdout.buffer.write(json.load(sys.stdin)["step"]["with"]["output"].encode("utf-8"))\n')
                transition['step']['with']['output'] = '  verified\r\n\n'
                self.assertEqual('  verified\r\n\n', _record_worklog_transition(transition, 10))
                transition['step']['application']['execution_policy']['capabilities'] = []
                with self.assertRaisesRegex(RuntimeError, 'does not grant'):
                    _record_worklog_transition(transition, 10)

    def test_external_runner_stops_before_checkpoint_and_preserves_reason(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory=Path(temporary)
            step={'id':'implement_issue'}
            pause={'status':'clarification-required','reason':'missing dependency','response':'Choose base'}
            def execute(step,directory,index,timeout,*,allow_current=False):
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

    def test_guarded_journal_resume_executes_only_direct_suffix(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory=Path(temporary)
            prefix=[{'step':'correct_implementation','status':'succeeded','output':'corrected'},
                    {'step':'checkpoint_correction','status':'succeeded','output':'corrected'}]
            step={'id':'publish_branch','uses':'project-push',
                  'application':{'script_execution':{'capability':'project.branch-push'},
                                 'execution_policy':{'network':'enabled'}}}
            plan={'recipe':'project-recipe-correction','execution':{'steps':[{}, {}, step]}}
            recovery={'suffix_policy':'guarded-script','source':{'plan':plan,'results':prefix},
                      'dependencies':{'source':'verified'},'expected_steps':[
                          'correct_implementation','checkpoint_correction'],
                      'next_step':'publish_branch'}
            def advance(arguments, supplied=None):
                self.assertEqual(('runtime','recipe','advance'),arguments)
                return json.dumps({'status':'ready','step':step} if len(supplied['results'])==2 else
                                  {'status':'complete','output':'finished'})
            with patch('ai_evo_skills.recipe_runtime.validate_recipe_snapshot'), \
                 patch('ai_evo_skills.recovery.evidence_template',return_value={'checks':[]}), \
                 patch('ai_evo_skills.recovery.recover_prefix',return_value=(
                     {'results':prefix},{'next_step':'publish_branch'})), \
                 patch('ai_evo_skills.cli.validated_context',return_value=SimpleNamespace()), \
                 patch('ai_evo_skills.cli.catalog_skill_role',return_value='project-save'), \
                 patch('ai_evo_skills.conversation_skill_runner._call',side_effect=advance) as calls, \
                 patch('ai_evo_skills.conversation_skill_runner._execute_step',return_value='pushed') as execute:
                output=execute_resolved_recipe(plan['recipe'],'codex',{},directory,30,
                                               recovery=recovery,verify_recovery=lambda:{'ready':True})
            self.assertEqual('finished',output)
            self.assertEqual(2,calls.call_count,'the preserved plan must not be replanned')
            execute.assert_called_once()
            self.assertEqual('publish_branch',execute.call_args.args[0]['id'])
            self.assertEqual(['correct_implementation','checkpoint_correction'],
                             [entry['step'] for entry in json.loads(
                                 (directory/'results.json').read_text())['results'][:2]])
