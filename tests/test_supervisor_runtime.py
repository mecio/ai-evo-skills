import copy
import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from ai_evo_skills.supervisor_runtime import SupervisorLoop,mapped,bind_assessment


class Crash(BaseException):pass


class SupervisorRuntimeTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.request={'issue':'42','profile':'local','owner':'owner','turn_id':'turn'}
        self.calls=[];self.executions=0;self.assessments=0;self.closed=0;self.daily_calls=0
        self.completed=False;self.pause=False;self.crash=False;self.recover_output=None;self.daily_error=False;self.daily_crash=False;self.ready=True

    def project(self,operation,value):
        self.calls.append(operation)
        if operation=='start':return {'context':{**self.request,'assignment_id':'run-001'},'max_transitions':4}
        if operation=='inspect':return {'snapshot_id':'snapshot','evidence':[]}
        if operation=='prepare':
            decision={'issue':42,'profile':'local','action':'finalize' if self.completed else 'execute-recipe','recipe':'project-recipe','inputs':{}}
            return {'decision':decision,'receipt':{'event':{'decision':decision,'assignment_id':'run-001'}},'result':None}
        if operation=='verify':return {'ready':self.ready}
        if operation=='outcome':
            if value['execution']['status']=='paused':self.closed+=1;return {'result':{'status':'handoff-required'}}
            self.completed=True;return {'result':None,'request':value['request']}
        if operation=='finalize':self.closed+=1;return {'summary':{'status':'completed-local'},'daily_required':True,'daily_inputs':{}}
        if operation=='finish':return {'status':value['summary']['status'],'daily_activity':value.get('daily') or {'status':'pending'}}
        if operation=='abort':self.closed+=1;return {'status':'blocked','reason':value['reason']}
        raise AssertionError(operation)

    def assess(self,view,path):self.assessments+=1;return {'action':'proceed'}
    def execute(self,decision,path):
        self.executions+=1
        if self.crash:raise Crash()
        return {'status':'paused' if self.pause else 'complete','output':{},'artifacts':str(path)}
    def daily(self,inputs,path):
        self.daily_calls+=1
        if self.daily_crash:raise Crash()
        if self.daily_error:raise RuntimeError('publisher unavailable')
        return {'status':'updated'}
    def loop(self,adapter='codex'):
        return SupervisorLoop(self.root/adapter,self.request,adapter,self.project,self.assess,self.execute,
                              lambda *args:self.recover_output,self.daily)

    def test_host_binds_semantic_assessment_to_verified_snapshot(self):
        view={'snapshot_id':'snapshot','evidence':[{'id':'one'},{'id':'two'}]}
        bound=bind_assessment(view,{'action':'proceed','reason':'Reviewed','findings':[]})
        self.assertEqual('snapshot',bound['snapshot_id'])
        self.assertEqual(['one','two'],bound['reviewed_evidence_ids'])
        self.assertEqual('proceed',bound['action'])
        with self.assertRaisesRegex(ValueError,'reviewed_evidence_ids differs'):
            bind_assessment(view,{**bound,'reviewed_evidence_ids':['one','typo']})
        with self.assertRaisesRegex(ValueError,'snapshot_id differs'):
            bind_assessment(view,{**bound,'snapshot_id':'stale'})

    def test_both_adapters_use_host_loop_and_replay_final_result(self):
        for adapter in ('codex','claude'):
            self.completed=False
            before=self.executions;loop=self.loop(adapter);result=loop.run()
            self.assertEqual('completed-local',result['status']);self.assertEqual(before+1,self.executions)
            self.assertEqual(result,loop.run());self.assertEqual(before+1,self.executions)
        self.assertEqual(4,self.assessments);self.assertEqual(2,self.closed)

    def test_oracle_precedes_assessment_and_rejects_ungranted_recipe(self):
        def project(operation, value):
            if operation == 'inspect':
                self.calls.append(operation)
                return {'snapshot_id': 'snapshot', 'report': {'status': 'ready'}, 'evidence': []}
            return self.project(operation, value)
        seen = []
        def oracle(view, path):
            seen.append('oracle')
            return {'schema_version': 1, 'snapshot_id': view['snapshot_id'],
                    'report_status': 'ready', 'mapping': 'mapped',
                    'reason_code': 'ready', 'candidates': ['project-recipe'],
                    'allowed_recipes': ['project-recipe']}
        def assess(view, route, path):
            seen.append('assessment')
            self.assertEqual(['project-recipe'], route['allowed_recipes'])
            return {'action': 'proceed'}
        loop = SupervisorLoop(self.root/'oracle', self.request, 'codex', project,
                              assess, self.execute, lambda *args: None, self.daily, oracle=oracle)
        self.assertEqual('completed-local', loop.run()['status'])
        self.assertEqual(['oracle', 'assessment', 'oracle', 'assessment'], seen)
        self.assertEqual(1, self.executions)

        self.completed = False
        self.executions = 0
        def denied(view, path):
            return {**oracle(view, path), 'allowed_recipes': []}
        blocked = SupervisorLoop(self.root/'denied', self.request, 'codex', project,
                                 lambda view, route, path: {'action': 'proceed'}, self.execute, lambda *args: None, self.daily, oracle=denied).run()
        self.assertEqual('blocked', blocked['status'])
        self.assertIn('oracle did not authorize', blocked['reason'])
        self.assertEqual(0, self.executions)

    def test_pause_stops_without_finalizing_or_running_daily(self):
        self.pause=True;result=self.loop().run()
        self.assertEqual('handoff-required',result['status']);self.assertEqual(1,self.closed);self.assertEqual(0,self.daily_calls)
        self.assertNotIn('finalize',self.calls)

    def test_crash_with_uncertain_recipe_never_reexecutes(self):
        self.crash=True
        with self.assertRaises(Crash):self.loop().run()
        self.crash=False;result=self.loop().run()
        self.assertEqual('blocked',result['status']);self.assertEqual(1,self.executions);self.assertEqual(1,self.closed)
        self.assertIn('result-unavailable',result['reason'])

    def test_crash_with_verified_runtime_result_continues_without_reexecute(self):
        self.crash=True
        with self.assertRaises(Crash):self.loop().run()
        self.recover_output={'status':'complete','output':{},'artifacts':'saved'}
        result=self.loop().run();self.assertEqual('completed-local',result['status']);self.assertEqual(1,self.executions)

    def test_daily_failure_preserves_workflow_success(self):
        self.daily_error=True;result=self.loop().run()
        self.assertEqual('completed-local',result['status']);self.assertEqual('pending',result['daily_activity']['status']);self.assertEqual(1,self.closed)

    def test_crash_during_daily_does_not_repeat_publication_or_finalization(self):
        self.daily_crash=True
        with self.assertRaises(Crash):self.loop().run()
        self.daily_crash=False;result=self.loop().run()
        self.assertEqual('completed-local',result['status']);self.assertEqual(1,self.daily_calls);self.assertEqual(1,self.closed)

    def test_stale_evidence_stops_before_execution(self):
        self.ready=False;result=self.loop().run();self.assertEqual('blocked',result['status']);self.assertEqual(0,self.executions)

    def test_changed_request_or_adapter_cannot_reuse_journal(self):
        self.loop().run();self.request['issue']='43'
        with self.assertRaisesRegex(ValueError,'another request'):self.loop().run()

    def test_semantic_failure_releases_assignment(self):
        loop=self.loop();loop.assess=lambda *a:(_ for _ in ()).throw(ValueError('invalid semantic output'))
        result=loop.run();self.assertEqual('blocked',result['status']);self.assertEqual(1,self.closed);self.assertEqual(0,self.executions)

    def test_mapping_requires_read_only_semantics_and_distinct_roles(self):
        scripts=self.root/'scripts';scripts.mkdir();program=scripts/'lifecycle';program.write_text('');program.chmod(0o700)
        roles={'supervisor_workflow':'example-supervisor','supervisor_assessment':'example-assessment','supervisor_daily_report':'example-daily'}
        registry={name:SimpleNamespace(kind='command',execution_policy={'workspace':'read-only','network':'disabled','capabilities':[]}) for name in roles.values()}
        context=SimpleNamespace(skill_roles=roles,script_roles={'supervisor_lifecycle':'lifecycle'},project=self.root,registry=registry)
        self.assertEqual(program,mapped(context)[1])
        registry['example-assessment'].execution_policy['capabilities']=['write']
        with self.assertRaisesRegex(ValueError,'without capabilities'):mapped(context)
        registry['example-assessment'].execution_policy={'workspace':'read-only','network':'disabled','capabilities':[]}
        roles['supervisor_oracle']=roles['supervisor_assessment']
        with self.assertRaisesRegex(ValueError,'distinct catalog command'):mapped(context)

    def test_host_entry_routes_semantics_recipes_and_daily_for_both_adapters(self):
        from ai_evo_skills.supervisor_runtime import execute_host
        from ai_evo_skills.output_contract import recover_failed_delivery
        scripts=self.root/'scripts';scripts.mkdir();program=scripts/'lifecycle';program.write_text('');program.chmod(0o700)
        roles={'supervisor_workflow':'example-supervisor','supervisor_assessment':'example-assessment','supervisor_daily_report':'example-daily'}
        policy={'workspace':'read-only','network':'disabled','capabilities':[]}
        schema={'type':'object','required':['status'],'properties':{'status':{'type':'string'}}}
        registry={name:SimpleNamespace(name=name,kind='command',execution_policy=policy) for name in roles.values()}
        registry['project-recipe']=SimpleNamespace(kind='recipe')
        skill=registry[roles['supervisor_workflow']];skill.path=self.root/'SKILL.md';skill.output_schema=schema
        skill.input_contract={'input_schema':{'type':'object','properties':{k:{'type':'string'} for k in self.request},'additionalProperties':False},'codecs':{}}
        context=SimpleNamespace(skill_roles=roles,script_roles={'supervisor_lifecycle':'lifecycle'},project=self.root,
            registry=registry,repo=self.root,adapters={'codex':{},'claude':{}},profiles={'local':{'resources':{'network':'disabled'}}})
        def project_run(argv,**kwargs):
            self.assertEqual(str(program),argv[0]);self.assertEqual(context.repo,kwargs['cwd'])
            return SimpleNamespace(returncode=0,stdout=json.dumps(self.project(argv[1],json.loads(kwargs['input']))),stderr='')
        def plan(arguments,**kwargs):
            self.assertEqual(('runtime','command','plan'),arguments[:3])
            self.assertIn(arguments[3],(roles['supervisor_assessment'],roles['supervisor_daily_report']))
            self.assertEqual(adapter,arguments[arguments.index('--adapter')+1])
            return json.dumps({'uses':arguments[3],'with':kwargs['supplied'],'application':{}})
        def model(step,path,index,timeout):
            self.assertEqual({'response_language':'it','output_adapter':'discord'}, step['application']['conversation_presentation'])
            self.assertNotIn('response_language', step['with'])
            if step['uses']==roles['supervisor_assessment']:
                self.assertEqual('snapshot',json.loads(step['with']['snapshot'])['snapshot_id'])
                return json.dumps(self.assess({},path))
            return json.dumps(self.daily(step['with'],path))
        def recipe(name,selected,inputs,path,timeout):
            self.assertEqual('project-recipe',name);self.assertEqual(adapter,selected)
            self.executions+=1;return '{}'
        for adapter in ('codex','claude'):
            self.completed=False
            step={'uses':skill.name,'skill_path':str(skill.path),'with':self.request,
                'application':{'working_directory':str(self.root),'execution_policy':policy,'output_contract':{'schema':schema},
                    'profile':{'profile':'local'},'executor':adapter,
                    'conversation_presentation':{'response_language':'it','output_adapter':'discord'}}}
            directory=self.root/('host-'+adapter)
            with patch('ai_evo_skills.supervisor_runtime.subprocess.run',side_effect=project_run), \
                    patch('ai_evo_skills.conversation_skill_runner._call',side_effect=plan), \
                    patch('ai_evo_skills.conversation_skill_runner._execute_step',side_effect=model), \
                    patch('ai_evo_skills.conversation_skill_runner.execute_resolved_recipe',side_effect=recipe):
                result=execute_host(context,step,artifacts_dir=directory,timeout=30)
                self.assertEqual('completed-local',result['value']['status'])
                self.assertEqual(result,execute_host(context,step,artifacts_dir=directory,timeout=30))
            self.assertEqual(result['value'],json.loads((directory/'output.json').read_text()))
            diagnostic=directory/'diagnostic.json';data=json.loads(diagnostic.read_text())
            data.update(code='output-delivery-failed',exit_code=1);diagnostic.write_text(json.dumps(data))
            self.assertEqual(result['value'],recover_failed_delivery(directory,schema))
        self.assertEqual(2,self.executions);self.assertEqual(4,self.assessments);self.assertEqual(2,self.daily_calls)

    def test_unmapped_transition_uses_separate_read_only_oracle_ai_session(self):
        from ai_evo_skills.supervisor_runtime import execute_host
        scripts=self.root/'scripts';scripts.mkdir()
        program=scripts/'lifecycle';program.write_text('');program.chmod(0o700)
        roles={'supervisor_workflow':'example-supervisor',
               'supervisor_assessment':'example-assessment',
               'supervisor_oracle':'example-oracle',
               'supervisor_daily_report':'example-daily'}
        policy={'workspace':'read-only','network':'disabled','capabilities':[]}
        schema={'type':'object','required':['status'],'properties':{'status':{'type':'string'}}}
        registry={name:SimpleNamespace(name=name,kind='command',execution_policy=policy)
                  for name in roles.values()}
        registry['project-recipe']=SimpleNamespace(kind='recipe')
        skill=registry[roles['supervisor_workflow']]
        skill.path=self.root/'SKILL.md';skill.output_schema=schema
        skill.input_contract={'input_schema':{'type':'object','properties':{
            key:{'type':'string'} for key in self.request},'additionalProperties':False},'codecs':{}}
        context=SimpleNamespace(skill_roles=roles,script_roles={'supervisor_lifecycle':'lifecycle'},
            project=self.root,registry=registry,repo=self.root,adapters={'codex':{}},
            profiles={'local':{'resources':{'network':'disabled'}}})
        calls=[]
        def project(operation, value):
            if operation=='start':
                return {'context':{**self.request,'assignment_id':'run-001'},'max_transitions':2}
            if operation=='inspect':
                return {'snapshot_id':'snapshot','report':{'status':'ready'},
                        'evidence':[{'id':'evidence-1'}]}
            if operation=='oracle':
                return {'schema_version':1,'snapshot_id':'snapshot','report_status':'ready',
                        'mapping':'unmapped','reason_code':'unmapped_status',
                        'candidates':['project-recipe'],'allowed_recipes':[]}
            if operation=='prepare':
                self.assertEqual('snapshot', value['assessment']['snapshot_id'])
                self.assertEqual(['evidence-1'], value['assessment']['reviewed_evidence_ids'])
                decision={'issue':42,'profile':'local','action':'execute-recipe',
                          'recipe':'project-recipe','inputs':{}}
                return {'decision':decision,'receipt':{'event':{'decision':decision,
                        'assignment_id':'run-001'}},'result':None}
            if operation=='verify':return {'ready':True}
            if operation=='outcome':return {'result':{'status':'handoff-required'}}
            if operation=='abort':return {'status':'blocked','reason':value['reason']}
            raise AssertionError(operation)
        def project_run(argv,**kwargs):
            return SimpleNamespace(returncode=0,stdout=json.dumps(project(
                argv[1],json.loads(kwargs['input']))),stderr='')
        def plan(arguments,**kwargs):
            return json.dumps({'uses':arguments[3],'with':kwargs['supplied'],'application':{}})
        def model(step,path,index,timeout):
            calls.append((step['uses'],str(path)))
            if step['uses']==roles['supervisor_oracle']:
                return json.dumps({'schema_version':1,'snapshot_id':'snapshot',
                    'recipe':'project-recipe','reason_code':'evidence_supports_candidate',
                    'evidence_ids':['evidence-1'],'reason':'The verified report names this candidate.'})
            self.assertEqual(['project-recipe'],json.loads(step['with']['oracle'])['allowed_recipes'])
            return json.dumps({'action':'proceed'})
        step={'uses':skill.name,'skill_path':str(skill.path),'with':self.request,
              'application':{'working_directory':str(self.root),'execution_policy':policy,
                  'output_contract':{'schema':schema},'profile':{'profile':'local'},
                  'executor':'codex'}}
        with patch('ai_evo_skills.supervisor_runtime.subprocess.run',side_effect=project_run), \
                patch('ai_evo_skills.conversation_skill_runner._call',side_effect=plan), \
                patch('ai_evo_skills.conversation_skill_runner._execute_step',side_effect=model), \
                patch('ai_evo_skills.conversation_skill_runner.execute_resolved_recipe',
                      return_value='{}') as recipe:
            result=execute_host(context,step,artifacts_dir=self.root/'host-oracle',timeout=30)
        self.assertEqual('handoff-required',result['value']['status'])
        self.assertEqual([roles['supervisor_oracle'],roles['supervisor_assessment']],
                         [name for name,_ in calls])
        self.assertNotEqual(calls[0][1],calls[1][1])
        recipe.assert_called_once()

    def test_project_start_question_finishes_without_semantic_assessment(self):
        def project(operation, value):
            self.assertEqual('start', operation)
            return {'context':{'assignment_id':'run-001'},'max_transitions':4,
                    'result':{'status':'handoff-required','reason':'Choose an entrypoint'}}
        loop=SupervisorLoop(self.root/'initial',self.request,'claude',project,self.assess,self.execute,
                            lambda *args:None,self.daily)
        result=loop.run()
        self.assertEqual('handoff-required',result['status'])
        self.assertEqual(result,loop.run())
        self.assertEqual(0,self.assessments)
        self.assertEqual(0,self.executions)
        self.assertEqual(0,self.daily_calls)
