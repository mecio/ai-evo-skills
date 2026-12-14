import copy
import json
import re
import unittest
import yaml
import test_command_input_schema as inputs
import test_script_execution as scripts
from ai_evo_skills.command_execution import resolve_execution
from ai_evo_skills.execution import ExecutionError, validate_plan

AI = dict(kind='ai', instructions='SKILL.md', model='catalog', policy='interface', output='contract')


def write_interface(path, interface):
    content=path.read_text()
    match=re.search(r"```yaml ai-evo-interface\n(.*?)\n```", content, re.S)
    path.write_text(content[:match.start(1)]+yaml.safe_dump(interface).rstrip()+content[match.end(1):])


class CommandExecutionTest(unittest.TestCase):
    repository = inputs.CommandInputSchemaTest.repository
    initialize = inputs.CommandInputSchemaTest.initialize
    run_cli = inputs.CommandInputSchemaTest.run_cli
    write_command = inputs.CommandInputSchemaTest.write_command
    project = inputs.CommandInputSchemaTest.project
    external = inputs.CommandInputSchemaTest.external

    def prepare(self, path):
        interface=self.external(path, {'type':'string','description':'Value','default':'fallback'})
        interface['output-schema']='references/output.schema.json'
        (path.parent/'references/output.schema.json').write_text(json.dumps({'type':'object'}))
        (path.parent/'references/execution.json').write_text(json.dumps(AI))
        write_interface(path,interface)
        return interface

    def plan(self,root):
        result=self.run_cli(root,'runtime','command','plan','abc-inspect','--adapter','codex')
        self.assertEqual(0,result.returncode,result.stderr)
        return json.loads(result.stdout)

    def test_explicit_ai_preserves_routing_policy_prompt_and_legacy_plan(self):
        with self.project() as (root,path,_,_):
            interface=self.prepare(path)
            before=self.plan(root)
            interface['execution']='references/execution.json'
            write_interface(path,interface)
            after=self.plan(root)
            self.assertEqual(AI,after['application'].pop('execution'))
            self.assertEqual(path.read_text(),after['handoff']['skill_content'])
            # The interface declaration is the only expected prompt-content change.
            for plan in (before,after):
                plan['handoff']['skill_content']=re.sub(r'```yaml ai-evo-interface\n.*?\n```',
                                                       '',plan['handoff']['skill_content'],flags=re.S)
            self.assertEqual(before,after)
            before['application']['mode']='delegated'
            after['application']['mode']='delegated'
            validate_plan(before)
            after['application']['execution']=AI
            validate_plan(after)
            for change in ('kind','input_contract','output_contract'):
                invalid=copy.deepcopy(after)
                if change=='kind': invalid['application']['execution']={'kind':'script'}
                else: invalid['application'].pop(change)
                with self.assertRaises(ExecutionError): validate_plan(invalid)

    def test_invalid_definitions_fail_before_planning(self):
        with self.project() as (root,path,_,_):
            interface=self.prepare(path)
            interface['execution']='references/execution.json'
            write_interface(path,interface)
            for value in ({**AI,'kind':'shell'}, {**AI,'model':'hardcoded-model'},
                          {**AI,'policy':'unrestricted'}, {**AI,'instructions':'other.md'},
                          {**AI,'extra':True}, {'kind':'ai'}, {'kind':'script'}):
                with self.subTest(value=value):
                    (path.parent/'references/execution.json').write_text(json.dumps(value))
                    result=self.run_cli(root,'runtime','command','plan','abc-inspect','--adapter','codex')
                    self.assertNotEqual(0,result.returncode)
                    self.assertIn('invalid command execution definition',result.stderr)
                    self.assertNotIn('Traceback',result.stderr)

    def test_exclusive_sources_required_contracts_and_safe_files(self):
        with self.project() as (_,path,_,_):
            interface={**self.prepare(path),'execution':'references/execution.json'}
            for change in ({'script-execution':'references/execution.json'},
                           {'execution':'../execution.json'}, {'execution':'references/missing.json'}):
                with self.assertRaises((ExecutionError,ValueError,OSError)):
                    resolve_execution(path,{**interface,**change})
            for key in ('input-schema','output-schema'):
                changed=dict(interface);changed.pop(key)
                with self.assertRaises(ExecutionError): resolve_execution(path,changed)
            refs=path.parent/'references'
            (refs/'link.json').symlink_to(refs/'execution.json')
            with self.assertRaises((ExecutionError,ValueError)):
                resolve_execution(path,{**interface,'execution':'references/link.json'})
            (refs/'execution.json').write_text('{"kind":"ai","kind":"script"}')
            with self.assertRaises((ExecutionError,ValueError)):
                resolve_execution(path,interface)

    def test_explicit_script_keeps_snapshot_and_executes_without_ai(self):
        helper=scripts.ScriptExecutionTest()
        temporary,root=helper.repository()
        with temporary:
            path,_=helper.prepare(root)
            # Convert the legacy fixture to a single-source input schema first.
            interface=helper.interface
            metadata=interface.pop('inputs')
            refs=path.parent/'references'
            schema=json.loads((refs/'input.schema.json').read_text())
            schema['required'].remove('count')
            for name,prop in schema['properties'].items():
                prop['description']=metadata[name]['description']
            schema['properties']['count'].update(default=2, **{'x-ai-evo-codec':'integer'})
            schema['properties']['data']['x-ai-evo-codec']='json'
            (refs/'input.schema.json').write_text(json.dumps(schema))
            definition=helper.spec;definition.pop('codecs')
            (refs/'execution.json').write_text(json.dumps(definition))
            write_interface(path,interface)
            before=helper.plan(root)
            definition['kind']='script'
            (refs/'execution.json').write_text(json.dumps(definition))
            interface['execution']=interface.pop('script-execution')
            write_interface(path,interface)
            after=helper.plan(root)
            self.assertEqual({'kind':'script'},after['application'].pop('execution'))
            self.assertEqual(path.read_text(),after['handoff']['skill_content'])
            # The interface declaration is the only expected prompt-content change.
            for plan in (before,after):
                plan['handoff']['skill_content']=re.sub(r'```yaml ai-evo-interface\n.*?\n```',
                                                       '',plan['handoff']['skill_content'],flags=re.S)
            self.assertEqual(before,after)
            after['application']['execution']={'kind':'script'}
            after['application']['command']=['/does/not/exist']
            result=helper.execute(root,after)
            self.assertEqual(0,result.returncode,result.stderr)
            self.assertEqual('ready',json.loads(result.stdout)['status'])
            self.assertTrue((root/'attempt/output.discord.md').is_file())
