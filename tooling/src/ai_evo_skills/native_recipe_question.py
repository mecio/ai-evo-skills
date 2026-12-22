"""Bind a native text answer to one schema-validated paused recipe command."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import uuid

from .autopilot import _attempt
from .conversation_models import ConversationError
from .conversation_routing import ConversationRouting
from .conversation_store import IssueConversationStore
from .discord_publisher import resolve_worklog_root
from .native_refinement_answer import _developer, _read
from .output_contract import decode_result
from .recipe_runtime import validate_recipe_snapshot


def prepare(workspace: Path, issue: int, artifacts_dir: str, *, adapter: str, route: str) -> dict:
    root = Path(workspace).resolve()
    worklog = resolve_worklog_root(root)
    owner = IssueConversationStore(worklog, issue).snapshot()['owner_channel']
    if owner is not None and owner != adapter:
        raise ConversationError('Answer this issue in its owning adapter.')
    developer = _developer(root, issue)
    handoff = ConversationRouting.from_project(root).native_question(route)
    if handoff.get('kind') != 'recipe':
        raise ConversationError('native question route must map to a recipe')
    source = Path(artifacts_dir).absolute()
    resolved = source.resolve(strict=True)
    allowed = (worklog / f'issue-{issue}' / 'native-recipe').resolve()
    if (resolved == allowed or not resolved.is_relative_to(allowed)
            or any(path.is_symlink() for path in (source, *source.parents)
                   if path not in {Path('/'), root / '.ai-evo-work'})):
        raise ConversationError('native question artifacts must be inside this issue native-recipe directory')
    plan_raw = _read(resolved / 'plan.json')
    plan = json.loads(plan_raw)
    validate_recipe_snapshot(plan)
    if plan.get('recipe') != handoff['name'] or plan.get('profile', {}).get('adapter') != adapter:
        raise ConversationError('native question plan differs from the mapped recipe or adapter')
    steps = plan['execution']['steps']
    pauses = list(resolved.glob('step-*/pause.json'))
    if len(pauses) != 1 or pauses[0].parent.is_symlink():
        raise ConversationError('native recipe must have exactly one recorded command pause')
    match = re.fullmatch(r'step-([0-9]{3})', pauses[0].parent.name)
    if match is None or not 1 <= int(match[1]) <= len(steps):
        raise ConversationError('native pause does not match the recipe plan')
    index = int(match[1])
    step = steps[index - 1]
    schema = step.get('application', {}).get('output_contract', {}).get('schema')
    if not isinstance(schema, dict):
        raise ConversationError('paused command has no output schema')
    pause_raw = _read(pauses[0])
    diagnostic = json.loads(_read(pauses[0].parent / 'diagnostic.json'))
    if (diagnostic.get('code') != 'command-paused' or diagnostic.get('exit_code') != 3
            or _read(pauses[0].parent / 'output.json') != pause_raw):
        raise ConversationError('native question is not a recorded command pause')
    output = decode_result(pause_raw, schema)
    questions = output.get('questions') if isinstance(output, dict) else None
    if (not isinstance(output, dict) or output.get('status') not in schema.get('x-ai-evo-stop-statuses', [])
            or output.get('issue', {}).get('number') != issue
            or not isinstance(questions, list) or len(questions) != 1
            or not isinstance(questions[0], str) or not questions[0]):
        raise ConversationError('native pause has no single validated question for this issue')
    sessions = {node.get('with', {}).get(key) for node in steps for key in ('worklog_session_name', 'session_name')
                if isinstance(node.get('with', {}).get(key), str)}
    if len(sessions) != 1:
        raise ConversationError('native recipe has no unique worklog session')
    session = next(iter(sessions))
    session_match = re.fullmatch(rf'issue-{issue}/(attempt-[0-9]{{2,}})/[A-Za-z0-9_-]+', session)
    if session_match is None or session_match[1] != _attempt(worklog / f'issue-{issue}'):
        raise ConversationError('native recipe attempt has changed')
    if (worklog / session / 'session.json').exists():
        raise ConversationError('recipe checkpoint already exists')
    return {'issue': issue, 'source': resolved, 'route': route, 'recipe': handoff['name'],
            'adapter': adapter, 'session': session, 'developer': developer,
            'question': questions[0], 'pause_step': pauses[0].parent.name,
            'plan_raw': plan_raw, 'pause_raw': pause_raw,
            'plan_sha256': hashlib.sha256(plan_raw).hexdigest(),
            'pause_sha256': hashlib.sha256(pause_raw).hexdigest()}


def answer(workspace: Path, prepared: dict, reply: str, *, adapter: str, mcp_session: str, actor: str) -> dict:
    if (not isinstance(reply, str) or not 1 <= len(reply.strip()) <= 4000
            or any(ord(char) < 32 for char in reply)):
        raise ConversationError('native recipe answer must be nonempty text of at most 4000 characters')
    current = prepare(workspace, prepared['issue'], str(prepared['source']), adapter=adapter,
                      route=prepared['route'])
    if any(current[key] != prepared[key] for key in
           ('recipe', 'session', 'developer', 'question', 'plan_sha256', 'pause_sha256', 'pause_step')):
        raise ConversationError('native recipe question changed while awaiting the answer')
    if (prepared['source'] / 'answer-receipt.json').exists():
        raise ConversationError('native recipe question was already answered')
    worklog = resolve_worklog_root(Path(workspace).resolve())
    destination = worklog / f"issue-{prepared['issue']}" / 'conversations' / 'artifacts' / uuid.uuid4().hex
    destination.mkdir(parents=True, mode=0o700, exist_ok=False)
    (destination / prepared['pause_step']).mkdir(mode=0o700)
    (destination / 'plan.json').write_bytes(prepared['plan_raw'])
    (destination / prepared['pause_step'] / 'pause.json').write_bytes(prepared['pause_raw'])
    envelope = {'kind': 'recipe-question-answer', 'source_kind': 'native',
                'route': prepared['route'], 'issue': prepared['issue'],
                'source_turn_id': destination.name, 'pause_sha256': prepared['pause_sha256'],
                'worklog_session_name': prepared['session'],
                'pending_question': prepared['question'], 'developer_reply': reply.strip(),
                'authenticated_developer_id': prepared['developer']}
    receipt = {'schema_version': 1, 'adapter': adapter, 'session': mcp_session, 'actor': actor,
               'developer_id': prepared['developer'], 'source_artifacts': str(prepared['source']),
               'source_plan_sha256': prepared['plan_sha256'],
               'source_pause_sha256': prepared['pause_sha256'], 'answer': envelope}
    (destination / 'native-answer.json').write_text(json.dumps(receipt, ensure_ascii=False, sort_keys=True))
    os.chmod(destination / 'native-answer.json', 0o600)
    marker = prepared['source'] / 'answer-receipt.json'
    descriptor = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
        json.dump({'schema_version': 1, 'source_turn_id': destination.name}, stream)
    return {'schema_version': 1, 'status': 'answered', 'issue': prepared['issue'],
            'worklog_session_name': prepared['session'], 'adapter': adapter,
            'developer_instructions': json.dumps(envelope, ensure_ascii=False, sort_keys=True)}


def existing(workspace: Path, prepared: dict, *, adapter: str) -> dict | None:
    marker = prepared['source'] / 'answer-receipt.json'
    if not marker.exists():
        return None
    value = json.loads(_read(marker))
    turn = value.get('source_turn_id') if isinstance(value, dict) else None
    if (not isinstance(value, dict) or value.get('schema_version') != 1 or not isinstance(turn, str)
            or not re.fullmatch(r'[0-9a-f]{32}', turn)):
        raise ConversationError('native recipe answer marker is invalid')
    worklog = resolve_worklog_root(Path(workspace).resolve())
    receipt = json.loads(_read(worklog / f"issue-{prepared['issue']}" / 'conversations' /
                               'artifacts' / turn / 'native-answer.json'))
    envelope = receipt.get('answer') if isinstance(receipt, dict) else None
    if (not isinstance(receipt, dict) or receipt.get('adapter') != adapter or receipt.get('developer_id') != prepared['developer']
            or receipt.get('source_artifacts') != str(prepared['source'])
            or receipt.get('source_plan_sha256') != prepared['plan_sha256']
            or receipt.get('source_pause_sha256') != prepared['pause_sha256']
            or not isinstance(envelope, dict) or envelope.get('source_turn_id') != turn
            or envelope.get('pending_question') != prepared['question']
            or envelope.get('worklog_session_name') != prepared['session']):
        raise ConversationError('native recipe answer receipt has changed')
    return {'schema_version': 1, 'status': 'answered', 'issue': prepared['issue'],
            'worklog_session_name': prepared['session'], 'adapter': adapter,
            'developer_instructions': json.dumps(envelope, ensure_ascii=False, sort_keys=True)}
