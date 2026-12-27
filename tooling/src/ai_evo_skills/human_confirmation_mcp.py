"""Small stdio MCP server: human approval is an elicitation response, never a tool argument."""
import argparse
import getpass
import json
import os
from pathlib import Path
import sys
import subprocess
import uuid
from .conversation_models import ConversationError
from .human_confirmation import prepare_wip, question_text, resolve_wip

PROTOCOLS = ('2025-06-18', '2025-11-25')
TOOL = 'confirm_wip_adoption'
COMMAND_TOOL = 'execute_catalog_command'
EFFECT_TOOL = 'confirm_remote_effect'
RESOLUTION_TOOL = 'resolve_investigated_error'
REFINEMENT_TOOL = 'answer_refinement_question'
RECIPE_SUFFIX_TOOL = 'resume_recipe_suffix'
RECIPE_CLOSURE_TOOL = 'resume_recipe_closure'
RECIPE_QUESTION_TOOL = 'answer_recipe_question'


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result: raise ValueError('duplicate JSON field')
        result[key] = value
    return result


class HumanInputServer:
    def __init__(self, workspace, adapter, reader, writer):
        if adapter not in {'codex', 'claude'}: raise ValueError('unknown native adapter')
        self.workspace = Path(workspace).resolve()
        self.adapter, self.reader, self.writer = adapter, reader, writer
        self.actor = f'local:{os.getuid()}:{getpass.getuser()}'
        self.session = uuid.uuid4().hex
        self.initialized = False
        self.form_supported = False
        self.completed = {}

    def send(self, value):
        self.writer.write(json.dumps({'jsonrpc': '2.0', **value}, ensure_ascii=False) + '\n')
        self.writer.flush()

    def read(self):
        line = self.reader.readline(1024 * 1024 + 1)
        if not line: return None
        if len(line) > 1024 * 1024: raise ValueError('MCP message too large')
        value = json.loads(line, object_pairs_hook=unique)
        if not isinstance(value, dict) or value.get('jsonrpc') != '2.0': raise ValueError('invalid JSON-RPC message')
        return value

    def error(self, identity, code, message):
        self.send({'id': identity, 'error': {'code': code, 'message': message}})

    def result(self, identity, value, error=False, presentation=None):
        result = {'content': [{'type': 'text', 'text': presentation if presentation is not None else json.dumps(value, ensure_ascii=False)}],
                  'isError': error, 'structuredContent': value}
        self.send({'id': identity, 'result': result})
        return result

    def ask(self, call_id, request, *, message=None, title=None, choices=None):
        identity = 'human-' + request['id']
        field = ('choice' if choices else 'confirm')
        field_schema = ({'type': 'string', 'enum': choices, 'default': choices[1], 'title': title}
                        if choices else {'type': 'boolean', 'title': title or 'Adopt this exact WIP?', 'default': False})
        self.send({'id': identity, 'method': 'elicitation/create', 'params': {
            'mode': 'form', 'message': message if message is not None else question_text(request),
            'requestedSchema': {'type': 'object', 'properties': {field: field_schema},
                'required': [field]}}})
        while True:
            message = self.read()
            if message is None: return False
            if message.get('method') == 'notifications/cancelled' and message.get('params', {}).get('requestId') == call_id:
                return False
            if message.get('method') == 'ping':
                self.send({'id': message.get('id'), 'result': {}}); continue
            if message.get('id') == identity and 'method' not in message:
                value = message.get('result', {})
                return (isinstance(value, dict) and value.get('action') == 'accept'
                        and isinstance(value.get('content'), dict)
                        and (value['content'] == {'choice': choices[0]} if choices else
                             value['content'] == {'confirm': True} and type(value['content']['confirm']) is bool))
            if 'method' in message and 'id' in message:
                self.error(message['id'], -32000, 'A human question is pending in this adapter')
            # Unrelated/late response IDs cannot authorize the pending request.

    def ask_catalog(self, call_id, request):
        from .catalog_confirmation import text
        identity = 'human-' + request['id']
        self.send({'id': identity, 'method': 'elicitation/create', 'params': {
            'mode': 'form', 'message': text(request),
            'requestedSchema': {'type': 'object', 'properties': {
                'choice': {'type': 'string', 'enum': [o['id'] for o in request['semantic']['options']]}},
                'required': ['choice']}}})
        while True:
            message = self.read()
            if message is None: return None
            if message.get('method') == 'notifications/cancelled' and message.get('params', {}).get('requestId') == call_id: return None
            if message.get('method') == 'ping':
                self.send({'id': message.get('id'), 'result': {}}); continue
            if message.get('id') == identity and 'method' not in message:
                value = message.get('result', {})
                if (isinstance(value, dict) and value.get('action') == 'accept'
                        and isinstance(value.get('content'), dict) and set(value['content']) == {'choice'}
                        and value['content']['choice'] in [o['id'] for o in request['semantic']['options']]):
                    return value['content']['choice']
                return None
            if 'method' in message and 'id' in message:
                self.error(message['id'], -32000, 'A human question is pending in this adapter')

    def ask_text(self, call_id, question):
        identity = 'human-' + uuid.uuid4().hex
        self.send({'id': identity, 'method': 'elicitation/create', 'params': {
            'mode': 'form', 'message': question,
            'requestedSchema': {'type': 'object', 'properties': {
                'answer': {'type': 'string', 'minLength': 1, 'maxLength': 4000,
                           'title': 'Answer this exact refinement question'}},
                'required': ['answer']}}})
        while True:
            message = self.read()
            if message is None: return None
            if message.get('method') == 'notifications/cancelled' and message.get('params', {}).get('requestId') == call_id: return None
            if message.get('method') == 'ping':
                self.send({'id': message.get('id'), 'result': {}}); continue
            if message.get('id') == identity and 'method' not in message:
                value = message.get('result', {})
                content = value.get('content') if isinstance(value, dict) else None
                answer = content.get('answer') if isinstance(content, dict) and set(content) == {'answer'} else None
                return (answer if isinstance(answer, str) and 1 <= len(answer.strip()) <= 4000
                        and not any(ord(c) < 32 for c in answer) else None) if isinstance(value, dict) and value.get('action') == 'accept' else None
            if 'method' in message and 'id' in message:
                self.error(message['id'], -32000, 'A human question is pending in this adapter')

    def handle(self, message):
        method, identity = message.get('method'), message.get('id')
        params = message.get('params', {})
        if method == 'initialize':
            if self.initialized:
                self.error(identity, -32600, 'Already initialized'); return
            if not isinstance(params, dict): raise ValueError('invalid initialization')
            capabilities = params.get('capabilities', {})
            elicitation = capabilities.get('elicitation') if isinstance(capabilities, dict) else None
            self.form_supported = isinstance(elicitation, dict) and (not elicitation or isinstance(elicitation.get('form'), dict))
            version = params.get('protocolVersion')
            self.initialized = True
            self.send({'id': identity, 'result': {'protocolVersion': version if version in PROTOCOLS else PROTOCOLS[-1],
                'capabilities': {'tools': {}}, 'serverInfo': {'name': 'ai-evo-human-input', 'version': '1.0'}}})
        elif method in {'notifications/initialized', 'notifications/cancelled'}:
            return
        elif method == 'ping': self.send({'id': identity, 'result': {}})
        elif not self.initialized: self.error(identity, -32000, 'Initialize first')
        elif method == 'tools/list':
            from .native_remote_confirmation import OUTPUT_SCHEMA
            from .native_refinement_answer import OUTPUT_SCHEMA as REFINEMENT_OUTPUT_SCHEMA
            self.send({'id': identity, 'result': {'tools': [{
                'name': TOOL, 'description': 'Ask the human in this Codex/Claude interface to adopt verified preexisting WIP. Never supplies consent from model arguments. No automatic resume.',
                'inputSchema': {'type': 'object', 'additionalProperties': False, 'required': ['issue'],
                                'properties': {'issue': {'type': 'integer', 'minimum': 1}}},
                'annotations': {'readOnlyHint': False, 'destructiveHint': False, 'idempotentHint': True}}, {
                'name': COMMAND_TOOL, 'description': 'Core wrapper: execute a direct catalog command with validated inputs, present any structured human question in this active adapter, and return formatted validated output.',
                'inputSchema': {'type': 'object', 'additionalProperties': False, 'required': ['command', 'inputs'],
                    'properties': {'command': {'type': 'string'}, 'inputs': {'type': 'object', 'additionalProperties': {'type': 'string'}}}},
                'annotations': {'readOnlyHint': False, 'destructiveHint': True}}, {
                'name': EFFECT_TOOL,
                'outputSchema': OUTPUT_SCHEMA,
                'description': 'Present an existing pending remote-effect gate in this native adapter. Only the human client response authorizes it. Does not publish or resume a recipe; resume the suspended step through the ordinary runtime after approval.',
                'inputSchema': {'type': 'object', 'additionalProperties': False,
                    'required': ['issue', 'request_id'], 'properties': {
                        'issue': {'type': 'integer', 'minimum': 1},
                        'request_id': {'type': 'string', 'pattern': '^[0-9a-f]{24}$'}}},
                'annotations': {'readOnlyHint': False, 'destructiveHint': False}}, {
                'name': RESOLUTION_TOOL,
                'description': 'Present the exact verified correction for a stopped issue in this native adapter, then apply it only after the human accepts. Plan approval and workflow resume remain separate.',
                'inputSchema': {'type': 'object', 'additionalProperties': False, 'required': ['issue'],
                                'properties': {'issue': {'type': 'integer', 'minimum': 1}}},
                'annotations': {'readOnlyHint': False, 'destructiveHint': False}}, {
                'name': REFINEMENT_TOOL,
                'outputSchema': REFINEMENT_OUTPUT_SCHEMA,
                'description': 'Present the validated paused project refinement question in this native adapter. Return a scoped answer envelope for replanning the same recipe and attempt; never supplies the human answer as a tool argument.',
                'inputSchema': {'type':'object','additionalProperties':False,
                    'required':['issue','artifacts_dir'], 'properties': {
                        'issue':{'type':'integer','minimum':1},
                        'artifacts_dir':{'type':'string','minLength':1}}},
                'annotations': {'readOnlyHint': False, 'destructiveHint': False}}, {
                'name': RECIPE_SUFFIX_TOOL,
                'description': 'Resume the original mapped issue recipe from a validated paused final command. Reuses its plan, results, session and attempt; presents the existing catalog question here before retrying only that command.',
                'inputSchema': {'type': 'object', 'additionalProperties': False,
                    'required': ['issue', 'artifacts_dir'], 'properties': {
                        'issue': {'type': 'integer', 'minimum': 1},
                        'artifacts_dir': {'type': 'string', 'minLength': 1}}},
                'annotations': {'readOnlyHint': False, 'destructiveHint': False}}, {
                'name': RECIPE_CLOSURE_TOOL,
                'description': 'Resume a project-verified direct recipe closure from its original native journal. The project selects the recipe and verifies the unchanged prefix; the core executes only the permitted suffix in the same attempt.',
                'inputSchema': {'type': 'object', 'additionalProperties': False,
                    'required': ['issue', 'artifacts_dir'], 'properties': {
                        'issue': {'type': 'integer', 'minimum': 1},
                        'artifacts_dir': {'type': 'string', 'minLength': 1}}},
                'annotations': {'readOnlyHint': False, 'destructiveHint': False}}, {
                'name': RECIPE_QUESTION_TOOL,
                'description': 'Ask the human the single validated question from a paused mapped recipe in this native adapter. Return a receipt bound to its original plan, pause, session and attempt.',
                'inputSchema': {'type': 'object', 'additionalProperties': False,
                    'required': ['issue', 'artifacts_dir', 'route'], 'properties': {
                        'issue': {'type': 'integer', 'minimum': 1},
                        'artifacts_dir': {'type': 'string', 'minLength': 1},
                        'route': {'type': 'string', 'pattern': '^[a-z][a-z0-9_]{0,63}$'}}},
                'annotations': {'readOnlyHint': False, 'destructiveHint': False}}]}})
        elif method == 'tools/call':
            if not isinstance(identity, (str, int)) or isinstance(identity, bool): raise ValueError('invalid request ID')
            if identity in self.completed:
                previous, result = self.completed[identity]
                if previous != params: self.error(identity, -32600, 'Request ID reused with different arguments')
                else: self.send({'id': identity, 'result': result})
                return
            if not isinstance(params, dict) or params.get('name') not in {TOOL, COMMAND_TOOL, EFFECT_TOOL, RESOLUTION_TOOL, REFINEMENT_TOOL, RECIPE_SUFFIX_TOOL, RECIPE_CLOSURE_TOOL, RECIPE_QUESTION_TOOL}: raise ValueError('unknown core wrapper tool')
            args = params.get('arguments')
            if params['name'] in {TOOL, RESOLUTION_TOOL}:
                if not isinstance(args, dict) or set(args) != {'issue'} or type(args['issue']) is not int or args['issue'] < 1:
                    raise ValueError('tool accepts only a positive issue; consent and actor are not model inputs')
            elif params['name'] == EFFECT_TOOL:
                import re
                if (not isinstance(args, dict) or set(args) != {'issue', 'request_id'}
                        or type(args['issue']) is not int or args['issue'] < 1
                        or not isinstance(args['request_id'], str)
                        or not re.fullmatch(r'[0-9a-f]{24}', args['request_id'])):
                    raise ValueError('remote confirmation accepts only issue and request_id; never consent or actor')
            elif params['name'] in {REFINEMENT_TOOL, RECIPE_SUFFIX_TOOL, RECIPE_CLOSURE_TOOL}:
                if (not isinstance(args, dict) or set(args) != {'issue', 'artifacts_dir'}
                        or type(args['issue']) is not int or args['issue'] < 1
                        or not isinstance(args['artifacts_dir'], str) or not args['artifacts_dir']):
                    raise ValueError('native recipe pause accepts only issue and artifacts_dir; never the human answer')
            elif params['name'] == RECIPE_QUESTION_TOOL:
                import re
                if (not isinstance(args, dict) or set(args) != {'issue', 'artifacts_dir', 'route'}
                        or type(args['issue']) is not int or args['issue'] < 1
                        or not isinstance(args['artifacts_dir'], str) or not args['artifacts_dir']
                        or not isinstance(args['route'], str)
                        or not re.fullmatch(r'[a-z][a-z0-9_]{0,63}', args['route'])):
                    raise ValueError('native recipe question accepts issue, artifacts_dir and mapped route; never the human answer')
            elif (not isinstance(args, dict) or set(args) != {'command', 'inputs'}):
                raise ValueError('catalog wrapper accepts only command and inputs')
            try:
                if params['name'] == RECIPE_CLOSURE_TOOL:
                    from .conversation_store import IssueConversationStore
                    from .native_refinement_answer import _developer
                    from .conversation_plan_validation import local_handoff_script, _call
                    from .conversation_skill_runner import execute_resolved_recipe
                    from .discord_publisher import resolve_worklog_root
                    worklog = resolve_worklog_root(self.workspace)
                    issue_root = worklog / f"issue-{args['issue']}"
                    owner = IssueConversationStore(worklog, args['issue']).snapshot()['owner_channel']
                    if owner is not None and owner != self.adapter:
                        raise ConversationError('Resume this issue in its owning conversation adapter.')
                    _developer(self.workspace, args['issue'])
                    source = Path(args['artifacts_dir']).absolute()
                    if not source.resolve(strict=True).is_relative_to(issue_root.resolve(strict=True)):
                        raise ConversationError('native closure source belongs to another issue')
                    script = local_handoff_script(self.workspace, self.workspace,
                                                  'native_recipe_closure')
                    arguments = ['inspect-native', '--issue', str(args['issue']),
                                 '--source', str(source), '--adapter', self.adapter]
                    checked = _call(script, self.workspace, arguments, max_output=512 * 1024, timeout=60)
                    if (checked.get('status') != 'ready' or checked.get('issue') != args['issue']
                            or checked.get('adapter') != self.adapter
                            or not isinstance(checked.get('recipe'), str)
                            or not isinstance(checked.get('session_name'), str)
                            or not isinstance(checked.get('inputs'), dict)
                            or any(not isinstance(key, str) or not isinstance(value, str)
                                   for key, value in checked['inputs'].items())
                            or not isinstance(checked.get('recovery'), dict)):
                        raise ConversationError(checked.get('reason') or 'project did not verify native recipe closure')
                    directory = issue_root / 'native-recipe-resume' / uuid.uuid4().hex
                    directory.mkdir(parents=True, mode=0o700)
                    previous_directory = Path.cwd()
                    try:
                        os.chdir(self.workspace)
                        output = execute_resolved_recipe(checked['recipe'], self.adapter,
                            checked['inputs'], directory, 900, recovery=checked['recovery'],
                            verify_recovery=lambda: {'ready': _call(script, self.workspace, arguments,
                                max_output=512 * 1024, timeout=60) == checked})
                    finally:
                        os.chdir(previous_directory)
                    try:
                        rendered_output = json.loads(output)
                    except (TypeError, ValueError):
                        rendered_output = output
                    value = {'schema_version': 1, 'status': 'complete', 'issue': args['issue'],
                             'recipe': checked['recipe'], 'session': checked['session_name'],
                             'artifacts_dir': str(directory), 'output': rendered_output}
                    result = self.result(identity, value)
                    self.completed[identity] = (params, result)
                    return
                if params['name'] == RECIPE_QUESTION_TOOL:
                    if not self.form_supported:
                        raise ConversationError('This client does not support native form elicitation.')
                    from .native_recipe_question import prepare, answer, existing
                    prepared = prepare(self.workspace, args['issue'], args['artifacts_dir'],
                                       adapter=self.adapter, route=args['route'])
                    prior = existing(self.workspace, prepared, adapter=self.adapter)
                    if prior is not None:
                        result = self.result(identity, prior)
                        self.completed[identity] = (params, result)
                        return
                    reply = self.ask_text(identity, prepared['question'])
                    value = ({'schema_version': 1, 'status': 'declined', 'issue': args['issue']}
                             if reply is None else answer(self.workspace, prepared, reply,
                                adapter=self.adapter, mcp_session=self.session, actor=self.actor))
                    result = self.result(identity, value)
                    self.completed[identity] = (params, result)
                    return
                if params['name'] == RECIPE_SUFFIX_TOOL:
                    if not self.form_supported:
                        raise ConversationError('This client does not support native form elicitation.')
                    from .conversation_store import IssueConversationStore
                    from .native_refinement_answer import _developer
                    from .conversation_routing import ConversationRouting
                    from .recipe_suffix_resume import load
                    from .catalog_confirmation import pending, recorded, present, answer, claim_native
                    from .conversation_skill_runner import execute_resolved_recipe
                    from .discord_publisher import resolve_worklog_root
                    owner = IssueConversationStore(resolve_worklog_root(self.workspace), args['issue']).snapshot()['owner_channel']
                    if owner is not None and owner != self.adapter:
                        raise ConversationError('Resume this issue in its owning conversation adapter.')
                    _developer(self.workspace, args['issue'])
                    route = ConversationRouting.from_project(self.workspace)
                    handoff = route.handoff('issue_refinement')
                    if handoff.get('kind') != 'recipe':
                        raise ConversationError('project refinement handoff must be a recipe')
                    source = Path(args['artifacts_dir'])
                    _, _, session_name = load(self.workspace, source, issue=args['issue'],
                                              recipe=handoff['name'], adapter=self.adapter)
                    native_root = resolve_worklog_root(self.workspace) / f"issue-{args['issue']}"
                    relative = source.resolve(strict=True).relative_to(native_root)
                    if not relative.parts or relative.parts[0] not in {'native-refinement', 'native-refinement-resume'}:
                        raise ConversationError('native resume requires original native recipe artifacts')
                    records = json.loads((source / 'results.json').read_text(encoding='utf-8'))['results']
                    paused = json.loads((source / f"step-{len(records):03d}" / 'pause.json').read_text(encoding='utf-8'))
                    semantic = paused.get('human_request') if isinstance(paused, dict) else None
                    current = pending(self.workspace, args['issue'])
                    if not isinstance(semantic, dict):
                        raise ConversationError('original base pause has no catalog question')
                    previous = recorded(self.workspace, args['issue'])
                    if (previous is not None and previous['status'] == 'answered'
                            and previous['request_sha256'] == semantic.get('request_sha256')
                            and previous.get('delivery_adapter') != self.adapter):
                        raise ConversationError('base answer belongs to another delivery adapter')
                    if current is not None and (semantic.get('id') != current['id']
                                                or semantic.get('request_sha256') != current['request_sha256']):
                        raise ConversationError('a different catalog question is pending for this issue')
                    selection = None
                    if current is not None:
                        origin = current.get('origin')
                        if origin is None:
                            current = claim_native(self.workspace, args['issue'], current['id'], adapter=self.adapter)
                        elif origin != {'adapter': self.adapter, 'session': self.session, 'actor': self.actor}:
                            raise ConversationError('catalog question belongs to another human adapter session')
                        shown = present(self.workspace, args['issue'], current['id'],
                                        adapter=self.adapter, session=self.session, actor=self.actor)
                        selection = self.ask_catalog(identity, shown)
                        if selection is not None:
                            answer(self.workspace, args['issue'], current['id'], selection,
                                   adapter=self.adapter, session=self.session, actor=self.actor)
                    if current is not None and selection != 'yes':
                        value = {'schema_version': 1, 'status': 'declined', 'issue': args['issue']}
                    else:
                        # A missing pending question has expired or was already answered.
                        # Only the original final command may run: it either consumes its
                        # scoped answer or asks the core for a fresh human decision.
                        directory = (resolve_worklog_root(self.workspace) / f"issue-{args['issue']}" /
                                     'native-refinement-resume' / uuid.uuid4().hex)
                        directory.mkdir(parents=True, mode=0o700)
                        prior_adapter = os.environ.get('AI_EVO_HUMAN_ADAPTER')
                        previous_directory = Path.cwd()
                        os.environ['AI_EVO_HUMAN_ADAPTER'] = self.adapter
                        try:
                            os.chdir(self.workspace)
                            output = execute_resolved_recipe(handoff['name'], self.adapter, {'issue': str(args['issue'])},
                                directory, 900, resume_source={'artifacts': str(source), 'issue': args['issue']})
                        finally:
                            os.chdir(previous_directory)
                            if prior_adapter is None: os.environ.pop('AI_EVO_HUMAN_ADAPTER', None)
                            else: os.environ['AI_EVO_HUMAN_ADAPTER'] = prior_adapter
                        parsed = json.loads(output)
                        value = {'schema_version': 1,
                                 'status': 'paused' if isinstance(parsed, dict) and parsed.get('status') == 'paused' else 'complete',
                                 'issue': args['issue'], 'session': session_name,
                                 'artifacts_dir': str(directory), 'output': parsed}
                    result = self.result(identity, value)
                    self.completed[identity] = (params, result)
                    return
                if params['name'] == REFINEMENT_TOOL:
                    if not self.form_supported:
                        raise ConversationError('This client does not support native form elicitation; no answer was recorded.')
                    from .native_refinement_answer import prepare, record, existing, checked_result
                    prior = existing(self.workspace, args['issue'], args['artifacts_dir'], adapter=self.adapter)
                    if prior is not None:
                        result = self.result(identity, prior)
                        self.completed[identity] = (params, result)
                        return
                    prepared = prepare(self.workspace, args['issue'], args['artifacts_dir'], adapter=self.adapter)
                    answer = self.ask_text(identity, prepared['question'])
                    value = ({'schema_version':1,'status':'declined','issue':args['issue']}
                             if answer is None else record(self.workspace, prepared, answer,
                                                            adapter=self.adapter, session=self.session, actor=self.actor))
                    result = self.result(identity, checked_result(value))
                    self.completed[identity] = (params, result)
                    return
                if params['name'] == RESOLUTION_TOOL:
                    if not self.form_supported:
                        raise ConversationError('This client does not support native form elicitation; no correction was applied.')
                    from .native_investigation_resolution import prepare, question, resolve
                    preview = prepare(self.workspace, args['issue'])
                    accepted = self.ask(identity, {'id': uuid.uuid4().hex},
                                        message=question(preview), title='Apply this exact plan correction?')
                    value = resolve(self.workspace, args['issue'], preview, accepted)
                    result = self.result(identity, value)
                    self.completed[identity] = (params, result)
                    return
                if params['name'] == EFFECT_TOOL:
                    if not self.form_supported:
                        raise ConversationError('This client does not support native form elicitation; no authorization was recorded.')
                    from .native_remote_confirmation import prepare, resolve
                    gate, request, developer = prepare(self.workspace, args['issue'], args['request_id'])
                    from .remote_effect_presentation import present
                    presentation = present(request)
                    accepted = self.ask(identity, {'id': uuid.uuid4().hex}, message=presentation['text'],
                        title=presentation['question'],
                        choices=[presentation['approve_label'], presentation['decline_label']] if 'presentation' in request else None)
                    value = resolve(self.workspace, gate, request, developer, accepted=accepted,
                                    adapter=self.adapter, session=self.session, actor=self.actor)
                    result = self.result(identity, value)
                    self.completed[identity] = (params, result)
                    return
                from .native_catalog import execute_command
                presentation = None
                command_result = None
                if params['name'] == COMMAND_TOOL:
                    command_result, presentation = execute_command(self.workspace, self.adapter, self.session, args['command'], args['inputs'])
                    semantic = command_result.get('human_request') if isinstance(command_result, dict) else None
                    if semantic is None:
                        result = self.result(identity, command_result, presentation=presentation)
                        self.completed[identity] = (params, result)
                        return
                    if isinstance(semantic, dict) and semantic.get('kind') == 'catalog-choice':
                        if not self.form_supported:
                            raise ConversationError('This client does not support native form elicitation; no answer was recorded.')
                        from .catalog_confirmation import pending, present, answer
                        current = pending(self.workspace, semantic['issue'])
                        if not current or current['id'] != semantic.get('id') or current['request_sha256'] != semantic.get('request_sha256'):
                            raise ConversationError('catalog question changed')
                        request = present(self.workspace, semantic['issue'], current['id'], adapter=self.adapter, session=self.session, actor=self.actor)
                        choice = self.ask_catalog(identity, request)
                        if choice is not None:
                            answer(self.workspace, semantic['issue'], current['id'], choice, adapter=self.adapter, session=self.session, actor=self.actor)
                            command_result, presentation = execute_command(self.workspace, self.adapter, self.session, args['command'], args['inputs'])
                        result = self.result(identity, command_result, presentation=presentation)
                        self.completed[identity] = (params, result)
                        return
                    if (not isinstance(semantic, dict) or semantic.get('kind') != 'wip-adoption'
                            or type(semantic.get('issue')) is not int):
                        raise ConversationError('unsupported or invalid structured human request from catalog')
                    issue = semantic['issue']
                else:
                    issue = args['issue']
                if not self.form_supported:
                    raise ConversationError('This client does not support native form elicitation; no authorization was recorded.')
                request = prepare_wip(self.workspace, self.workspace, issue, self.actor, self.adapter, self.session)
                if command_result is not None and semantic.get('request_sha256') != request['preview']['request_sha256']:
                    raise ConversationError('catalog question no longer matches the current snapshot')
                accepted = self.ask(identity, request)
                value = resolve_wip(self.workspace, self.workspace, request, actor=self.actor, adapter=self.adapter,
                                    session=self.session, request_id=request['id'], accepted=accepted)
                if command_result is not None and value['status'] == 'adopted':
                    value, presentation = execute_command(self.workspace, self.adapter, self.session, args['command'], args['inputs'])
                else:
                    presentation = None
                result = self.result(identity, value, presentation=presentation)
            except (ConversationError, OSError, ValueError, RuntimeError, TimeoutError, subprocess.TimeoutExpired) as exc:
                result = self.result(identity, {'status': 'blocked', 'reason': str(exc)}, True)
            self.completed[identity] = (params, result)
            if len(self.completed) > 100: self.completed.pop(next(iter(self.completed)))
        else: self.error(identity, -32601, 'Unknown MCP method')

    def run(self):
        while True:
            message = None
            try:
                message = self.read()
                if message is None: return
                self.handle(message)
            except (ValueError, TypeError, KeyError) as exc:
                self.error(message.get('id') if isinstance(message, dict) else None, -32602, str(exc))


def serve(workspace, adapter):
    if os.environ.get('AI_EVO_CAPABILITY_DIRECTORY'):
        raise ConversationError('Native human-input server must be launched by the client on the host')
    HumanInputServer(workspace, adapter, sys.stdin, sys.stdout).run()
