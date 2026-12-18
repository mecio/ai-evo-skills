import copy
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from argparse import Namespace
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import test_cli as fixtures
from ai_evo_skills.activity import (
    ActivityConflict,
    append,
    coordinates_from_plan,
    decode_context,
    make_context,
    note_event_id,
    observe_transition,
)
from ai_evo_skills.cli import cmd_activity_note, cmd_recipe_advance
from ai_evo_skills.discord_publisher import DiscordPublisher
from ai_evo_skills.execution import validate_plan
from ai_evo_skills.recipe_runtime import advance_recipe
from ai_evo_skills.recipe_progress import read_recipe_progress, save_recipe_progress
from test_discord_publisher import FakeDiscord


class ActivityTest(unittest.TestCase):
    repository = fixtures.CliIntegrationTest.repository
    initialize = fixtures.CliIntegrationTest.initialize
    add_command = fixtures.CliIntegrationTest.add_command
    run_cli = fixtures.CliIntegrationTest.run_cli

    def test_note_ids_are_scoped_to_session(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / '.ai-evo').mkdir()
            (root / '.ai-evo-work').mkdir()
            first = append(root, 42, 'issue-42/attempt-01/a', 'acme-recipe-02-analyze', '',
                           'First activity', 'progress', 'note-1')
            second = append(root, 42, 'issue-42/attempt-01/b', 'acme-recipe-02-analyze', '',
                            'Second activity', 'progress', 'note-1')
            self.assertEqual(1, first['sequence'])
            self.assertEqual(2, second['sequence'])

    def test_activity_does_not_recreate_legacy_or_categorized_archived_issue(self):
        for archived in ('archive/issue-42', 'archive/release/18.19.0/issue-42'):
            with self.subTest(archived=archived), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                (root / '.ai-evo').mkdir()
                work = root / '.ai-evo-work'
                (work / archived).mkdir(parents=True)

                with self.assertRaisesRegex(ValueError, 'worklog is archived'):
                    append(root, 42, 'issue-42/attempt-01/a', 'acme-recipe-02-analyze', '',
                           'Must not be recorded', 'progress', 'note-1')

                self.assertFalse((work / 'issue-42').exists())

    def test_reused_event_id_with_changed_payload_is_a_conflict(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / '.ai-evo').mkdir()
            (root / '.ai-evo-work').mkdir()
            arguments = (root, 42, 'issue-42/attempt-01/a', 'acme-recipe-02-analyze',
                         'acme-cmd-analyze', 'First activity', 'progress', 'note-1')
            original = append(*arguments)
            self.assertEqual(original, append(*arguments))
            events_path = root / '.ai-evo-work/issue-42/activity/events.jsonl'
            before = events_path.read_bytes()
            with self.assertRaisesRegex(ActivityConflict, 'event conflict'):
                append(*arguments[:-3], 'Contenuto cambiato', 'progress', 'note-1')
            self.assertEqual(before, events_path.read_bytes())
            self.assertEqual(original, json.loads((events_path.parent / 'current.json').read_text()))

    def test_context_token_and_logical_note_identity_are_stable_and_distinct(self):
        session = 'issue-42/attempt-01/04-implement'
        first = make_context(42, session, 'acme-recipe-04-implement',
                             'items.0.apply', 'acme-cmd-apply')
        resumed = make_context(42, session, 'acme-recipe-04-implement',
                               'items.0.apply', 'acme-cmd-apply')
        next_iteration = make_context(42, session, 'acme-recipe-04-implement',
                                      'items.1.apply', 'acme-cmd-apply')
        self.assertEqual(first, resumed)
        self.assertEqual(first, decode_context(first['note_context']))
        self.assertEqual(note_event_id(first, 'controller-scan'),
                         note_event_id(resumed, 'controller-scan'))
        self.assertNotEqual(note_event_id(first, 'controller-scan'),
                            note_event_id(first, 'model-scan'))
        self.assertNotEqual(note_event_id(first, 'controller-scan'),
                            note_event_id(next_iteration, 'controller-scan'))
        next_attempt = make_context(42, 'issue-42/attempt-02/04-implement',
                                    'acme-recipe-04-implement', 'items.0.apply', 'acme-cmd-apply')
        self.assertNotEqual(note_event_id(first, 'controller-scan'),
                            note_event_id(next_attempt, 'controller-scan'))

    def test_iterated_step_completion_keeps_command(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / '.ai-evo').mkdir()
            (root / '.ai-evo-work').mkdir()
            recipe = 'acme-recipe-04-implement-github-issue'
            command = 'acme-cmd-implement-work'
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
                [sys.executable, '-m', 'ai_evo_skills.cli', 'work', 'activity', 'note',
                 '--issue', '42', '--session', 'issue-42/attempt-01/02-analyze',
                 '--recipe', 'acme-recipe-02-analyze-github-issue-code',
                 '--command', 'acme-cmd-analyze-github-issue-code',
                 '--event-id', 'note-1', '--status', 'completed',
                 '--message', 'Pull request #123 pubblicata',
                 '--pull-request-url', 'https://github.com/acme/widget/pull/123'],
                cwd=root, env={**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1] / 'tooling/src')},
                capture_output=True, text=True,
            )
            self.assertEqual(0, result.returncode, result.stderr)
            event = json.loads(result.stdout)
            self.assertEqual('completed', event['status'])
            self.assertEqual('Pull request #123 pubblicata', event['activity'])
            self.assertEqual('https://github.com/acme/widget/pull/123', event['pull_request_url'])
            self.assertTrue((root / '.ai-evo-work/issue-42/activity/current.json').is_file())

    def test_pull_request_url_is_canonical_and_part_of_note_identity(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / '.ai-evo').mkdir()
            (root / '.ai-evo-work').mkdir()
            arguments = (root, 42, 'issue-42/attempt-01/08-submit', 'acme-recipe-08-submit',
                         'acme-cmd-submit', 'Pull request #123 pubblicata', 'completed', 'pr-123')
            url = 'https://github.com/acme/widget/pull/123'
            event = append(*arguments, pull_request_url=url)
            self.assertEqual(url, event['pull_request_url'])
            self.assertEqual(event, append(*arguments, pull_request_url=url))
            with self.assertRaisesRegex(ActivityConflict, 'event conflict'):
                append(*arguments, pull_request_url='https://github.com/acme/widget/pull/124')
            with self.assertRaisesRegex(ValueError, 'invalid GitHub pull request URL'):
                append(*arguments[:-1], 'pr-invalid', pull_request_url='https://example.com/pull/123')

    def test_context_note_is_best_effort_and_reports_conflicts(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / '.ai-evo').mkdir()
            (root / '.ai-evo-work').mkdir()
            context = make_context(
                42, 'issue-42/attempt-01/02-analyze', 'acme-recipe-02-analyze',
                'analyze', 'acme-cmd-analyze',
            )
            command = [
                sys.executable, '-m', 'ai_evo_skills.cli', 'work', 'activity', 'note',
                '--context', context['note_context'], '--note-id', 'controller-scan',
                '--message', 'Verifica controller',
            ]
            environment = {**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[1] / 'tooling/src')}
            first = subprocess.run(command, cwd=root, env=environment, capture_output=True, text=True)
            self.assertEqual(0, first.returncode, first.stderr)
            self.assertTrue(json.loads(first.stdout)['recorded'])
            second = subprocess.run(
                [*command[:-1], 'Messaggio incompatibile'], cwd=root, env=environment,
                capture_output=True, text=True,
            )
            self.assertEqual(0, second.returncode, second.stderr)
            result = json.loads(second.stdout)
            self.assertFalse(result['recorded'])
            self.assertTrue(result['conflict'])
            self.assertIn('activity note failed', second.stderr)
            events = (root / '.ai-evo-work/issue-42/activity/events.jsonl').read_text().splitlines()
            self.assertEqual(1, len(events))

    def test_context_note_write_error_is_visible_but_nonblocking(self):
        context = make_context(
            42, 'issue-42/attempt-01/02-analyze', 'acme-recipe-02-analyze',
            'analyze', 'acme-cmd-analyze',
        )
        args = Namespace(
            context=context['note_context'], note_id='controller-scan', event_id=None,
            issue=None, session=None, recipe=None, command=None,
            status='progress', message='Verifica controller',
        )
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch('ai_evo_skills.cli.append_activity', side_effect=OSError('disk full')), \
                redirect_stdout(stdout), redirect_stderr(stderr):
            cmd_activity_note(args)
        self.assertFalse(json.loads(stdout.getvalue())['recorded'])
        self.assertIn('disk full', stderr.getvalue())

    def test_coordinates_use_nested_issue_and_session(self):
        plan = {'execution': {'steps': [{'id': 'record', 'with': {
            'session_name': 'issue-10/attempt-01/subissues/issue-42/04-implement-attempt-01',
        }}]}}
        self.assertEqual((42, 'issue-10/attempt-01/subissues/issue-42/04-implement-attempt-01'),
                         coordinates_from_plan(plan))

    def test_conflicting_plan_coordinates_are_rejected(self):
        plan = {'execution': {'steps': [
            {'id': 'one', 'with': {'session_name': 'issue-41/attempt-01/a'}},
            {'id': 'two', 'with': {'worklog_session_name': 'issue-42/attempt-01/b'}},
        ]}}
        with self.assertRaisesRegex(ValueError, 'conflicting activity coordinates'):
            coordinates_from_plan(plan)

    def test_ready_context_has_current_delegated_parity_and_no_guessing(self):
        temporary, root = self.repository()
        with temporary:
            self.initialize(root, 'codex')
            self.add_command(root)
            result = self.run_cli(root, 'runtime', 'command', 'plan', 'abc-inspect', '--adapter', 'codex')
            self.assertEqual(0, result.returncode, result.stderr)
            base = json.loads(result.stdout)
            base.pop('version')
            base.pop('command')
            base.update({'id': 'inspect', 'uses': 'abc-inspect'})
            base['handoff']['planning']['recipe'] = 'resolved'

            def plan(step):
                return {
                    'version': '1.0', 'recipe': 'abc-recipe-flow',
                    'profile': step['application']['profile'],
                    'execution': {'mode': 'sequential', 'failure': 'fail-fast', 'steps': [step]},
                    'result': {'type': 'ai-evo-step-output', 'step': 'inspect'},
                }

            session = 'issue-42/attempt-01/inspect'
            current_step = copy.deepcopy(base)
            current_step['with'] = {'session_name': session}
            current = advance_recipe({'plan': plan(current_step), 'results': []})
            delegated_step = copy.deepcopy(current_step)
            delegated_step['application']['mode'] = 'delegated'
            delegated = advance_recipe({'plan': plan(delegated_step), 'results': []})
            self.assertEqual(current['step']['activity'], delegated['step']['activity'])
            self.assertEqual({
                'issue': 42, 'session': session, 'recipe': 'abc-recipe-flow',
                'step': 'inspect', 'command': 'abc-inspect',
            }, {key: current['step']['activity'][key]
                for key in ('issue', 'session', 'recipe', 'step', 'command')})
            validate_plan(delegated['step'])
            note = self.run_cli(
                root, 'work', 'activity', 'note',
                '--context', current['step']['activity']['note_context'],
                '--note-id', 'inspection-progress', '--message', 'Inspecting the target',
            )
            self.assertEqual(0, note.returncode, note.stderr)
            self.assertTrue(json.loads(note.stdout)['recorded'], note.stderr + note.stdout)
            self.assertTrue((root / '.ai-evo-work/issue-42/activity/events.jsonl').is_file())

            without_coordinates = copy.deepcopy(base)
            without_coordinates['with'] = {}
            no_activity = advance_recipe({'plan': plan(without_coordinates), 'results': []})
            self.assertNotIn('activity', no_activity['step'])
            explicit = advance_recipe(
                {'plan': plan(without_coordinates), 'results': []},
                activity_coordinates=(42, session),
            )
            self.assertEqual(session, explicit['step']['activity']['session'])

    def test_direct_command_uses_only_explicit_activity_coordinates(self):
        temporary, root = self.repository()
        with temporary:
            self.initialize(root, 'codex')
            self.add_command(root)
            plain = self.run_cli(root, 'runtime', 'command', 'plan', 'abc-inspect', '--adapter', 'codex')
            self.assertNotIn('activity', json.loads(plain.stdout))
            planned = self.run_cli(
                root, 'runtime', 'command', 'plan', 'abc-inspect', '--adapter', 'codex',
                '--activity-issue', '42', '--activity-session', 'issue-42/attempt-01/direct',
            )
            self.assertEqual(0, planned.returncode, planned.stderr)
            activity = json.loads(planned.stdout)['activity']
            self.assertIsNone(activity['recipe'])
            self.assertIsNone(activity['step'])

    def test_direct_command_note_reaches_discord_publisher_offline(self):
        temporary, root = self.repository()
        with temporary:
            self.initialize(root, 'codex')
            self.add_command(root)
            work = root / '.ai-evo-work'
            planned = self.run_cli(
                root, 'runtime', 'command', 'plan', 'abc-inspect', '--adapter', 'codex',
                '--activity-issue', '42', '--activity-session', 'issue-42/attempt-01/direct',
            )
            self.assertEqual(0, planned.returncode, planned.stderr)
            context = json.loads(planned.stdout)['activity']
            note = self.run_cli(
                root, 'work', 'activity', 'note', '--context', context['note_context'],
                '--note-id', 'inspection', '--message', 'Checking the target',
            )
            self.assertEqual(0, note.returncode, note.stderr)
            self.assertTrue(json.loads(note.stdout)['recorded'], note.stdout)
            event = json.loads((work / 'issue-42/activity/events.jsonl').read_text().splitlines()[0])
            self.assertEqual('', event['recipe'])
            config = work / 'discord/config.json'
            config.parent.mkdir()
            config.write_text(json.dumps({
                'schema_version': 1, 'enabled': True, 'channel_id': '200000000000000000',
            }))
            fake = FakeDiscord()
            report = DiscordPublisher(work, fake, title_resolver=lambda issue: "Inspect the target").process_once()
            self.assertEqual((1, []), (report['sent'], report['errors']))
            message = next(iter(fake.messages.values()))[0]['content']
            self.assertIn('Command: `abc-inspect`', message)
            self.assertNotIn('Recipe:', message)

    def test_automatic_logger_error_does_not_change_recipe_transition(self):
        request = {'plan': {'recipe': 'abc-recipe-flow'}, 'results': []}
        transition = {'type': 'ai-evo-recipe-transition', 'version': '1.0',
                      'status': 'ready', 'step': {'id': 'inspect'}}
        args = Namespace(activity_issue=42, activity_session='issue-42/attempt-01/inspect')
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch('ai_evo_skills.cli.advance_recipe', return_value=transition), \
                patch('ai_evo_skills.cli.observe_transition', side_effect=OSError('disk full')), \
                patch('ai_evo_skills.recipe_progress.save_recipe_progress') as save_progress, \
                patch('sys.stdin', io.StringIO(json.dumps(request))), \
                redirect_stdout(stdout), redirect_stderr(stderr):
            cmd_recipe_advance(args)
        self.assertEqual(transition, json.loads(stdout.getvalue()))
        self.assertIn('activity logging failed: disk full', stderr.getvalue())
        save_progress.assert_called_once()

    def test_typed_input_required_is_waiting_not_completed(self):
        from ai_evo_skills.conversation_activity_status import unfinished_activity
        from ai_evo_skills.discord_publisher import format_event

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / '.ai-evo').mkdir()
            (root / '.ai-evo-work').mkdir()
            session = 'issue-42/attempt-01/04-recover'
            recipe = 'acme-recipe-04-recover'
            step = {'id': 'recover', 'uses': 'acme-cmd-recover'}
            plan = {'recipe': recipe, 'execution': {'steps': [step]}}
            observe_transition(root, 42, session, {'plan': plan, 'results': []},
                               {'status': 'ready', 'step': step})
            outcome = json.dumps({'schema_version': 1, 'status': 'input-required',
                                  'reason': 'A validated input is missing.'})
            request = {'plan': plan, 'results': [{'step': 'recover', 'status': 'succeeded',
                                                 'output': outcome}]}
            observe_transition(root, 42, session, request,
                               {'status': 'complete', 'output': outcome})
            events = [json.loads(line) for line in
                      (root / '.ai-evo-work/issue-42/activity/events.jsonl').read_text().splitlines()]
            self.assertEqual(['started', 'started', 'completed', 'waiting'],
                             [event['status'] for event in events])
            self.assertEqual(f'{session}:step:recover:completed', events[-2]['event_id'])
            self.assertEqual(f'{session}:recipe:waiting', events[-1]['event_id'])
            self.assertEqual('input-required', events[-1]['outcome_status'])
            self.assertIn('🟪', format_event(events[-1], 'marker'))
            self.assertIn('Outcome: `input-required`', format_event(events[-1], 'marker'))
            self.assertFalse(unfinished_activity(root / '.ai-evo-work', 42))

    def test_typed_blocked_and_incomplete_activity_states(self):
        for outcome_status, activity_status in [('blocked', 'failed'),
                                                ('incomplete', 'waiting')]:
            with self.subTest(outcome_status=outcome_status), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                (root / '.ai-evo').mkdir()
                (root / '.ai-evo-work').mkdir()
                session = 'issue-42/attempt-01/04-recover'
                recipe = 'acme-recipe-04-recover'
                step = {'id': 'recover', 'uses': 'acme-cmd-recover'}
                outcome = json.dumps({'schema_version': 1, 'status': outcome_status,
                                      'reason': 'Verified outcome.'})
                request = {'plan': {'recipe': recipe, 'execution': {'steps': [step]}},
                           'results': [{'step': 'recover', 'status': 'succeeded',
                                        'output': outcome}]}
                observe_transition(root, 42, session, request,
                                   {'status': 'complete', 'output': outcome})
                events = [json.loads(line) for line in
                          (root / '.ai-evo-work/issue-42/activity/events.jsonl').read_text().splitlines()]
                self.assertEqual(['completed', activity_status],
                                 [event['status'] for event in events])
                self.assertEqual(outcome_status, events[-1]['outcome_status'])

    def test_recipe_command_progress_and_retry(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / '.ai-evo').mkdir()
            shared = root / 'shared-worklog'
            shared.mkdir()
            (root / '.ai-evo-work').symlink_to(shared, target_is_directory=True)
            session = 'issue-42/attempt-01/02-analyze-attempt-01'
            recipe = 'acme-recipe-02-analyze-github-issue-code'
            command = 'acme-cmd-analyze-github-issue-code'
            step = {'id': 'analyze', 'uses': command}
            request = {'plan': {'recipe': recipe, 'execution': {'steps': [step]}}, 'results': []}
            transition = {'status': 'ready', 'step': step}
            observe_transition(root, 42, session, request, transition)
            save_recipe_progress(root, 42, session, request, transition)
            observe_transition(root, 42, session, request, transition)
            append(root, 42, session, recipe, command, 'Verifica controller', 'progress', 'note-1')
            request['results'] = [{'step': 'analyze', 'status': 'succeeded', 'output': 'ok'}]
            observe_transition(root, 42, session, request, {'status': 'complete', 'output': 'ok'})
            save_recipe_progress(root, 42, session, request, {'status': 'complete', 'output': 'ok'})
            receipt = read_recipe_progress(shared / 'issue-42', session)
            self.assertEqual((1, 1, 'complete'),
                             (receipt['completed_weight'], receipt['total_weight'], receipt['status']))
            save_recipe_progress(root, 42, session, {'plan': request['plan'], 'results': []}, transition)
            self.assertEqual('complete', read_recipe_progress(shared / 'issue-42', session)['status'])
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
