import json
import io
from unittest.mock import patch
from pathlib import Path
import tempfile
import unittest

from ai_evo_skills.outcome_resolution import resolve
from ai_evo_skills.outcome_resolution_cache import propose, verify, review_bundle, latest_source


SCHEMA = {'type': 'object', 'required': ['status'],
          'properties': {'status': {'type': 'string'}, 'phase': {'type': 'string'}},
          'x-ai-evo-stop-statuses': ['unknown'],
          'x-ai-evo-resolution': {'version': 1, 'rules': [
              {'status': 'blocked', 'reason_code': 'known_block', 'next_actions': [], 'fallback': True}]}}
PLAN = {'application': {'output_contract': {'schema': SCHEMA}}}


class OutcomeResolutionCacheTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.worklog = Path(self.temporary.name)
        self.root = self.worklog / 'issue-12' / 'attempt-01'
        self.root.mkdir(parents=True)
        (self.root / 'action.json').write_text('{"command":"status","status":"completed"}')

    def artifact(self, name, status, schema=SCHEMA):
        folder = self.root / name
        folder.mkdir()
        output = {'status': status, 'phase': 'base'}
        for filename, value in [('plan.json', {'application': {'output_contract': {'schema': schema}}}), ('output.json', output),
                                ('diagnostic.json', {'exit_code': 0}),
                                ('resolution.json', resolve(schema, output))]:
            (folder / filename).write_text(json.dumps(value))
        return folder

    def proposal(self):
        return {'schema_version': 1, 'action': 'status',
                'reason_code': 'unknown_status_recovered', 'match': {'phase': 'base'},
                'rationale': 'Check the current validated result before selecting a route.',
                'expected_status': 'ready', 'evidence': ['source/output.json']}

    def test_proposal_and_observed_postcondition_remain_review_only(self):
        source = self.artifact('source', 'unknown')
        after = self.artifact('after', 'ready')
        candidate = propose(self.worklog, 12, 'attempt-01', source, self.proposal())
        self.assertEqual('proposed', candidate['state'])
        self.assertEqual(candidate, propose(self.worklog, 12, 'attempt-01', source, self.proposal()))
        result = verify(self.worklog, 12, 'attempt-01', candidate['id'], after, 'action.json')
        self.assertEqual('postcondition-observed', result['state'])
        self.assertTrue(result['review_required'])
        bundle = review_bundle(self.worklog, 12, 'attempt-01', candidate['id'])
        self.assertFalse(bundle['active'])
        self.assertEqual('unknown_status_recovered', bundle['draft_catalog_rule']['reason_code'])
        self.assertEqual(['status'], bundle['draft_catalog_rule']['next_actions'])
        self.assertEqual('unmapped', resolve(SCHEMA, {'status': 'unknown'})['mapping'])
        reviewed = json.loads(json.dumps(SCHEMA))
        reviewed['x-ai-evo-resolution']['rules'].insert(0, bundle['draft_catalog_rule'])
        self.assertEqual('unknown_status_recovered',
                         resolve(reviewed, {'status': 'unknown', 'phase': 'base'})['reason_code'])
        self.assertEqual('unmapped', resolve(reviewed, {'status': 'unknown', 'phase': 'other'})['mapping'])
        self.assertEqual(result, verify(self.worklog, 12, 'attempt-01', candidate['id'], after, 'action.json'))
        self.assertFalse(any(self.root.glob('**/output.schema.json')))

    def test_changed_evidence_and_unmet_postcondition_rejected(self):
        source = self.artifact('source', 'unknown')
        after = self.artifact('after', 'blocked')
        candidate = propose(self.worklog, 12, 'attempt-01', source, self.proposal())
        with self.assertRaisesRegex(ValueError, 'postcondition was not observed'):
            verify(self.worklog, 12, 'attempt-01', candidate['id'], after, 'action.json')
        (source / 'output.json').write_text('{"status":"changed"}')
        with self.assertRaisesRegex(ValueError, 'evidence changed'):
            verify(self.worklog, 12, 'attempt-01', candidate['id'], after, 'action.json')

    def test_only_unmapped_source_in_same_attempt_is_accepted(self):
        fallback = self.artifact('fallback', 'blocked')
        proposal = {**self.proposal(), 'evidence': ['fallback/output.json']}
        self.assertEqual('proposed', propose(self.worklog, 12, 'attempt-01', fallback, proposal)['state'])
        reviewed = json.loads(json.dumps(SCHEMA))
        reviewed['x-ai-evo-resolution']['rules'][0].pop('fallback')
        known = self.artifact('known', 'blocked', reviewed)
        with self.assertRaisesRegex(ValueError, 'already has a specific catalog mapping'):
            propose(self.worklog, 12, 'attempt-01', known, self.proposal())
        outside = self.worklog / 'other'
        outside.mkdir()
        with self.assertRaisesRegex(ValueError, 'outside the issue attempt'):
            propose(self.worklog, 12, 'attempt-01', outside, self.proposal())

    def test_latest_source_requires_replayable_artifact(self):
        source = self.artifact('source', 'unknown')
        self.artifact('successful-result', 'ready')
        self.assertEqual(source, latest_source(self.worklog, 12, 'attempt-01'))
        (source / 'resolution.json').write_text('{}')
        self.assertIsNone(latest_source(self.worklog, 12, 'attempt-01'))

    def test_cli_round_trip_uses_same_validated_cache(self):
        from ai_evo_skills.cli import parser
        source = self.artifact('source', 'unknown')
        after = self.artifact('after', 'ready')
        proposal_path = self.root / 'proposal.json'
        proposal_path.write_text(json.dumps(self.proposal()))
        root = parser()
        base = ['work', 'resolutions']
        operations = [
            ['propose', '--issue', '12', '--attempt', 'attempt-01',
             '--source', str(source), '--proposal', str(proposal_path)],
        ]
        with patch('ai_evo_skills.cli.resolve_worklog_root', return_value=self.worklog):
            stream = io.StringIO()
            with patch('sys.stdout', stream):
                args = root.parse_args(base + operations[0]); args.func(args)
            candidate = json.loads(stream.getvalue())
            stream = io.StringIO()
            with patch('sys.stdout', stream):
                args = root.parse_args(base + ['verify', '--issue', '12', '--attempt', 'attempt-01',
                    '--candidate-id', candidate['id'], '--after', str(after),
                    '--action-evidence', 'action.json']); args.func(args)
            self.assertEqual('postcondition-observed', json.loads(stream.getvalue())['state'])
            stream = io.StringIO()
            with patch('sys.stdout', stream):
                args = root.parse_args(base + ['review-bundle', '--issue', '12',
                    '--attempt', 'attempt-01', '--candidate-id', candidate['id']]); args.func(args)
            self.assertFalse(json.loads(stream.getvalue())['active'])

    def test_review_rechecks_action_receipt_and_rejects_fake_recipe_replay(self):
        source = self.artifact('source', 'unknown')
        after = self.artifact('after', 'ready')
        candidate = propose(self.worklog, 12, 'attempt-01', source, self.proposal())
        verify(self.worklog, 12, 'attempt-01', candidate['id'], after, 'action.json')
        (self.root / 'action.json').write_text('{"command":"different"}')
        with self.assertRaisesRegex(ValueError, 'verification evidence changed|candidate already has another verification'):
            review_bundle(self.worklog, 12, 'attempt-01', candidate['id'])
        (self.root / 'action.json').write_text('{"command":"status","status":"completed"}')
        fake = self.root / 'fake-recipe'
        fake.mkdir()
        for name, value in [('plan.json', {}), ('results.json', {'results': []}),
                            ('complete.json', {'status': 'complete', 'output': '{"status":"ready"}'}),
                            ('resolution.json', resolve(SCHEMA, {'status': 'ready'}))]:
            (fake / name).write_text(json.dumps(value))
        from ai_evo_skills.execution import ExecutionError
        with self.assertRaises((ExecutionError, ValueError, KeyError)):
            verify(self.worklog, 12, 'attempt-01', candidate['id'], fake, 'action.json')

    def test_invalid_proposal_and_tampered_candidate_rejected(self):
        source = self.artifact('source', 'unknown')
        after = self.artifact('after', 'ready')
        with self.assertRaisesRegex(ValueError, 'invalid resolution proposal'):
            propose(self.worklog, 12, 'attempt-01', source, {**self.proposal(), 'action': '!push'})
        with self.assertRaisesRegex(ValueError, 'postcondition must change'):
            propose(self.worklog, 12, 'attempt-01', source, {**self.proposal(), 'expected_status': 'unknown'})
        with self.assertRaisesRegex(ValueError, 'not grounded'):
            propose(self.worklog, 12, 'attempt-01', source, {**self.proposal(), 'match': {'phase': 'other'}})
        candidate = propose(self.worklog, 12, 'attempt-01', source, self.proposal())
        path = self.root / 'resolution-candidates' / (candidate['id'] + '.json')
        changed = json.loads(path.read_text())
        changed['proposal']['rationale'] = 'another claim'
        path.write_text(json.dumps(changed))
        with self.assertRaisesRegex(ValueError, 'candidate contents changed'):
            verify(self.worklog, 12, 'attempt-01', candidate['id'], after, 'action.json')
