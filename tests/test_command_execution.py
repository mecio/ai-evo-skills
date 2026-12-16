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

    def test_host_metadata_requires_role_and_preserves_legacy_ai_plans(self):
        from ai_evo_skills.command_execution import validate_host_binding
        from types import SimpleNamespace
        with self.project() as (root,path,_,_):
            interface=self.prepare(path)
            before=self.plan(root)
            definition={'kind':'host','handler':'save_worklog_output','policy':'interface','output':'contract'}
            interface['execution']='references/execution.json';write_interface(path,interface)
            (path.parent/'references/execution.json').write_text(json.dumps(definition))
            bad=self.run_cli(root,'runtime','command','plan','abc-inspect','--adapter','codex')
            self.assertNotEqual(0,bad.returncode);self.assertIn('catalog skill role',bad.stderr)
            mapping=root/'.ai-evo-prj/skills/config/execution-capabilities.yaml'
            mapping.parent.mkdir(parents=True,exist_ok=True)
            mapping.write_text(yaml.safe_dump({'version':'1.0','capabilities':{},'skill_roles':{'save_worklog_output':'abc-inspect'}}))
            plan=self.plan(root)
            self.assertEqual(definition,plan['application']['execution'])
            self.assertEqual('delegated',plan['application']['mode']);validate_plan(plan)
            before['application']['mode']='delegated';validate_plan(before)
            invalid=copy.deepcopy(plan);invalid['application']['execution']['handler']='arbitrary-shell'
            with self.assertRaises(ExecutionError):validate_plan(invalid)
            skill=SimpleNamespace(name='abc-inspect',recipe_coordinator=True,execution_definition=definition)
            with self.assertRaisesRegex(ExecutionError,'coordinator metadata'):
                validate_host_binding(SimpleNamespace(skill_roles={'save_worklog_output':'abc-inspect'}),skill)
            (path.parent/'references/execution.json').write_text(json.dumps({**definition,'model':'catalog'}))
            with self.assertRaises(ExecutionError):resolve_execution(path,interface)

    def test_host_recorder_cli_preserves_text_and_never_starts_a_model(self):
        import io
        from contextlib import redirect_stdout
        from types import SimpleNamespace
        from unittest.mock import patch
        from ai_evo_skills.cli import cmd_command_execute, EvoError
        definition={'kind':'host','handler':'save_worklog_output','policy':'interface','output':'contract'}
        skill=SimpleNamespace(name='project-save',recipe_coordinator=False,execution_definition=definition)
        context=SimpleNamespace(registry={'project-save':skill},skill_roles={'save_worklog_output':'project-save'})
        raw='  report\r\n\n'
        step={'command':'project-save','with':{},'application':{'execution':definition,
            'output_contract':{'schema':{'type':'string','x-ai-evo-output-format':'text'}}}}
        output=io.StringIO()
        with patch('ai_evo_skills.cli.sys.stdin',io.StringIO(json.dumps(step))),patch('ai_evo_skills.cli.validate_plan'), \
                patch('ai_evo_skills.cli.validated_context',return_value=context), \
                patch('ai_evo_skills.conversation_skill_runner._record_worklog_transition',return_value=raw) as record,redirect_stdout(output):
            cmd_command_execute(SimpleNamespace(timeout=30,artifacts_dir=None,conversation_origin=False))
        self.assertEqual(raw,output.getvalue());self.assertEqual('project-save',record.call_args.args[0]['step']['uses'])
        skill.execution_definition={**definition,'handler':'supervisor_workflow'}
        with patch('ai_evo_skills.cli.sys.stdin',io.StringIO(json.dumps(step))),patch('ai_evo_skills.cli.validate_plan'), \
                patch('ai_evo_skills.cli.validated_context',return_value=context):
            with self.assertRaisesRegex(EvoError,'replan'):
                cmd_command_execute(SimpleNamespace(timeout=30,artifacts_dir=None,conversation_origin=False))

    def test_host_recorder_step_keeps_crlf_through_subprocess_transport(self):
        from ai_evo_skills.conversation_skill_runner import _execute_step
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import patch
        raw=b'  record\r\n\n'
        step={'application':{'mode':'delegated','execution':{'kind':'host','handler':'save_worklog_output'}}}
        with patch('ai_evo_skills.conversation_skill_runner.subprocess.run',return_value=SimpleNamespace(returncode=0,stdout=raw,stderr=b'')) as run:
            self.assertEqual(raw.decode(),_execute_step(step,Path('/tmp/unused'),1,30))
        self.assertFalse(run.call_args.kwargs['text'])

    def test_host_recorder_broken_delivery_recovers_without_recording_again(self):
        import io, tempfile
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import patch
        from ai_evo_skills.cli import cmd_command_execute, EvoError
        from ai_evo_skills.output_contract import recover_failed_delivery
        class Broken(io.StringIO):
            def write(self, text):raise BrokenPipeError('closed consumer')
        definition={'kind':'host','handler':'save_worklog_output','policy':'interface','output':'contract'}
        skill=SimpleNamespace(name='project-save',recipe_coordinator=False,execution_definition=definition)
        context=SimpleNamespace(registry={'project-save':skill},skill_roles={'save_worklog_output':'project-save'})
        schema={'type':'string','x-ai-evo-output-format':'text'}
        step={'command':'project-save','with':{},'application':{'execution':definition,'output_contract':{'schema':schema}}}
        raw='record\r\n\n'
        with tempfile.TemporaryDirectory() as temporary:
            directory=Path(temporary)
            with patch('ai_evo_skills.cli.sys.stdin',io.StringIO(json.dumps(step))),patch('ai_evo_skills.cli.validate_plan'), \
                    patch('ai_evo_skills.cli.validated_context',return_value=context),patch('ai_evo_skills.cli.sys.stdout',Broken()), \
                    patch('ai_evo_skills.conversation_skill_runner._record_worklog_transition',return_value=raw) as record:
                with self.assertRaisesRegex(EvoError,'recover saved output'):
                    cmd_command_execute(SimpleNamespace(timeout=30,artifacts_dir=directory,conversation_origin=False))
            self.assertEqual(raw,recover_failed_delivery(directory,schema))
            self.assertEqual(1,record.call_count)

    def test_presentation_metadata_preserves_closed_catalog_input_contract(self):
        from ai_evo_skills.conversation_presentation import attach_presentation
        with self.project() as (root, path, _, _):
            self.prepare(path)
            plan = self.plan(root)
            before = copy.deepcopy(plan['with'])
            attach_presentation(plan, 'it', 'discord')
            self.assertEqual(before, plan['with'])
            validate_plan(plan, allow_current=True)
            self.assertEqual({'response_language':'it','output_adapter':'discord'}, plan['application']['conversation_presentation'])
            plan['with']['response_language'] = 'it'
            with self.assertRaisesRegex(ValueError, 'Additional properties'):
                validate_plan(plan, allow_current=True)

    def test_declared_output_adapter_is_validated_and_propagated(self):
        from ai_evo_skills.conversation_presentation import attach_presentation
        contract = {'input_schema': {'type':'object', 'additionalProperties':False,
                    'properties':{'output_adapter':{'enum':['cli','discord']}}}, 'codecs':{}}
        plan = {'with':{'output_adapter':'cli'},'application':{'input_contract':contract}}
        attach_presentation(plan, 'it', 'discord')
        self.assertEqual({'output_adapter':'discord'}, plan['with'])
        with self.assertRaises(ValueError):
            attach_presentation(plan, 'it', 'untrusted')
