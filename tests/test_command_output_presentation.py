import json
from pathlib import Path
import unittest
import yaml
import test_output_contract as output
import test_input_contract as inputs
from ai_evo_skills.execution import ExecutionError
from ai_evo_skills.output_contract import decode_contract, format_command_output, recover_failed_delivery
from ai_evo_skills.recipe_runtime import advance_recipe


class CommandPresentationTest(unittest.TestCase):
    repository = output.OutputContractTest.repository
    initialize = output.OutputContractTest.initialize
    add_command = output.OutputContractTest.add_command
    run_cli = output.OutputContractTest.run_cli
    prepare = output.OutputContractTest.prepare
    execute = output.OutputContractTest.execute

    def templates(self, root, schema, markdown):
        path=root/'.ai-evo-prj/skills/catalog/commands/abc-inspect/SKILL.md'
        refs=path.parent/'references'
        (refs/'output.json').write_text(json.dumps(schema))
        (refs/'output.tpl.json').write_text(json.dumps({'$value':'${{ steps.command.output }}'}))
        (refs/'output.md.tpl').write_text(markdown)
        path.write_text(path.read_text().replace('output-schema: references/output.json','output-schema: references/output.json\noutput-template: references/output.tpl.json\noutput-markdown: references/output.md.tpl'))
        result=self.run_cli(root,'runtime','command','plan','abc-inspect','--adapter','claude')
        self.assertEqual(0,result.returncode,result.stderr)
        plan=json.loads(result.stdout)
        plan['application']['mode']='delegated'
        return plan

    def test_json_execution_compiles_and_renders_both_presentations(self):
        temporary,root=self.repository()
        with temporary:
            self.prepare(root)
            plan=self.templates(root,output.SCHEMA,'# Result\n\n{{ list /items }}\n')
            raw=json.dumps(output.VALUE).encode()
            result=self.execute(root,plan,raw,root/'artifacts')
            self.assertEqual(0,result.returncode,result.stderr)
            self.assertEqual(output.VALUE,json.loads(result.stdout))
            for name in ['output.md','output.discord.md']:
                self.assertIn('- evidence',(root/'artifacts'/name).read_text())
            invalid=self.execute(root,plan,b'{"status":"ready","items":[]}',root/'invalid')
            self.assertNotEqual(0,invalid.returncode)
            self.assertEqual('invalid-output',json.loads((root/'invalid/diagnostic.json').read_text())['code'])

    def test_text_wire_bytes_recovery_and_standalone_format_are_preserved(self):
        temporary,root=self.repository()
        with temporary:
            self.prepare(root)
            schema={'type':'string','x-ai-evo-output-format':'text','pattern':'^ready\\r?\\n?$'}
            plan=self.templates(root,schema,'# Result\n\n{{ markdown }}\n')
            contract=plan['application']['output_contract']
            raw=b'ready\r\n'
            result=self.execute(root,plan,raw,root/'artifacts')
            self.assertEqual(0,result.returncode,result.stderr)
            self.assertEqual(raw,result.stdout)
            self.assertEqual(raw.decode(),json.loads((root/'artifacts/output.json').read_text()))
            self.assertEqual(raw.decode(),format_command_output(contract,raw,format='wire'))
            with self.assertRaises(ValueError):decode_contract(b'ready and continue',contract)
            diagnostic=root/'artifacts/diagnostic.json'
            diagnostic.write_text(json.dumps({'code':'output-delivery-failed','native_exit_code':0,'exit_code':1}))
            self.assertEqual(raw.decode(),recover_failed_delivery(root/'artifacts',schema,contract=contract))

    def test_invalid_template_reference_is_rejected_at_catalog_load(self):
        temporary,root=self.repository()
        with temporary:
            self.prepare(root)
            self.templates(root,output.SCHEMA,'# Result\n{{ /status }}')
            path=root/'.ai-evo-prj/skills/catalog/commands/abc-inspect/references/output.tpl.json'
            path.write_text('{"$value":"${{ steps.unknown.output }}"}')
            result=self.run_cli(root,'catalog','validate')
            self.assertNotEqual(0,result.returncode)
            self.assertIn('unknown output template reference',result.stderr)


class CurrentAIOutputTest(unittest.TestCase):
    repository=inputs.InputContractTest.repository
    initialize=inputs.InputContractTest.initialize
    run_cli=inputs.InputContractTest.run_cli
    write_command=inputs.InputContractTest.write_command
    project=inputs.InputContractTest.project

    def test_current_ai_invalid_or_paused_result_cannot_feed_the_next_step(self):
        with self.project() as (root,command,_,_):
            refs=command.parent/'references';refs.mkdir()
            schema={'type':'object','required':['status'], 'properties':{'status':{'enum':['ready','paused']}},'x-ai-evo-stop-statuses':['paused']}
            (refs/'output.json').write_text(json.dumps(schema))
            (refs/'output.tpl.json').write_text('{"$value":"${{ steps.command.output }}"}')
            (refs/'output.md.tpl').write_text('# Result\n{{ /status }}')
            command.write_text(command.read_text().replace('inputs:', 'output-schema: references/output.json\noutput-template: references/output.tpl.json\noutput-markdown: references/output.md.tpl\ninputs:',1))
            result=self.run_cli(root,'runtime','recipe','plan','abc-recipe-flow','--adapter','codex')
            self.assertEqual(0,result.returncode,result.stderr)
            plan=json.loads(result.stdout)
            for raw in ['{}','{"status":"paused"}']:
                with self.assertRaises((ExecutionError,ValueError)):
                    advance_recipe({'plan':plan,'results':[{'step':'first','status':'succeeded','output':raw}]})
            ready=advance_recipe({'plan':plan,'results':[{'step':'first','status':'succeeded','output':'{"status":"ready"}'}]})
            self.assertEqual('second',ready['step']['id'])

    def test_scaffold_includes_a_loadable_output_contract(self):
        from ai_evo_skills.output_contract import load_command_presentation,format_command_output
        import re
        with self.project() as (root,_,_,_):
            result=self.run_cli(root,'catalog','create','command','fresh')
            self.assertEqual(0,result.returncode,result.stderr)
            path=root/'.ai-evo-prj/skills/catalog/commands/abc-cmd-fresh/SKILL.md'
            interface=yaml.safe_load(re.search(r"```yaml ai-evo-interface\n(.*?)\n```",path.read_text(),re.S)[1])
            presentation=load_command_presentation(path,interface)
            contract={'schema':presentation['schema'],'presentation':presentation}
            self.assertIn('Done',format_command_output(contract,b'{"status":"completed","summary":"Done"}'))
