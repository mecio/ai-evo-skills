import copy
import json
from pathlib import Path
import unittest
from unittest.mock import patch
import test_command_execution as fixture
from ai_evo_skills.execution import ExecutionError, validate_plan
from ai_evo_skills.output_contract import finalize_current, prepare_result
from ai_evo_skills.recipe_runtime import advance_recipe
from ai_evo_skills.conversation_command_presentation import command_presentations


class CommandFinalizationTest(unittest.TestCase):
    repository = fixture.CommandExecutionTest.repository
    initialize = fixture.CommandExecutionTest.initialize
    run_cli = fixture.CommandExecutionTest.run_cli
    write_command = fixture.CommandExecutionTest.write_command
    project = fixture.CommandExecutionTest.project
    external = fixture.CommandExecutionTest.external
    prepare = fixture.CommandExecutionTest.prepare
    plan = fixture.CommandExecutionTest.plan

    def configure(self,path,schema,template=None,markdown='# Result\n{{ fields }}'):
        interface=self.prepare(path)
        interface.update(execution='references/execution.json',
                         **{'output-template':'references/output.tpl.json','output-markdown':'references/output.md.tpl'})
        fixture.write_interface(path,interface)
        refs=path.parent/'references'
        (refs/'output.schema.json').write_text(json.dumps(schema))
        (refs/'output.tpl.json').write_text(json.dumps(template or {'$value':'${{ steps.command.output }}'}))
        (refs/'output.md.tpl').write_text(markdown)

    def test_cli_current_finalization_preserves_text_and_never_executes(self):
        with self.project() as (root,path,_,_):
            self.configure(path,{'type':'string','x-ai-evo-output-format':'text'},markdown='# Review\n{{ markdown }}')
            plan=self.plan(root)
            self.assertEqual('current',plan['application']['mode'])
            plan['application']['command']=['/does/not/exist']
            raw=b'# Review\r\n\r\nDone.\r\n'
            (root/'plan.json').write_text(json.dumps(plan));(root/'raw').write_bytes(raw)
            result=self.run_cli(root,'runtime','command','finalize','--plan',str(root/'plan.json'),
                                '--input',str(root/'raw'),'--artifacts-dir',str(root/'result'))
            self.assertEqual(0,result.returncode,result.stderr)
            self.assertEqual(raw,(root/'result/native.stdout').read_bytes())
            self.assertEqual(raw.decode(),json.loads((root/'result/output.json').read_text()))
            self.assertIn('Done.',(root/'result/output.discord.md').read_text())
            self.assertEqual('current-ai',json.loads((root/'result/diagnostic.json').read_text())['source'])
            with self.assertRaises(ExecutionError): validate_plan(plan)
            validate_plan(plan,allow_current=True)

    def test_invalid_inputs_outputs_pause_and_render_failure_never_succeed(self):
        with self.project() as (root,path,_,_):
            schema={'type':'object','required':['status'],'properties':{'status':{'enum':['ready','paused']}},
                    'x-ai-evo-stop-statuses':['paused']}
            self.configure(path,schema,markdown='Status: {{ /status }}')
            plan=self.plan(root)
            with patch('ai_evo_skills.output_contract.run_delegated',side_effect=AssertionError('must not execute')):
                for name,raw in [('invalid',b'{}'),('duplicate',b'{"status":"ready","status":"ready"}')]:
                    with self.assertRaises(ExecutionError): finalize_current(plan,raw,root/name)
                    self.assertFalse((root/name/'output.json').exists())
                    self.assertEqual(1,json.loads((root/name/'diagnostic.json').read_text())['exit_code'])
                result,status=finalize_current(plan,b'{"status":"paused"}',root/'paused')
                self.assertEqual(3,status);self.assertTrue(result['paused'])
                self.assertTrue((root/'paused/pause.json').exists())
                bad=copy.deepcopy(plan);bad['with']['unknown']='x'
                with self.assertRaises(ExecutionError):finalize_current(bad,b'{"status":"ready"}',root/'bad-input')
                self.assertFalse((root/'bad-input').exists())
                bad=copy.deepcopy(plan);bad['application']['output_contract']['presentation']['markdown']='{{ /missing }}'
                with self.assertRaises(ExecutionError):finalize_current(bad,b'{"status":"ready"}',root/'bad-render')
                self.assertFalse((root/'bad-render/output.json').exists())
                bad=copy.deepcopy(plan);bad['application']['mode']='delegated'
                with self.assertRaises(ExecutionError):finalize_current(bad,b'{"status":"ready"}',root/'delegated')

    def test_recipe_consumes_compiled_result_without_reapplying_template(self):
        with self.project() as (root,path,_,_):
            template={'wrapped':{'$value':'${{ steps.command.output }}','pointer':'/raw'}}
            self.configure(path,{'type':'object'},template,markdown='{{ fields /wrapped }}')
            response=self.run_cli(root,'runtime','recipe','plan','abc-recipe-flow','--adapter','codex')
            self.assertEqual(0,response.returncode,response.stderr)
            plan=json.loads(response.stdout)
            first=advance_recipe({'plan':plan,'results':[]})['step']
            result,status=finalize_current(first,b'{"raw":{"count":2,"flag":true}}',root/'first')
            self.assertEqual(0,status)
            self.assertEqual({'wrapped':{'count':2,'flag':True}},result['value'])
            second=advance_recipe({'plan':plan,'results':[{'step':'first','status':'succeeded','output':result['wire']}]})
            self.assertEqual(result['wire'],second['step']['with']['value'])
            # Schema-only explicit commands are checked too, without a template.
            changed=copy.deepcopy(plan)
            contract=changed['execution']['steps'][0]['application']['output_contract']
            contract.pop('presentation');contract['schema']={'type':'object','required':['proof']}
            with self.assertRaises(ExecutionError):
                advance_recipe({'plan':changed,'results':[{'step':'first','status':'succeeded','output':'{}'}]})

    def test_verified_ai_presentations_reject_tampering_and_pause(self):
        with self.project() as (root,path,_,_):
            self.configure(path,{'type':'object','required':['status'], 'x-ai-evo-stop-statuses':['paused']},markdown='Status: {{ /status }}')
            plan=self.plan(root);plan['application']['mode']='delegated'
            directory=root/'delivery';step=directory/'step-001';step.mkdir(parents=True)
            (directory/'plan.json').write_text(json.dumps(plan))
            (step/'diagnostic.json').write_text('{"native_exit_code":0,"exit_code":0}')
            def receipt(value):
                raw=json.dumps(value)
                (step/'native.stdout').write_text(raw)
                (directory/'result.json').write_text(json.dumps({'name':'abc-inspect','kind':'cmd','output':raw}))
            receipt({'status':'ready'})
            self.assertEqual(['Status: ready'],command_presentations(directory))
            (step/'native.stdout').write_text('{"status":"other"}')
            self.assertEqual([],command_presentations(directory))
            receipt({'status':'paused'})
            self.assertEqual([],command_presentations(directory))
