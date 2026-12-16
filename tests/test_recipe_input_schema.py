import json
from pathlib import Path
import tempfile
import unittest
import yaml

import test_cli as cli
import test_input_contract as inputs
import test_recipe_foreach as foreach
from ai_evo_skills.execution import ExecutionError
from ai_evo_skills.input_contract import load_recipe_inputs, normalize_inputs
from ai_evo_skills.recipe_runtime import advance_recipe


class RecipeInputSchemaTest(unittest.TestCase):
    repository = cli.CliIntegrationTest.repository
    run_cli = cli.CliIntegrationTest.run_cli
    write_command = inputs.InputContractTest.write_command
    project = inputs.InputContractTest.project

    def initialize(self, root, *adapters):
        cli.CliIntegrationTest.initialize(self, root, *adapters)
        (root/'.ai-evo-prj/skills/catalog/recipe-input-glossary.yaml').unlink(missing_ok=True)

    def external(self, path, data, props, required=(), **constraints):
        schema={'type':'object','additionalProperties':False,'properties':props,'required':list(required),**constraints}
        (path.parent/'references').mkdir(exist_ok=True)
        (path.parent/'references/input.schema.json').write_text(json.dumps(schema))
        data.pop('inputs', None);data['input-schema']='references/input.schema.json'
        path.write_text(yaml.safe_dump(data))
        return schema

    def test_external_schema_drives_defaults_help_and_validation_without_changing_wire_values(self):
        with self.project() as (root,_,path,data):
            props={'target':{'type':'string','enum':['main','other'],'description':'Local target','default':'main'},
                   'flag':{'type':'boolean','x-ai-evo-codec':'boolean','description':'Flag','default':False},
                   'count':{'type':'integer','minimum':1,'x-ai-evo-codec':'integer','description':'Count','default':2},
                   'payload':{'type':'object','x-ai-evo-codec':'json','description':'Payload','default':{'value':1}}}
            self.external(path,data,props)
            result=self.run_cli(root,'runtime','recipe','plan','abc-recipe-flow','--adapter','codex','--input','payload={ "value" : 2 }')
            self.assertEqual(0,result.returncode,result.stderr)
            plan=json.loads(result.stdout)
            check=plan['execution']['steps'][0]['input_checks'][0]
            self.assertEqual({'target':'main','flag':'false','count':'2','payload':'{ "value" : 2 }'},check['with'])
            self.assertEqual('ready',advance_recipe({'plan':plan,'results':[]})['status'])
            help=self.run_cli(root,'catalog','describe','recipe','abc-recipe-flow','--format','markdown')
            self.assertEqual(0,help.returncode,help.stderr);self.assertIn('| flag | boolean | no |',help.stdout)
            for token in ['count=0','flag=yes','payload={"value":1,"value":2}','target=unknown']:
                invalid=self.run_cli(root,'runtime','recipe','plan','abc-recipe-flow','--adapter','codex','--input',token)
                self.assertNotEqual(0,invalid.returncode,token)

    def test_file_boundaries_defaults_and_exclusive_sources(self):
        with self.project() as (root,_,path,data):
            props={'target':{'type':'integer','minimum':1,'description':'Target','default':0,'x-ai-evo-codec':'integer'}}
            self.external(path,data,props)
            with self.assertRaises(ExecutionError):load_recipe_inputs(path,data)
            props['target']['default']=1;self.external(path,data,props)
            with self.assertRaises(ExecutionError):load_recipe_inputs(path,{**data,'inputs':{}})
            for name in ['../input.json','references/../../input.json']:
                with self.assertRaises(ExecutionError):load_recipe_inputs(path,{**data,'input-schema':name})
            schema_path=path.parent/'references/input.schema.json';schema_path.unlink();schema_path.symlink_to(path)
            with self.assertRaises(ExecutionError):load_recipe_inputs(path,data)

    def test_empty_sentinel_is_explicit_and_never_weakens_other_values(self):
        with self.project() as (_,_,path,data):
            props={'payload':{'anyOf':[{'type':'object'},{'const':''}], 'description':'Optional JSON',
                              'default':'','x-ai-evo-codec':'json','x-ai-evo-allow-empty':True}}
            self.external(path,data,props);metadata,contract=load_recipe_inputs(path,data)
            self.assertEqual('',metadata['payload']['default'])
            self.assertEqual({'payload':''},normalize_inputs(contract,{'payload':''}))
            for raw in ['garbage','null','NaN']:
                with self.assertRaises(ExecutionError):normalize_inputs(contract,{'payload':raw})

    def test_resolver_inputs_and_output_are_checked_before_recipe_effects(self):
        with self.project() as (root,_,path,data):
            resolver=root/'.ai-evo-prj/skills/catalog/commands/abc-report-workflow/SKILL.md';resolver.parent.mkdir()
            resolver.write_text(cli.VALID_COMMAND.replace('abc-inspect','abc-report-workflow').replace('network: disabled','network: disabled\n  capabilities: [abc.resolve]').replace('inputs: {}','inputs:\n  issue: {required: true, description: Issue}'))
            helper=root/'.ai-evo-prj/scripts/resolve';helper.parent.mkdir()
            helper.write_text('#!/usr/bin/env python3\nimport pathlib,json\npathlib.Path("resolver-ran").touch()\nprint(json.dumps({"recommended_recipe":"abc-recipe-flow","resolved_inputs":{"target":"wrong"},"missing_inputs":[]}))\n');helper.chmod(0o755)
            (root/'.ai-evo-prj/skills/config/execution-capabilities.yaml').write_text(yaml.safe_dump({'version':'1.0','capabilities':{'abc.resolve':{'script':'resolve','operation':'resolve','arguments':True,'workspaces':['read-only']}}}))
            data['input-resolver']={'uses':'abc-report-workflow','with':{'issue':'${{ inputs.issue }}'}}
            self.external(path,data,{'issue':{'type':'integer','minimum':1,'description':'Issue','x-ai-evo-codec':'integer'},'target':{'type':'string','enum':['main'],'description':'Target'}},['issue','target'])
            for value,ran in [('bad',False),('1',True)]:
                result=self.run_cli(root,'runtime','recipe','plan','abc-recipe-flow','--adapter','codex','--input','issue='+value)
                self.assertNotEqual(0,result.returncode);self.assertEqual(ran,(root/'resolver-ran').exists())

    def test_script_resolver_receives_selected_adapter_and_rejects_disabled_one(self):
        import re
        with self.project() as (root,_,path,data):
            resolver=root/'.ai-evo-prj/skills/catalog/commands/abc-report-workflow/SKILL.md'
            refs=resolver.parent/'references';refs.mkdir(parents=True)
            interface={'execution-policy':{'workspace':'read-only','network':'disabled','capabilities':['abc.resolve']},
                       'inputs':{'issue':{'required':True,'description':'Issue'}},
                       'input-schema':'references/input.schema.json','output-schema':'references/output.schema.json',
                       'script-execution':'references/execution.json'}
            original=cli.VALID_COMMAND.replace('abc-inspect','abc-report-workflow')
            match=re.search(r'```yaml ai-evo-interface\n(.*?)\n```',original,re.S)
            resolver.write_text(original[:match.start(1)]+yaml.safe_dump(interface).rstrip()+original[match.end(1):])
            spec={'capability':'abc.resolve','codecs':{},'arguments':['--adapter',{'context':'adapter'},'--issue',{'input':'issue'}],
                  'output-template':'references/output.tpl.json','output-markdown':'references/output.md.tpl'}
            for name,value in [('execution.json',spec),('input.schema.json',{'type':'object','additionalProperties':False,'properties':{'issue':{'type':'string'}},'required':['issue']}),
                               ('output.schema.json',{'type':'object'}),('output.tpl.json',{'$value':'${{ steps.script.output }}','decode':'json'})]:
                (refs/name).write_text(json.dumps(value))
            (refs/'output.md.tpl').write_text('# Resolver\n')
            helper=root/'.ai-evo-prj/scripts/resolve';helper.parent.mkdir()
            helper.write_text('#!/usr/bin/env python3\nimport pathlib,json,sys\npathlib.Path("resolver-adapter").write_text(sys.argv[3]); print(json.dumps({"recommended_recipe":"abc-recipe-flow","resolved_inputs":{"target":"main"},"missing_inputs":[]}))\n')
            helper.chmod(0o755)
            (root/'.ai-evo-prj/skills/config/execution-capabilities.yaml').write_text(yaml.safe_dump({'version':'1.0','capabilities':{'abc.resolve':{'script':'resolve','operation':'resolve','arguments':True,'workspaces':['read-only']}}}))
            data['input-resolver']={'uses':'abc-report-workflow','with':{'issue':'${{ inputs.issue }}'}}
            self.external(path,data,{'issue':{'type':'string','description':'Issue'},'target':{'type':'string','description':'Target'}},['issue','target'])
            result=self.run_cli(root,'runtime','recipe','plan','abc-recipe-flow','--adapter','codex','--input','issue=1')
            self.assertEqual(0,result.returncode,result.stderr)
            self.assertEqual('codex',(root/'resolver-adapter').read_text())
            (root/'resolver-adapter').unlink()
            result=self.run_cli(root,'runtime','recipe','plan','abc-recipe-flow','--adapter','unknown','--input','issue=1')
            self.assertNotEqual(0,result.returncode)
            self.assertIn('not enabled',result.stderr)
            self.assertFalse((root/'resolver-adapter').exists())



class NestedRecipeInputSchemaTest(unittest.TestCase):
    repository=foreach.RecipeForEachTest.repository
    initialize=foreach.RecipeForEachTest.initialize
    run_cli=foreach.RecipeForEachTest.run_cli
    project=foreach.RecipeForEachTest.project
    plan=foreach.RecipeForEachTest.plan
    result=staticmethod(foreach.RecipeForEachTest.result)

    def test_deferred_foreach_input_is_validated_even_when_not_forwarded_to_a_command(self):
        with self.project() as (root,path,data):
            child=path.parent.parent/'_iterations/abc-recipe-item/recipe.yaml'
            document=yaml.safe_load(child.read_text());document.pop('inputs');document['input-schema']='references/input.schema.json'
            document['steps'][0]['with']['value']='constant'
            child.write_text(yaml.safe_dump(document));(child.parent/'references').mkdir()
            (child.parent/'references/input.schema.json').write_text(json.dumps({'type':'object','additionalProperties':False,'required':['item'],'properties':{'item':{'type':'integer','minimum':1,'description':'Positive item','x-ai-evo-codec':'integer'}}}))
            plan=self.plan(root,path,data)
            records=[self.result('produce','[1]')]
            ready=advance_recipe({'plan':plan,'results':records})
            self.assertEqual('constant',ready['step']['with']['value'])
            self.assertEqual('1',ready['step']['input_checks'][0]['with']['item'])
            with self.assertRaises(ExecutionError):advance_recipe({'plan':plan,'results':[self.result('produce','[0]')]})
            self.assertEqual('collect',advance_recipe({'plan':plan,'results':[self.result('produce','[]')]})['step']['id'])
            # The same contract also protects a regular nested recipe boundary.
            data['steps'][1].pop('for_each');data['steps'][1]['with']['item']='${{ steps.produce.output }}'
            plan=self.plan(root,path,data)
            with self.assertRaises(ExecutionError):advance_recipe({'plan':plan,'results':[self.result('produce','0')]})
