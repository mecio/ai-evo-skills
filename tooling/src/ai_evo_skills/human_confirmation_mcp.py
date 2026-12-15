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

    def ask(self, call_id, request):
        identity = 'human-' + request['id']
        self.send({'id': identity, 'method': 'elicitation/create', 'params': {
            'mode': 'form', 'message': question_text(request),
            'requestedSchema': {'type': 'object', 'properties': {
                'confirm': {'type': 'boolean', 'title': 'Adopt this exact WIP?', 'default': False}},
                'required': ['confirm']}}})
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
                        and value['content'] == {'confirm': True}
                        and type(value['content']['confirm']) is bool)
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
            self.send({'id': identity, 'result': {'tools': [{
                'name': TOOL, 'description': 'Ask the human in this Codex/Claude interface to adopt verified preexisting WIP. Never supplies consent from model arguments. No automatic resume.',
                'inputSchema': {'type': 'object', 'additionalProperties': False, 'required': ['issue'],
                                'properties': {'issue': {'type': 'integer', 'minimum': 1}}},
                'annotations': {'readOnlyHint': False, 'destructiveHint': False, 'idempotentHint': True}}, {
                'name': COMMAND_TOOL, 'description': 'Core wrapper: execute a direct catalog command with validated inputs, present any structured human question in this active adapter, and return formatted validated output.',
                'inputSchema': {'type': 'object', 'additionalProperties': False, 'required': ['command', 'inputs'],
                    'properties': {'command': {'type': 'string'}, 'inputs': {'type': 'object', 'additionalProperties': {'type': 'string'}}}},
                'annotations': {'readOnlyHint': False, 'destructiveHint': True}}]}})
        elif method == 'tools/call':
            if not isinstance(identity, (str, int)) or isinstance(identity, bool): raise ValueError('invalid request ID')
            if identity in self.completed:
                previous, result = self.completed[identity]
                if previous != params: self.error(identity, -32600, 'Request ID reused with different arguments')
                else: self.send({'id': identity, 'result': result})
                return
            if not isinstance(params, dict) or params.get('name') not in {TOOL, COMMAND_TOOL}: raise ValueError('unknown core wrapper tool')
            args = params.get('arguments')
            if params['name'] == TOOL:
                if not isinstance(args, dict) or set(args) != {'issue'} or type(args['issue']) is not int or args['issue'] < 1:
                    raise ValueError('tool accepts only a positive issue; consent and actor are not model inputs')
            elif (not isinstance(args, dict) or set(args) != {'command', 'inputs'}):
                raise ValueError('catalog wrapper accepts only command and inputs')
            try:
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
            except (ConversationError, OSError, ValueError, TimeoutError, subprocess.TimeoutExpired) as exc:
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
