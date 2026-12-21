"""Generic project-owned next-step policies; no catalog namespace is required."""
import json
import tempfile
import unittest
from pathlib import Path

from ai_evo_skills.conversation_models import ConversationError
from ai_evo_skills.conversation_oracle import (consult, load_policy, validate_transition,
                                               validate_transition_proposal)


class ConversationOracleTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.project = Path(temporary.name)
        self.config = self.project / '.ai-evo-prj/skills/config'
        self.config.mkdir(parents=True)
        self.mapping = self.config / 'conversation-routing.yaml'
        self.policy = self.config / 'steps.json'
        self.mapping.write_text(
            'schema_version: 1\nhandoffs:\n'
            '  next_step_oracle: {kind: json-policy, path: skills/config/steps.json, protocol: 1}\n')
        self.rules = {
            'schema_version': 1,
            'allowed_declared_actions': ['plan_info', 'resume'],
            'rules': [
                {'status': 'incomplete', 'when': {'recovery_phase': 'committed'},
                 'reason_code': 'ready_to_resume', 'next_actions': ['resume']},
                {'status': 'incomplete', 'reason_code': 'needs_diagnosis',
                 'next_actions': ['investigate_error']},
                {'status': 'completed-local', 'reason_code': 'local_complete',
                 'next_actions': ['status']},
            ],
        }
        self.policy.write_text(json.dumps(self.rules))
        self.request = {'schema_version': 1, 'issue': 42, 'profile': 'local',
                        'status': 'incomplete', 'declared_next_actions': [],
                        'facts': {'recovery_phase': 'committed'}}

    def test_typed_fact_selects_route_and_other_project_can_choose_differently(self):
        result = consult(self.project, self.request)
        self.assertEqual(('rule', 'ready_to_resume', ['resume']),
                         (result['source'], result['reason_code'], result['next_actions']))
        self.assertEqual(['investigate_error'], consult(
            self.project, {**self.request, 'facts': {}})['next_actions'])
        self.assertEqual(['status'], consult(
            self.project, {**self.request, 'status': 'completed-local',
                           'facts': {}})['next_actions'])
        self.rules['rules'][0]['next_actions'] = ['status']
        self.policy.write_text(json.dumps(self.rules))
        self.assertEqual(['status'], consult(self.project, self.request)['next_actions'])

    def test_declared_actions_remain_scoped_by_project_policy(self):
        request = {**self.request, 'facts': {}, 'declared_next_actions': ['plan_info']}
        self.assertEqual('declared', consult(self.project, request)['source'])
        self.assertEqual(['plan_info'], consult(self.project, request)['next_actions'])
        with self.assertRaisesRegex(ConversationError, 'rejected catalog-declared action'):
            consult(self.project, {**request, 'declared_next_actions': ['sync_base']})
        self.assertEqual(['resume'], consult(
            self.project, {**request, 'facts': {'recovery_phase': 'committed'}})['next_actions'])

    def test_missing_mapping_is_compatible_but_invalid_mapping_is_rejected(self):
        self.mapping.write_text('schema_version: 1\nhandoffs: {}\n')
        self.assertIsNone(load_policy(self.project))
        self.assertIsNone(consult(self.project, self.request))
        self.mapping.write_text('schema_version: 1\nhandoffs:\n'
                                '  next_step_oracle: {kind: json-policy, path: ../steps.json, protocol: 1}\n')
        with self.assertRaisesRegex(ConversationError, 'invalid project conversation routing at /handoffs/next_step_oracle/path'):
            load_policy(self.project)
        self.mapping.write_text('schema_version: 1\nhandoffs:\n'
                                '  next_step_oracle: {kind: json-policy, path: skills/config/steps.json, protocol: 1}\n')
        self.policy.write_text('{"schema_version":1,"allowed_declared_actions":[],"rules":[]}')
        with self.assertRaisesRegex(ConversationError, 'invalid next-step oracle policy'):
            load_policy(self.project)

    def test_transition_grant_and_ai_proposal_bind_to_snapshot_candidates(self):
        snapshot = {'snapshot_id': 'verified', 'report': {'status': 'ready'},
                    'evidence': [{'id': 'evidence-1'}]}
        route = {'schema_version': 1, 'snapshot_id': 'verified', 'report_status': 'ready',
                 'mapping': 'unmapped', 'reason_code': 'unknown_status',
                 'candidates': ['project-recipe'], 'allowed_recipes': []}
        validate_transition(route, snapshot)
        proposal = {'schema_version': 1, 'snapshot_id': 'verified',
                    'recipe': 'project-recipe', 'reason_code': 'supported_by_evidence',
                    'evidence_ids': ['evidence-1'], 'reason': 'Evidence supports the candidate.'}
        validate_transition_proposal(proposal, route, snapshot)
        with self.assertRaisesRegex(ConversationError, 'not grounded'):
            validate_transition_proposal({**proposal, 'recipe': 'invented-recipe'}, route, snapshot)
        with self.assertRaisesRegex(ConversationError, 'not grounded'):
            validate_transition_proposal({**proposal, 'evidence_ids': ['unknown']}, route, snapshot)
        with self.assertRaisesRegex(ConversationError, 'does not match'):
            validate_transition({**route, 'report_status': 'blocked'}, snapshot)

    def test_input_contract_rejects_untyped_facts(self):
        with self.assertRaisesRegex(ConversationError, 'invalid next-step oracle input'):
            consult(self.project, {**self.request, 'facts': {'phase': ['untrusted']}})
