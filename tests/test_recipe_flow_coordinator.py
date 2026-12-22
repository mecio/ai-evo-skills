"""Project-declared macro areas use the ordinary recipe runtime and journal."""
import copy
import unittest

from ai_evo_skills.execution import ExecutionError
from ai_evo_skills.recipe_runtime import RecipeCoordinator, advance_recipe
import test_step_executors as fixtures


class RecipeFlowCoordinatorTest(unittest.TestCase):
    repository = fixtures.StepExecutorTest.repository
    initialize = fixtures.StepExecutorTest.initialize
    run_cli = fixtures.StepExecutorTest.run_cli
    project = fixtures.StepExecutorTest.project
    recipe = fixtures.StepExecutorTest.recipe
    plan = fixtures.StepExecutorTest.plan

    def test_planner_carries_flow_and_runtime_checks_each_boundary(self):
        with self.project() as (root, _):
            flow = {'areas': {'entry': ['first'], 'analysis': ['second'], 'closure': ['last']},
                    'transitions': [{'from': 'entry', 'to': 'analysis'},
                                    {'from': 'analysis', 'to': 'closure'}]}
            self.recipe(root, 'abc-recipe-flow', [
                {'id': 'first', 'uses': 'abc-inspect'},
                {'id': 'second', 'uses': 'abc-inspect'},
                {'id': 'last', 'uses': 'abc-inspect'},
            ], flow=flow)
            for adapter in ('codex', 'claude'):
                plan = self.plan(root, adapter)
                self.assertEqual(flow, plan['flow'])
                results = []
                for sid in ('first', 'second', 'last'):
                    self.assertEqual(sid, advance_recipe({'plan': plan, 'results': results})['step']['id'])
                    results.append({'step': sid, 'status': 'succeeded', 'output': sid})
                self.assertEqual('last', advance_recipe({'plan': plan, 'results': results})['output'])

            blocked = copy.deepcopy(plan)
            blocked['flow']['transitions'] = [{'from': 'analysis', 'to': 'closure'}]
            with self.assertRaisesRegex(ExecutionError, 'entry -> analysis'):
                advance_recipe({'plan': blocked, 'results': [
                    {'step': 'first', 'status': 'succeeded', 'output': 'first'}]})

            skipped = copy.deepcopy(plan)
            skipped['flow']['transitions'] = [{'from': 'entry', 'to': 'closure'}]
            skipped['execution']['conditions'] = 'exact-equals-v1'
            skipped['execution']['steps'][1]['when'] = {
                'all': [{'value': 'no', 'equals': 'yes'}]}
            first = [{'step': 'first', 'status': 'succeeded', 'output': 'first'}]
            skip = advance_recipe({'plan': skipped, 'results': first})
            self.assertEqual('skipped', skip['status'])
            self.assertEqual('last', advance_recipe({
                'plan': skipped, 'results': first + [skip['result']]})['step']['id'])

    def test_invalid_area_mapping_is_rejected_before_execution(self):
        with self.project() as (root, _):
            steps = [{'id': 'first', 'uses': 'abc-inspect'},
                     {'id': 'last', 'uses': 'abc-inspect'}]
            for areas in ({'entry': ['first']},
                          {'entry': ['first', 'last'], 'closure': ['last']}):
                self.recipe(root, 'abc-recipe-flow', steps, flow={
                    'areas': areas, 'transitions': [{'from': 'entry', 'to': 'closure'}]})
                result = self.run_cli(root, 'runtime', 'recipe', 'plan',
                                      'abc-recipe-flow', '--adapter', 'codex')
                self.assertNotEqual(0, result.returncode)
                self.assertIn('flow', result.stderr)

    def test_legacy_recipe_uses_the_same_runtime_without_flow(self):
        with self.project() as (root, _):
            self.recipe(root, 'abc-recipe-flow', [{'id': 'first', 'uses': 'abc-inspect'}])
            plan = self.plan(root)
            self.assertNotIn('flow', plan)
            self.assertEqual({}, RecipeCoordinator(plan).areas)
            self.assertEqual('ready', advance_recipe({'plan': plan, 'results': []})['status'])


if __name__ == '__main__':
    unittest.main()
