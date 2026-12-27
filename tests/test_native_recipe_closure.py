"""Native closure transport uses the mapped project verifier before recipe recovery."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ai_evo_skills.human_confirmation_mcp import HumanInputServer


class Client:
    def __init__(self):self.messages=[]
    def write(self,text):self.messages.append(json.loads(text));return len(text)
    def flush(self):pass
    def readline(self,limit=-1):return ''


class NativeRecipeClosureTest(unittest.TestCase):
    def test_codex_and_claude_use_project_mapping_and_revalidate_before_suffix(self):
        for adapter in ('codex','claude'):
            with self.subTest(adapter=adapter),tempfile.TemporaryDirectory() as temporary:
                workspace=Path(temporary)
                (workspace/'.ai-evo').mkdir()
                source=workspace/'.ai-evo-work/issue-42/native-recipe/original'
                source.mkdir(parents=True)
                client=Client();server=HumanInputServer(workspace,adapter,client,client)
                server.handle({'id':0,'method':'initialize','params':{'capabilities':{}}})
                checked={'status':'ready','issue':42,'adapter':adapter,
                         'recipe':'demo-recipe-review','session_name':'issue-42/attempt-01/05-review-attempt-01',
                         'inputs':{'issue':'42'},'recovery':{'source':{'plan':{},'results':[]},
                         'dependencies':{'source':'a'*64},'expected_steps':['verify_layer'],
                         'next_step':'save_result','suffix_policy':'guarded-script'}}
                def execute(name,selected,inputs,directory,timeout,*,recovery,verify_recovery):
                    self.assertEqual((checked['recipe'],adapter,checked['inputs'],checked['recovery']),
                                     (name,selected,inputs,recovery))
                    self.assertTrue(verify_recovery()['ready'])
                    return 'verified' if adapter == 'codex' else '{"status":"verified"}'
                with (patch('ai_evo_skills.native_refinement_answer._developer',return_value='developer-42'),
                      patch('ai_evo_skills.conversation_plan_validation.local_handoff_script',
                            return_value=workspace/'project-verifier') as mapping,
                      patch('ai_evo_skills.conversation_plan_validation._call',return_value=checked) as verifier,
                      patch('ai_evo_skills.conversation_skill_runner.execute_resolved_recipe',side_effect=execute)):
                    server.handle({'id':1,'method':'tools/call','params':{
                        'name':'resume_recipe_closure','arguments':{'issue':42,'artifacts_dir':str(source)}}})
                value=client.messages[-1]['result']['structuredContent']
                self.assertEqual('complete',value['status'],value)
                self.assertEqual('issue-42/attempt-01/05-review-attempt-01',value['session'])
                self.assertEqual('verified' if adapter == 'codex' else {'status':'verified'},
                                 value['output'])
                self.assertEqual(2,verifier.call_count)
                self.assertEqual('native_recipe_closure',mapping.call_args.args[2])

    def test_changed_project_evidence_cannot_authorize_execution(self):
        with tempfile.TemporaryDirectory() as temporary:
            workspace=Path(temporary);(workspace/'.ai-evo').mkdir()
            source=workspace/'.ai-evo-work/issue-42/native-recipe/original';source.mkdir(parents=True)
            client=Client();server=HumanInputServer(workspace,'claude',client,client)
            server.handle({'id':0,'method':'initialize','params':{'capabilities':{}}})
            checked={'status':'ready','issue':42,'adapter':'claude','recipe':'demo-recipe-review',
                     'session_name':'issue-42/attempt-01/05-review-attempt-01','inputs':{'issue':'42'},
                     'recovery':{'source':{'plan':{},'results':[]},'dependencies':{},
                                 'expected_steps':[],'next_step':'save_result'}}
            changed={**checked,'session_name':'issue-42/attempt-02/05-review-attempt-01'}
            def execute(*args,verify_recovery,**kwargs):
                self.assertFalse(verify_recovery()['ready'])
                raise RuntimeError('project revalidation rejected changed evidence')
            with (patch('ai_evo_skills.native_refinement_answer._developer',return_value='developer-42'),
                  patch('ai_evo_skills.conversation_plan_validation.local_handoff_script',
                        return_value=workspace/'project-verifier'),
                  patch('ai_evo_skills.conversation_plan_validation._call',side_effect=[checked,changed]),
                  patch('ai_evo_skills.conversation_skill_runner.execute_resolved_recipe',side_effect=execute)):
                server.handle({'id':1,'method':'tools/call','params':{
                    'name':'resume_recipe_closure','arguments':{'issue':42,'artifacts_dir':str(source)}}})
            self.assertIn('revalidation rejected',str(client.messages[-1]))


if __name__=='__main__':unittest.main()
