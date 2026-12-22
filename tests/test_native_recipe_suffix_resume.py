"""Native clients answer the original base gate before resuming the same recipe."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ai_evo_skills.catalog_confirmation import answered, request
from ai_evo_skills.human_confirmation_mcp import HumanInputServer


class Client:
    def __init__(self):
        self.messages = []
        self.replies = []

    def write(self, text):
        value = json.loads(text)
        self.messages.append(value)
        if value.get('method') == 'elicitation/create':
            self.replies.append({'jsonrpc': '2.0', 'id': value['id'],
                                 'result': {'action': 'accept', 'content': {'choice': 'yes'}}})
        return len(text)

    def flush(self):
        pass

    def readline(self, limit=-1):
        return json.dumps(self.replies.pop(0)) + '\n' if self.replies else ''


class NativeRecipeSuffixResumeTest(unittest.TestCase):
    def test_codex_and_claude_use_native_question_and_original_journal(self):
        with tempfile.TemporaryDirectory() as temporary:
            for adapter in ('codex', 'claude'):
                with self.subTest(adapter=adapter):
                    workspace = Path(temporary) / adapter
                    (workspace / '.ai-evo').mkdir(parents=True)
                    config = workspace / '.ai-evo-prj/skills/config/conversation-routing.yaml'
                    config.parent.mkdir(parents=True)
                    config.write_text('schema_version: 1\nhandoffs:\n  issue_refinement: {kind: recipe, name: demo-recipe-refine}\n')
                    source = workspace / '.ai-evo-work/issue-42/native-refinement' / adapter
                    source.mkdir(parents=True)
                    (source / 'results.json').write_text(json.dumps({'results': [
                        {'step': 'record_base', 'status': 'failed', 'exit_code': 3}]}))
                    paused = source / 'step-001'; paused.mkdir()
                    semantic = {'command': 'demo-cmd-base', 'issue': 42, 'question': 'Use this base?',
                        'options': [{'id': 'yes', 'label': 'Use base', 'description': 'Record exact OID'},
                                    {'id': 'no', 'label': 'Wait', 'description': 'Do not record'}],
                        'snapshot': {'oid': 'a' * 40}}
                    # The command executor may be Claude while Codex coordinates
                    # the recipe; the unpresented question follows the latter.
                    with patch.dict(os.environ, {'AI_EVO_HUMAN_ADAPTER': 'claude'}):
                        receipt = request(workspace, semantic)
                    (paused / 'pause.json').write_text(json.dumps({'status': 'input-required',
                        'human_request': {'kind': 'catalog-choice', 'id': receipt['id'],
                            'request_sha256': receipt['request_sha256']}}))
                    client = Client()
                    server = HumanInputServer(workspace, adapter, client, client)
                    server.handle({'id': 1, 'method': 'initialize', 'params': {
                        'capabilities': {'elicitation': {'form': {}}}}})
                    with (patch('ai_evo_skills.native_refinement_answer._developer', return_value='developer-42'),
                          patch('ai_evo_skills.recipe_suffix_resume.load',
                                return_value=({}, [], 'issue-42/attempt-01/01-refine-attempt-01')),
                          patch.object(server, 'ask_catalog', return_value=None)):
                        server.handle({'id': 10, 'method': 'tools/call', 'params': {
                            'name': 'resume_recipe_suffix',
                            'arguments': {'issue': 42, 'artifacts_dir': str(source)}}})
                    self.assertEqual('declined', client.messages[-1]['result']['structuredContent']['status'])
                    with (patch('ai_evo_skills.recipe_suffix_resume.load',
                                return_value=({}, [], 'issue-42/attempt-01/01-refine-attempt-01')),
                          patch('ai_evo_skills.native_refinement_answer._developer', return_value='developer-42') as developer,
                          patch('ai_evo_skills.conversation_skill_runner.execute_resolved_recipe',
                                return_value='{"status":"ready"}') as resume):
                        server.handle({'id': 2, 'method': 'tools/call', 'params': {
                            'name': 'resume_recipe_suffix',
                            'arguments': {'issue': 42, 'artifacts_dir': str(source)}}})
                    value = client.messages[-1]['result']['structuredContent']
                    self.assertEqual('complete', value['status'], value)
                    developer.assert_called_once_with(workspace, 42)
                    self.assertEqual(1, resume.call_count)
                    self.assertEqual({'artifacts': str(source), 'issue': 42},
                                     resume.call_args.kwargs['resume_source'])
                    self.assertIsNotNone(answered(workspace, 42, receipt['id'], adapter=adapter,
                                                 session=server.session, actor=server.actor))
                    self.assertTrue(any(message.get('method') == 'elicitation/create'
                                        for message in client.messages))
                    # Once the original request expires or is consumed, the
                    # wrapper retries only the final command. Its normal gate
                    # must issue a new question if consent is still needed.
                    with (patch('ai_evo_skills.native_refinement_answer._developer', return_value='developer-42'),
                          patch('ai_evo_skills.recipe_suffix_resume.load',
                                return_value=({}, [], 'issue-42/attempt-01/01-refine-attempt-01')),
                          patch('ai_evo_skills.catalog_confirmation.pending', return_value=None),
                          patch('ai_evo_skills.conversation_skill_runner.execute_resolved_recipe',
                                return_value='{"status":"paused"}') as retry):
                        server.handle({'id': 3, 'method': 'tools/call', 'params': {
                            'name': 'resume_recipe_suffix',
                            'arguments': {'issue': 42, 'artifacts_dir': str(source)}}})
                    self.assertEqual('paused', client.messages[-1]['result']['structuredContent']['status'])
                    self.assertEqual(1, retry.call_count)
                    with (patch('ai_evo_skills.native_refinement_answer._developer', return_value='developer-42'),
                          patch('ai_evo_skills.recipe_suffix_resume.load',
                                return_value=({}, [], 'issue-42/attempt-01/01-refine-attempt-01')),
                          patch('ai_evo_skills.catalog_confirmation.pending', return_value=None),
                          patch('ai_evo_skills.catalog_confirmation.recorded', return_value={
                              'status': 'answered', 'request_sha256': receipt['request_sha256'],
                              'delivery_adapter': 'cli'}),
                          patch('ai_evo_skills.conversation_skill_runner.execute_resolved_recipe') as forbidden):
                        server.handle({'id': 4, 'method': 'tools/call', 'params': {
                            'name': 'resume_recipe_suffix',
                            'arguments': {'issue': 42, 'artifacts_dir': str(source)}}})
                    self.assertIn('another delivery adapter', str(client.messages[-1]))
                    forbidden.assert_not_called()
