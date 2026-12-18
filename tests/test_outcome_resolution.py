import json
from pathlib import Path
import tempfile
import unittest

from ai_evo_skills.execution import ExecutionError
from ai_evo_skills.output_contract import check_schema, prepare_result, persist_result
from ai_evo_skills.outcome_resolution import resolve


class OutcomeResolutionTest(unittest.TestCase):
    def setUp(self):
        self.schema = {
            'type': 'object', 'additionalProperties': False,
            'required': ['status', 'phase'],
            'properties': {'status': {'enum': ['blocked', 'ready']},
                           'phase': {'enum': ['plan', 'implementation']}},
            'x-ai-evo-resolution': {'version': 1, 'rules': [
                {'status': 'blocked', 'reason_code': 'plan_base_behind',
                 'when': {'output': {'phase': 'plan'}, 'context': {'base_behind': True}},
                 'next_actions': ['sync_base']},
                {'status': 'blocked', 'reason_code': 'implementation_blocked',
                 'when': {'output': {'phase': 'implementation'}},
                 'next_actions': ['investigate_error']}]}}

    def test_typed_context_predicate_and_unmapped_are_deterministic(self):
        check_schema(self.schema)
        value = {'status': 'blocked', 'phase': 'plan'}
        self.assertEqual('plan_base_behind', resolve(self.schema, value,
                                                     context={'base_behind': True})['reason_code'])
        unresolved = resolve(self.schema, value, context={'base_behind': False})
        self.assertEqual('unmapped', unresolved['mapping'])
        self.assertEqual([], unresolved['next_actions'])
        self.assertEqual('implementation_blocked', resolve(
            self.schema, {'status': 'blocked', 'phase': 'implementation'})['reason_code'])

    def test_resolution_is_sidecar_not_unvalidated_command_output(self):
        value = {'status': 'blocked', 'phase': 'implementation'}
        result = prepare_result(json.dumps(value).encode(), {'schema': self.schema})
        self.assertEqual(value, result['value'])
        self.assertEqual('implementation_blocked', result['resolution']['reason_code'])
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary)
            persist_result(path, result)
            self.assertEqual(result['resolution'], json.loads((path / 'resolution.json').read_text()))

    def test_malformed_policy_is_rejected_at_contract_boundary(self):
        broken = json.loads(json.dumps(self.schema))
        broken['x-ai-evo-resolution']['rules'][0]['next_actions'] = [{'command': '!run'}]
        with self.assertRaisesRegex(ExecutionError, 'invalid outcome resolution policy'):
            check_schema(broken)
