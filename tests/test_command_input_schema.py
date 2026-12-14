import json
import re
import unittest
import yaml
import test_input_contract as fixtures
from ai_evo_skills.input_contract import load_command_inputs, normalize_inputs
from ai_evo_skills.execution import ExecutionError, validate_plan
from ai_evo_skills.recipe_runtime import advance_recipe
from ai_evo_skills.catalog_description import project_catalog_description


class CommandInputSchemaTest(unittest.TestCase):
    repository = fixtures.InputContractTest.repository
    initialize = fixtures.InputContractTest.initialize
    run_cli = fixtures.InputContractTest.run_cli
    write_command = fixtures.InputContractTest.write_command
    project = fixtures.InputContractTest.project
    def external(self, path, prop):
        content = path.read_text()
        match = re.search(r"```yaml ai-evo-interface\n(.*?)\n```", content, re.S)
        interface = yaml.safe_load(match[1])
        interface.pop('inputs')
        interface['input-schema'] = 'references/input.schema.json'
        path.write_text(content[:match.start(1)] + yaml.safe_dump(interface).rstrip() + content[match.end(1):])
        refs = path.parent / 'references'
        refs.mkdir(exist_ok=True)
        schema = {'type':'object', 'additionalProperties':False, 'properties':{'value':prop},
                  'required':[] if 'default' in prop else ['value']}
        (refs/'input.schema.json').write_text(json.dumps(schema))
        return interface

    def test_ai_command_defaults_help_and_plan_use_local_schema(self):
        with self.project() as (root, command, _, _):
            self.external(command, {'type':'integer', 'minimum':1, 'description':'Local count',
                                    'default':2, 'x-ai-evo-codec':'integer'})
            planned = self.run_cli(root, 'runtime','command','plan','abc-inspect','--adapter','codex')
            self.assertEqual(0, planned.returncode, planned.stderr)
            plan = json.loads(planned.stdout)
            self.assertEqual({'value':'2'}, plan['with'])
            self.assertIn('input_contract', plan['application'])
            plan['with']['value'] = '0'
            with self.assertRaises(ExecutionError): validate_plan(plan)
            bad = self.run_cli(root, 'runtime','command','plan','abc-inspect','--adapter','codex','--input','value=wrong')
            self.assertNotEqual(0,bad.returncode)
            help = self.run_cli(root, 'catalog','describe','cmd','abc-inspect','--format','markdown')
            self.assertEqual(0,help.returncode,help.stderr)
            self.assertIn('integer', help.stdout)
            self.assertIn('Local count', help.stdout)
            self.assertIn('Local count', project_catalog_description(root,'cmd','abc-inspect',format='markdown'))

    def test_recipe_resolved_ai_inputs_are_validated_before_handoff(self):
        with self.project() as (root, command, path, recipe):
            self.external(command, {'type':'integer','minimum':1,'description':'Count','x-ai-evo-codec':'integer'})
            recipe['steps'][0]['with']['value']='2'
            path.write_text(yaml.safe_dump(recipe))
            planned=self.run_cli(root,'runtime','recipe','plan','abc-recipe-flow','--adapter','codex')
            self.assertEqual(0,planned.returncode,planned.stderr)
            plan=json.loads(planned.stdout)
            self.assertEqual('ready',advance_recipe({'plan':plan,'results':[]})['status'])
            with self.assertRaisesRegex(ExecutionError, 'input schema violation'):
                advance_recipe({'plan':plan,'results':[{'step':'first','status':'succeeded','output':'0'}]})

    def test_raw_json_transport_and_exclusive_sources(self):
        with self.project() as (_,command,_,_):
            interface=self.external(command, {'type':'object','description':'Payload','x-ai-evo-codec':'json'})
            metadata,contract=load_command_inputs(command,interface)
            raw='{ "key" : 1 }'
            self.assertEqual({'value':{'key':1}},normalize_inputs(contract,{'value':raw}))
            with self.assertRaises(ExecutionError):load_command_inputs(command,{**interface,'inputs':{}})
            for raw in ['{"key":1,"key":2}','NaN','[]']:
                with self.assertRaises(ExecutionError):normalize_inputs(contract,{'value':raw})

    def test_scaffold_creates_the_single_input_source(self):
        with self.project() as (root,_,_,_):
            result=self.run_cli(root,'catalog','create','command','fresh')
            self.assertEqual(0,result.returncode,result.stderr)
            path=root/'.ai-evo-prj/skills/catalog/commands/abc-cmd-fresh/SKILL.md'
            interface=yaml.safe_load(re.search(r"```yaml ai-evo-interface\n(.*?)\n```",path.read_text(),re.S)[1])
            self.assertNotIn('inputs',interface)
            metadata,contract=load_command_inputs(path,interface)
            self.assertEqual({},metadata)
            self.assertEqual({},normalize_inputs(contract,{}))
