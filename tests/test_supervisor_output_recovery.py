import json
from pathlib import Path
import sys
import tempfile
import unittest

from ai_evo_skills.agent_runner import CatalogAgentRunner, _completed_supervisor_result
from ai_evo_skills.conversation_models import ConversationError


class SupervisorOutputRecoveryTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.turn = 'a' * 32
        self.owner = f'conversation:discord:tester:{self.turn}'
        self.inputs = {'issue': '42', 'profile': 'supervised-draft-prs',
                       'owner': self.owner, 'turn_id': self.turn, 'response_language': 'it'}
        self.artifacts = self.root / 'artifacts' / self.turn
        self.artifacts.mkdir(parents=True)
        self.plan = {'handoff': {'recipe_coordinator': True}, 'application': {
            'mode': 'delegated', 'executor': 'codex',
            'output_contract': {'format': 'json-object', 'schema': {'type': 'object'}},
        }}
        self.receipt_root = self.root / '.ai-evo-work/issue-42/supervisor'
        run = self.receipt_root / 'runs/run-020'
        run.mkdir(parents=True)
        (self.root / '.ai-evo-work/daily-activities').mkdir(parents=True)
        (self.root / '.ai-evo-work/daily-activities/2026-12-05.md').write_text('done\n')
        self.write(self.receipt_root / 'state.json', {
            'schema_version': 1, 'issue': 42, 'status': 'completed',
            'profile': 'supervised-draft-prs', 'supervisor': self.owner,
            'current_assignment': 'run-020',
        })
        self.write(run / 'assignment.json', {
            'schema_version': 1, 'assignment_id': 'run-020', 'issue': 42,
            'profile': 'supervised-draft-prs', 'supervisor': self.owner,
            'turn_id': self.turn, 'status': 'completed', 'outcome': 'completed-draft-prs',
        })
        self.write(run / 'run.json', {
            'schema_version': 1, 'assignment_id': 'run-020', 'status': 'completed',
            'final_summary': 'final-summary.json', 'completed_at': '2026-12-05T16:22:16Z',
        })
        self.write(run / 'final-summary.json', {
            'schema_version': 1, 'issue': 42, 'profile': 'supervised-draft-prs',
            'status': 'completed-draft-prs',
            'pull_requests': [{'number': 99, 'url': 'https://example.invalid/pr/99'}],
        })
        self.write(self.artifacts / 'diagnostic.json', {
            'code': 'invalid-output', 'native_exit_code': 0, 'exit_code': 1,
        })

    @staticmethod
    def write(path, value):
        path.write_text(json.dumps(value), encoding='utf-8')

    def test_recovers_completed_supervisor_turn_from_matching_receipts(self):
        fake = self.root / 'fake-cli.py'
        fake.write_text('''import json, pathlib, sys
if 'plan' in sys.argv:
    print(json.dumps({'with': {}, 'handoff': {'recipe_coordinator': True}, 'application': {
        'mode': 'delegated', 'executor': 'codex',
        'output_contract': {'format': 'json-object', 'schema': {'type': 'object'}}}}))
else:
    print('Workflow completed in prose.')
    sys.exit(1)
''')
        runner = CatalogAgentRunner(self.root, executable=(sys.executable, str(fake)))
        value = runner.run(self.turn, 'project-supervisor', 'codex', self.inputs, self.artifacts)
        self.assertEqual('completed-draft-prs', value.value['status'])
        self.assertIn('#99', value.value['reason'])
        self.assertEqual(42, value.value['issue'])

    def test_rejects_receipts_from_another_turn_or_failure(self):
        self.assertIsNone(_completed_supervisor_result(
            self.root, self.artifacts, self.plan, {**self.inputs, 'turn_id': 'b' * 32}, self.turn))
        self.write(self.artifacts / 'diagnostic.json', {
            'code': 'native-execution-failed', 'native_exit_code': 1,
        })
        self.assertIsNone(_completed_supervisor_result(
            self.root, self.artifacts, self.plan, self.inputs, self.turn))


if __name__ == '__main__':
    unittest.main()
