import copy
import json
from pathlib import Path
import subprocess
import unittest
import yaml

import test_cli as fixtures
from ai_evo_skills.execution import ExecutionError
from ai_evo_skills.output_contract import decode_contract, recover_failed_delivery
from ai_evo_skills.recipe_runtime import advance_recipe
from ai_evo_skills.script_execution import load_execution, normalize_inputs


class ScriptExecutionTest(unittest.TestCase):
    repository = fixtures.CliIntegrationTest.repository
    initialize = fixtures.CliIntegrationTest.initialize
    run_cli = fixtures.CliIntegrationTest.run_cli

    def prepare(self, root, body=None):
        self.initialize(root, 'codex', 'claude')
        project = root / '.ai-evo-prj'
        (project / 'skills/catalog/recipe-input-glossary.yaml').unlink(missing_ok=True)
        folder = project / 'skills/catalog/commands/abc-inspect'
        refs = folder / 'references'; refs.mkdir(parents=True)
        scripts = project / 'scripts'; scripts.mkdir(exist_ok=True)
        script = scripts / 'inspect'
        script.write_text('#!/usr/bin/env python3\nimport sys,json,pathlib,time\n' + (body or
            "request=json.loads(sys.argv[2]); data=json.load(sys.stdin); pathlib.Path('ran').write_text('once'); print(json.dumps({'status':'ready','items':[request['text'],str(request['count']),data['value']]}))\n"))
        script.chmod(0o755)
        (project/'skills/config/execution-capabilities.yaml').write_text(yaml.safe_dump({'version':'1.0','capabilities':{'abc.inspect':{'script':'inspect','operation':'inspect','arguments':True,'workspaces':['read-write']}}}))
        self.interface={'execution-policy':{'workspace':'read-write','network':'disabled','capabilities':['abc.inspect']},'inputs':{'text':{'required':True,'description':'Text'},'count':{'default':'2','description':'Count'},'data':{'required':True,'description':'JSON'}},'input-schema':'references/input.schema.json','output-schema':'references/output.schema.json','script-execution':'references/execution.json'}
        skill = folder/'SKILL.md'
        original=fixtures.VALID_COMMAND
        start=original.index('```yaml ai-evo-interface\n');end=original.index('\n```',start)
        skill.write_text(original[:start]+'```yaml ai-evo-interface\n'+yaml.safe_dump(self.interface).rstrip()+original[end:])
        schema={'type':'object','additionalProperties':False,'required':['status','items'],'properties':{'status':{'enum':['ready','paused']},'items':{'type':'array','items':{'type':'string'}}},'x-ai-evo-stop-statuses':['paused']}
        self.spec={'capability':'abc.inspect','arguments':[{'json':{'text':'text','count':'count'}}],'stdin':'data','codecs':{'count':'integer','data':'json'},'output-template':'references/output.tpl.json','output-markdown':'references/output.md.tpl'}
        for name,value in [('execution.json',self.spec),('input.schema.json',{'type':'object','additionalProperties':False,'required':['text','count','data'],'properties':{'text':{'type':'string'},'count':{'type':'integer','minimum':1},'data':{'type':'object','additionalProperties':False,'required':['value'],'properties':{'value':{'type':'string'}}}}}),('output.schema.json',schema),('output.tpl.json',{'$value':'${{ steps.script.output }}','decode':'json'})]:
            (refs/name).write_text(json.dumps(value))
        (refs/'output.md.tpl').write_text('# Result\n\n{{ /status }}\n\n{{ list /items }}\n')
        return skill, script

    def test_no_argument_capability_executes_only_without_arguments_or_stdin(self):
        temporary, root = self.repository()
        with temporary:
            skill, script = self.prepare(root, "assert len(sys.argv)==2; print(json.dumps({'status':'ready','items':['local']}))\n")
            config = root/'.ai-evo-prj/skills/config/execution-capabilities.yaml'
            value = yaml.safe_load(config.read_text()); value['capabilities']['abc.inspect']['arguments'] = False
            config.write_text(yaml.safe_dump(value))
            spec = {k:v for k,v in self.spec.items() if k != 'stdin'}; spec['arguments'] = []
            path = skill.parent/'references/execution.json'; path.write_text(json.dumps(spec))
            plan = self.plan(root)
            result = self.execute(root, plan)
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertEqual(['local'], json.loads(result.stdout)['items'])
            for invalid in ({**spec, 'arguments':['unauthorized']}, {**spec, 'stdin':'data'}):
                path.write_text(json.dumps(invalid))
                result = self.run_cli(root, 'catalog', 'validate')
                self.assertNotEqual(0, result.returncode)
                self.assertIn('compatible project capability', result.stderr)

    def plan(self, root, adapter='codex', text='$(touch injected); `echo unsafe`'):
        result=self.run_cli(root,'runtime','command','plan','abc-inspect','--adapter',adapter,'--input','text='+text,'--input','data={"value":"stdin value"}')
        self.assertEqual(0,result.returncode,result.stderr)
        return json.loads(result.stdout)

    def execute(self, root, plan, name='attempt', timeout=None):
        args=['runtime','command','execute','--artifacts-dir',str(root/name)]
        if timeout: args+=['--timeout',str(timeout)]
        return subprocess.run(fixtures.COMMAND+args,cwd=root,env=fixtures.CLI_ENV,input=json.dumps(plan),text=True,capture_output=True)

    def test_text_script_preserves_bytes_and_rejects_bad_tokens_and_templates(self):
        temporary,root=self.repository()
        with temporary:
            skill,script=self.prepare(root)
            refs=skill.parent/'references'
            schema={'type':'string','x-ai-evo-output-format':'text','pattern':r'^ready\r?\n?$'}
            (refs/'output.schema.json').write_text(json.dumps(schema))
            (refs/'output.tpl.json').write_text(json.dumps({'$value':'${{ steps.script.output }}'}))
            (refs/'output.md.tpl').write_text('# Token\n{{ markdown }}')
            for index,(raw,exit_code) in enumerate([(b'ready\r\n',0),(b'ready',0),(b'guess\n',0),(b'ready\n',2)]):
                script.write_text('#!/usr/bin/env python3\nimport sys\nsys.stdout.buffer.write('+repr(raw)+');sys.exit('+str(exit_code)+')\n')
                plan=self.plan(root)
                self.assertEqual('text',plan['application']['output_contract']['format'])
                plan['application']['command']=['/does/not/exist']
                artifacts=root/str(index)
                result=subprocess.run(fixtures.COMMAND+['runtime','command','execute','--artifacts-dir',str(artifacts)],
                    cwd=root,env=fixtures.CLI_ENV,input=json.dumps(plan).encode(),capture_output=True)
                if index<2:
                    self.assertEqual(0,result.returncode,result.stderr)
                    self.assertEqual(raw,result.stdout)
                    self.assertEqual(raw.decode(),json.loads((artifacts/'output.json').read_text()))
                    self.assertIn('ready',(artifacts/'output.discord.md').read_text())
                    (artifacts/'diagnostic.json').write_text(json.dumps({'code':'output-delivery-failed','native_exit_code':0,'exit_code':1}))
                    self.assertEqual(raw.decode(),recover_failed_delivery(artifacts,schema,contract=plan['application']['output_contract']))
                else:
                    self.assertNotEqual(0,result.returncode)
                    self.assertFalse((artifacts/'output.json').exists())
                self.assertEqual(raw,(artifacts/'native.stdout').read_bytes())
            (refs/'output.tpl.json').write_text(json.dumps({'$value':'${{ steps.script.output }}','decode':'json'}))
            with self.assertRaisesRegex(ExecutionError,'identity template'):
                load_execution(skill,self.interface)

    def test_direct_execution_both_adapters_preserves_data_and_renders(self):
        temp,root=self.repository()
        with temp:
            self.prepare(root)
            for adapter in ('codex','claude'):
                plan=self.plan(root,adapter)
                self.assertEqual('delegated',plan['application']['mode'])
                # No native AI executable can be called; this path must use the pinned capability.
                plan['application']['command']=['/does/not/exist']
                result=self.execute(root,plan,adapter)
                self.assertEqual(0,result.returncode,result.stderr)
                self.assertEqual(['$(touch injected); `echo unsafe`','2','stdin value'],json.loads(result.stdout)['items'])
                self.assertFalse((root/'injected').exists())
                self.assertEqual('once',(root/'ran').read_text())
                from ai_evo_skills.conversation_command_presentation import command_presentations
                import shutil
                delivery = root / ('presentation-' + adapter)
                delivery.mkdir()
                shutil.copytree(root / adapter, delivery / 'step-001')
                (delivery / 'plan.json').write_text(json.dumps(plan))
                (delivery / 'result.json').write_text(json.dumps({'name':'abc-inspect','kind':'cmd','output':result.stdout}))
                self.assertIn('# Result',command_presentations(delivery)[0])
                (delivery / 'result.json').write_text(json.dumps({'name':'abc-inspect','kind':'cmd','output':'{}'}))
                self.assertEqual([],command_presentations(delivery))

                self.assertEqual(json.loads(result.stdout),json.loads((root/adapter/'output.json').read_text()))
                for name in ('output.md','output.discord.md'):
                    rendered=(root/adapter/name).read_text();self.assertIn('# Result',rendered);self.assertNotIn('{"',rendered)

    def test_invalid_inputs_are_rejected_before_script(self):
        temp,root=self.repository()
        with temp:
            self.prepare(root); plan=self.plan(root)
            for key,raw in [('count','0'),('count','true'),('data','{"value":"a","value":"b"}'),('data','{"value":NaN}'),('data','{}'),('unknown','value')]:
                changed=copy.deepcopy(plan); changed['with'][key]=raw
                result=self.execute(root,changed)
                self.assertNotEqual(0,result.returncode)
                self.assertFalse((root/'ran').exists())
            result=self.run_cli(root,'runtime','command','plan','abc-inspect','--adapter','codex','--input','text=x','--input','count=wrong','--input','data={"value":"x"}')
            self.assertNotEqual(0,result.returncode)

    def test_catalog_or_executable_drift_and_tampered_snapshot_block_effects(self):
        temp,root=self.repository()
        with temp:
            skill,script=self.prepare(root);plan=self.plan(root)
            for field,value in [('script','/bin/sh'),('operation','other'),('input_schema',{'type':'object'})]:
                changed=copy.deepcopy(plan);changed['application']['script_execution'][field]=value
                result=self.execute(root,changed)
                self.assertNotEqual(0,result.returncode);self.assertFalse((root/'ran').exists())
            changed=copy.deepcopy(plan);changed['application'].pop('output_contract')
            self.assertNotEqual(0,self.execute(root,changed).returncode)
            self.assertFalse((root/'ran').exists())
            changed=copy.deepcopy(plan);changed['application']['execution_policy']['capabilities']=[]
            self.assertNotEqual(0,self.execute(root,changed).returncode)
            script.write_text(script.read_text()+'# new version\n')
            self.assertNotEqual(0,self.execute(root,plan).returncode);self.assertFalse((root/'ran').exists())

    def test_native_failure_invalid_json_pause_and_timeout_never_become_success(self):
        for name,body,status in [('nonzero',"print('{}'); sys.exit(7)\n",7),('invalid',"print('{}')\n",1),('fenced',"print('```json\\n{}\\n```')\n",1),('pause',"print(json.dumps({'status':'paused','items':[]}))\n",3),('timeout',"time.sleep(10)\n",124)]:
            with self.subTest(name=name):
                temp,root=self.repository()
                with temp:
                    self.prepare(root,body);plan=self.plan(root)
                    result=self.execute(root,plan,timeout=0.1 if name=='timeout' else None)
                    self.assertEqual(status,result.returncode,result.stderr)
                    diagnostic=json.loads((root/'attempt/diagnostic.json').read_text())
                    self.assertEqual(status,diagnostic['exit_code'])
                    self.assertTrue((root/'attempt/native.stdout').is_file())

    def test_schema_template_and_reference_boundaries(self):
        temp,root=self.repository()
        with temp:
            skill,_=self.prepare(root)
            for change in [{'input-schema':'../outside.json'},{'script-execution':'references/missing.json'}]:
                with self.assertRaises(ExecutionError):load_execution(skill,{**self.interface,**change})
            p=skill.parent/'references/execution.json'
            spec={**self.spec,'arguments':[{'input':'invented'}]};p.write_text(json.dumps(spec))
            with self.assertRaisesRegex(ExecutionError,'unknown script input'):load_execution(skill,self.interface)
            p.write_text(json.dumps(self.spec))
            input_path=skill.parent/'references/input.schema.json'
            input_path.write_text('true')
            with self.assertRaisesRegex(ExecutionError,'input schema must'):load_execution(skill,self.interface)


    def test_transformed_output_recovery_uses_same_template_without_reexecution(self):
        temp,root=self.repository()
        with temp:
            schema={'type':'object','required':['status'],'properties':{'status':{'const':'ready'}}}
            output={'template':{'$value':'${{ steps.script.output }}','pointer':'/result'},'schema':schema,'markdown':'{{ /status }}'}
            contract={'schema':schema,'script_output':output};raw=b'{"result":{"status":"ready"}}'
            self.assertEqual({'status':'ready'},decode_contract(raw,contract))
            (root/'native.stdout').write_bytes(raw)
            (root/'diagnostic.json').write_text(json.dumps({'code':'output-delivery-failed','native_exit_code':0,'exit_code':1}))
            self.assertEqual({'status':'ready'},recover_failed_delivery(root,schema,contract=contract))
            (root/'diagnostic.json').write_text(json.dumps({'code':'invalid-output','native_exit_code':0,'exit_code':1}))
            with self.assertRaises(ExecutionError):recover_failed_delivery(root,schema,contract=contract)

    def test_recipe_resolves_then_validates_script_inputs(self):
        temp,root=self.repository()
        with temp:
            self.prepare(root)
            commands=root/'.ai-evo-prj/skills/catalog/commands'
            producer=commands/'abc-produce';producer.mkdir()
            (producer/'SKILL.md').write_text(fixtures.VALID_COMMAND.replace('abc-inspect','abc-produce'))
            directory=root/'.ai-evo-prj/skills/catalog/recipes/abc-recipe-flow';directory.mkdir(parents=True)
            (directory/'SKILL.md').write_text(fixtures.VALID_FLOW_SKILL)
            (directory/'recipe.yaml').write_text(yaml.safe_dump({
                'version':'1.0','name':'abc-recipe-flow','inputs':{},
                'steps':[{'id':'produce','uses':'abc-produce'},
                         {'id':'record','uses':'abc-inspect','with':{'text':'resolved','data':'${{ steps.produce.output }}'}}],
                'outputs':{'result':{'value':'${{ steps.record.output }}'}}}))
            result=self.run_cli(root,'runtime','recipe','plan','abc-recipe-flow','--adapter','codex')
            self.assertEqual(0,result.returncode,result.stderr)
            plan=json.loads(result.stdout)
            valid=[{'step':'produce','status':'succeeded','output':'{"value":"from previous step"}'}]
            transition=advance_recipe({'plan':plan,'results':valid})
            self.assertEqual('ready',transition['status'])
            self.assertEqual('delegated',transition['step']['application']['mode'])
            executed=self.execute(root,transition['step'])
            self.assertEqual(0,executed.returncode,executed.stderr)
            self.assertEqual('from previous step',json.loads(executed.stdout)['items'][-1])
            with self.assertRaises(ExecutionError):
                advance_recipe({'plan':plan,'results':[{'step':'produce','status':'succeeded','output':'{}'}]})
