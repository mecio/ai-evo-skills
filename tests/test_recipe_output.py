import json
from pathlib import Path
import tempfile
import unittest
import yaml
from ai_evo_skills.execution import ExecutionError
from ai_evo_skills.recipe_output import bind_contract, compile_output, load_contract, present
from ai_evo_skills.recipe_runtime import advance_recipe, resolve_output
import test_recipe_foreach as foreach


class OutputTest(unittest.TestCase):
    def test_typed_references_pointers_and_validation(self):
        c={'template':{'count':{'$value':'${{ steps.a.output }}','decode':'json','pointer':'/count'},'flag':True,'nil':None},'schema':{'type':'object','properties':{'count':{'type':'integer'}}},'markdown':'Count: {{ /count }}'}
        bound=bind_contract(c,lambda _: {'type':'ai-evo-step-output','step':'a'})
        output=resolve_output(bound,{'a':'{"count":3}'})
        self.assertEqual({'count':3,'flag':True,'nil':None},json.loads(output))
        self.assertEqual('Count: 3',present(bound,json.loads(output)))
        for value in ['broken','{}','{"count":"3"}','{"count":1,"count":2}','{"count":NaN}']:
            with self.assertRaises(ExecutionError):resolve_output(bound,{'a':value})
        with self.assertRaises(ExecutionError):resolve_output(bound,{})
        with self.assertRaises(ExecutionError):resolve_output(bound,{'a':{'type':'ai-evo-step-skipped'}})

    def test_catalog_files_references_and_escape(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);spec={'template':'out.json','schema':'schema.json','presentations':{'markdown':'out.md'}}
            (root/'out.json').write_text('{"$value":"${{ steps.a.output }}","decode":"json"}')
            (root/'schema.json').write_text('{"type":"object"}')
            (root/'out.md').write_text('{{ /text }}')
            c=load_contract(root,spec,{}, {'a'})
            self.assertEqual(r'\<script\>\*',present(c,{'text':'<script>*'}))
            with self.assertRaises(ExecutionError):load_contract(root,spec,{}, {'b'})
            with self.assertRaises(ExecutionError):load_contract(root,{**spec,'schema':'../bad'},{},{'a'})
            (root/'schema.json').unlink();(root/'schema.json').symlink_to(root/'out.json')
            with self.assertRaises(ExecutionError):load_contract(root,spec,{}, {'a'})


class OutputIntegrationTest(unittest.TestCase):
    repository = foreach.RecipeForEachTest.repository
    initialize = foreach.RecipeForEachTest.initialize
    run_cli = foreach.RecipeForEachTest.run_cli
    project = foreach.RecipeForEachTest.project
    plan = foreach.RecipeForEachTest.plan
    result = staticmethod(foreach.RecipeForEachTest.result)
    def test_compiled_nested_iteration_and_final_result(self):
        with self.project() as (root,path,data):
            child=path.parent.parent/'_iterations/abc-recipe-item'
            recipe=yaml.safe_load((child/'recipe.yaml').read_text())
            for directory, document in [(child,recipe),(path.parent,data)]:
                document['outputs']['result']={'template':'references/output.tpl.json','schema':'references/output.schema.json','presentations':{'markdown':'references/output.md.tpl'}}
                directory = directory / 'references'
                directory.mkdir()
                sid='apply' if directory.parent==child else 'collect'
                (directory/'output.tpl.json').write_text(json.dumps({'$value':'${{ steps.'+sid+'.output }}','decode':'json'}))
                (directory/'output.schema.json').write_text(json.dumps({'type': 'object', 'required': ['count'], 'properties': {'count': {'type': 'integer'}}, 'x-ai-evo-resolution': {'version': 1, 'rules': [{'status': 'blocked', 'reason_code': 'example_blocked', 'next_actions': []}]}}))
                (directory/'output.md.tpl').write_text('Count: {{ /count }}')
            (child/'recipe.yaml').write_text(yaml.safe_dump(recipe))
            plan=self.plan(root,path,data)
            broken=json.loads(json.dumps(plan))
            broken['result']['schema']={'type':'unknown-type'}
            with self.assertRaises(ExecutionError):advance_recipe({'plan':broken,'results':[]})
            results=[self.result('produce','[1]'),self.result('items.0.apply','{"count":2}')]
            transition=advance_recipe({'plan':plan,'results':results})
            self.assertEqual(['{"count":2}'],json.loads(transition['step']['with']['values']))
            results.append(self.result('collect','{"count":2}'))
            done=advance_recipe({'plan':plan,'results':results})
            self.assertEqual('{"count":2}',done['output'])
            self.assertEqual('Count: 2',done['presentations']['markdown'])
            self.assertEqual('Count: 2',done['presentations']['discord'])
            self.assertIn('x-ai-evo-resolution', plan['result']['schema'])
            blocked_results = json.loads(json.dumps(results))
            blocked_results[-1]['output'] = '{"count":2,"status":"blocked"}'
            blocked = advance_recipe({'plan': plan, 'results': blocked_results})
            self.assertEqual('example_blocked', blocked['resolution']['reason_code'])
            self.assertEqual([], blocked['resolution']['next_actions'])
            from ai_evo_skills.conversation_recipe_presentation import recipe_presentations
            artifacts = root / 'artifacts' / 'host-recipe-001'
            artifacts.mkdir(parents=True)
            (artifacts / 'plan.json').write_text(json.dumps(plan))
            (artifacts / 'results.json').write_text(json.dumps({'results': results}))
            # Recompute the presentation, never use arbitrary text stored in the receipt.
            (artifacts / 'complete.json').write_text(json.dumps({**done, 'presentations': {'discord': 'invented'}}))
            self.assertEqual(['Count: 2'], recipe_presentations(artifacts))
            self.assertEqual(['Count: 2'], recipe_presentations(artifacts.parent, include_host=True))
            (artifacts / 'complete.json').write_text(json.dumps({**done, 'output': 'wrong'}))
            self.assertEqual([], recipe_presentations(artifacts))

            self.assertEqual(done,advance_recipe({'plan':plan,'results':results}))
            results[-1]['output']='{"count":"wrong"}'
            with self.assertRaises(ExecutionError):advance_recipe({'plan':plan,'results':results})
