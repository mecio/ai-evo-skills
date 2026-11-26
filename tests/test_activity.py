import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from ai_evo_skills.activity import append, coordinates_from_plan, observe_transition


class ActivityTest(unittest.TestCase):
    def test_note_ids_are_scoped_to_session(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / '.ai-evo').mkdir()
            (root / '.ai-evo-work').mkdir()
            first = append(root, 42, 'issue-42/attempt-01/a', 'enabu-recipe-02-analyze', '',
                           'Prima attività', 'progress', 'note-1')
            second = append(root, 42, 'issue-42/attempt-01/b', 'enabu-recipe-02-analyze', '',
                            'Seconda attività', 'progress', 'note-1')
            self.assertEqual(1, first['sequence'])
            self.assertEqual(2, second['sequence'])

    def test_iterated_step_completion_keeps_command(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / '.ai-evo').mkdir()
            (root / '.ai-evo-work').mkdir()
            recipe = 'enabu-recipe-04-implement-github-issue'
            command = 'enabu-cmd-implement-work'
            plan = {'recipe': recipe, 'execution': {'steps': [{
                'id': 'jobs', 'for_each': {'items': '[]'},
                'steps': [{'id': 'jobs.work', 'uses': command}],
            }]}}
            request = {'plan': plan, 'results': [{'step': 'jobs.0.work', 'status': 'succeeded', 'output': 'ok'}]}
            observe_transition(root, 42, 'issue-42/attempt-01/04-implement', request,
                               {'status': 'ready', 'step': {'id': 'jobs.1.work', 'uses': command}})
            events_path = root / '.ai-evo-work/issue-42/activity/events.jsonl'
            events = [json.loads(line) for line in events_path.read_text().splitlines()]
            self.assertEqual(command, events[0]['command'])

    def test_cli_note_writes_to_issue_worklog(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / '.ai-evo').mkdir()
            (root / '.ai-evo-work').mkdir()
            result = subprocess.run(
                [sys.executable, '-m', 'ai_evo_skills.cli', 'activity', 'note',
                 '--issue', '42', '--session', 'issue-42/attempt-01/02-analyze',
                 '--recipe', 'enabu-recipe-02-analyze-github-issue-code',
                 '--command', 'enabu-cmd-analyze-github-issue-code',
                 '--event-id', 'note-1', '--message', 'Verifica controller'],
                cwd=root, env={**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1] / 'tooling/src')},
                capture_output=True, text=True,
            )
            self.assertEqual(0, result.returncode, result.stderr)
            event = json.loads(result.stdout)
            self.assertEqual('progress', event['status'])
            self.assertEqual('Verifica controller', event['activity'])
            self.assertTrue((root / '.ai-evo-work/issue-42/activity/current.json').is_file())

    def test_coordinates_use_nested_issue_and_session(self):
        plan = {'execution': {'steps': [{'id': 'record', 'with': {
            'session_name': 'issue-10/attempt-01/subissues/issue-42/04-implement-attempt-01',
        }}]}}
        self.assertEqual((42, 'issue-10/attempt-01/subissues/issue-42/04-implement-attempt-01'),
                         coordinates_from_plan(plan))

    def test_recipe_command_progress_and_retry(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / '.ai-evo').mkdir()
            shared = root / 'shared-worklog'
            shared.mkdir()
            (root / '.ai-evo-work').symlink_to(shared, target_is_directory=True)
            session = 'issue-42/attempt-01/02-analyze-attempt-01'
            recipe = 'enabu-recipe-02-analyze-github-issue-code'
            command = 'enabu-cmd-analyze-github-issue-code'
            step = {'id': 'analyze', 'uses': command}
            request = {'plan': {'recipe': recipe, 'execution': {'steps': [step]}}, 'results': []}
            transition = {'status': 'ready', 'step': step}
            observe_transition(root, 42, session, request, transition)
            observe_transition(root, 42, session, request, transition)
            append(root, 42, session, recipe, command, 'Verifica controller', 'progress', 'note-1')
            request['results'] = [{'step': 'analyze', 'status': 'succeeded', 'output': 'ok'}]
            observe_transition(root, 42, session, request, {'status': 'complete', 'output': 'ok'})
            directory = shared / 'issue-42/activity'
            events = [json.loads(line) for line in (directory / 'events.jsonl').read_text().splitlines()]
            self.assertEqual([1, 2, 3, 4, 5], [event['sequence'] for event in events])
            self.assertEqual(['started', 'started', 'progress', 'completed', 'completed'],
                             [event['status'] for event in events])
            self.assertEqual(2, events[0]['recipe_number'])
            self.assertEqual(command, events[1]['command'])
            self.assertEqual(events[-1], json.loads((directory / 'current.json').read_text()))


if __name__ == '__main__':
    unittest.main()
