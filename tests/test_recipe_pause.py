import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from ai_evo_skills.conversation_skill_runner import execute_resolved_recipe

class RecipePauseTest(unittest.TestCase):
    def test_external_runner_stops_before_checkpoint_and_preserves_reason(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory=Path(temporary)
            step={'id':'implement_issue'}
            pause={'status':'clarification-required','reason':'missing dependency','response':'Choose base'}
            def execute(step,directory,index,timeout):
                path=directory/f'step-{index:03d}'
                path.mkdir()
                (path/'pause.json').write_text(json.dumps(pause))
                (path/'diagnostic.json').write_text(json.dumps({'code':'command-paused'}))
                raise RuntimeError('command paused')
            with patch('ai_evo_skills.conversation_skill_runner._call', side_effect=[
                '{}',json.dumps({'status':'ready','step':step})]) as call, \
                 patch('ai_evo_skills.conversation_skill_runner._execute_step',side_effect=execute):
                result=json.loads(execute_resolved_recipe('recipe','codex',{},directory,30))
            self.assertEqual('paused',result['status'])
            self.assertEqual(pause,result['output'])
            self.assertEqual(2,call.call_count)
            records=json.loads((directory/'results.json').read_text())['results']
            self.assertEqual([{'step':'implement_issue','status':'failed','exit_code':3}],records)
