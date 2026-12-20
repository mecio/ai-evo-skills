"""Bind a native human answer to one validated paused project refinement recipe."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import uuid
from jsonschema import validate

from .conversation_identity import IdentityDirectory, read_issue_assignees
from .conversation_models import ConversationError
from .conversation_skill_catalog import project_handoff_skill
from .conversation_store import IssueConversationStore
from .autopilot import _attempt
from .discord_publisher import ConfigurationError, resolve_worklog_root
from .output_contract import decode_result
from .recipe_runtime import validate_recipe_snapshot

OUTPUT_SCHEMA = {'oneOf': [
    {'type':'object','additionalProperties':False,
     'required':['schema_version','status','issue','worklog_session_name','adapter','developer_instructions'],
     'properties':{'schema_version':{'const':1},'status':{'const':'answered'},
       'issue':{'type':'integer','minimum':1},'worklog_session_name':{'type':'string','minLength':1},
       'adapter':{'enum':['codex','claude']},'developer_instructions':{'type':'string','minLength':1}}},
    {'type':'object','additionalProperties':False,'required':['schema_version','status','issue'],
     'properties':{'schema_version':{'const':1},'status':{'const':'declined'},
                   'issue':{'type':'integer','minimum':1}}}]}


def checked_result(value: dict) -> dict:
    validate(value, OUTPUT_SCHEMA)
    return value


def _read(path: Path) -> bytes:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 512 * 1024:
        raise ConversationError('Native refinement artifact is missing or unsafe.')
    return path.read_bytes()


def _worklog(workspace: Path) -> Path:
    try:
        return resolve_worklog_root(workspace)
    except ConfigurationError as exc:
        raise ConversationError(str(exc)) from exc


def _developer(workspace: Path, issue: int) -> str:
    email = subprocess.run(['git', 'config', '--get', 'user.email'], cwd=workspace,
                           capture_output=True, text=True, timeout=10, check=False)
    if email.returncode or not email.stdout.strip():
        raise ConversationError('git user.email is required for native refinement.')
    worklog = _worklog(workspace)
    identities = IdentityDirectory.load(worklog / 'conversations' / 'identities.json')
    metadata = read_issue_assignees(worklog / f'issue-{issue}', issue)
    developer = identities.resolve('cli', email.stdout.strip(), metadata['repository'])
    if not identities.assignee(developer, metadata):
        raise ConversationError('The local developer is not an Assignee of this issue.')
    return developer.developer_id


def prepare(workspace: Path, issue: int, artifacts_dir: str, *, adapter: str) -> dict:
    root = Path(workspace).resolve()
    worklog = _worklog(root)
    owner = IssueConversationStore(worklog, issue).snapshot()['owner_channel']
    if owner is not None and owner != adapter:
        raise ConversationError('Answer this issue in its owning conversation adapter.')
    developer = _developer(root, issue)
    candidate = (root / artifacts_dir).absolute()
    source = candidate.resolve()
    allowed = (worklog / f'issue-{issue}' / 'native-refinement').resolve()
    if not source.is_relative_to(allowed) or source == allowed or source.is_symlink():
        raise ConversationError('Native refinement artifacts must be inside this issue native-refinement directory.')
    for path in (candidate, *candidate.parents):
        if path == worklog.parent: break
        if path == root / '.ai-evo-work' and path.resolve() == worklog:
            continue
        if path.is_symlink(): raise ConversationError('Native refinement artifact path is a symlink.')
    plan_raw = _read(source / 'plan.json')
    try:
        plan = json.loads(plan_raw)
        validate_recipe_snapshot(plan)
    except (ValueError, KeyError, TypeError, RuntimeError) as exc:
        raise ConversationError('Native refinement plan is invalid.') from exc
    kind, recipe = project_handoff_skill(root, 'issue_refinement')
    if kind != 'recipe' or plan.get('recipe') != recipe:
        raise ConversationError('Native refinement plan is not the project-mapped recipe.')
    steps = plan['execution']['steps']
    pauses = list(source.glob('step-*/pause.json'))
    if len(pauses) != 1 or pauses[0].parent.is_symlink():
        raise ConversationError('Expected exactly one native refinement pause.')
    match = re.fullmatch(r'step-([0-9]{3})', pauses[0].parent.name)
    if match is None or not 1 <= int(match[1]) <= len(steps):
        raise ConversationError('Native refinement pause does not match a planned recipe step.')
    step = steps[int(match[1]) - 1]
    if not isinstance(step, dict) or 'application' not in step:
        raise ConversationError('Native refinement command contract is missing.')
    if not isinstance(plan.get('profile'), dict) or plan['profile'].get('adapter') != adapter:
        raise ConversationError('Native refinement plan belongs to another coordinator adapter.')
    contract = step['application'].get('output_contract')
    if not isinstance(contract, dict) or not isinstance(contract.get('schema'), dict):
        raise ConversationError('Native refinement output schema is missing.')
    pause_raw = _read(pauses[0])
    diagnostic = json.loads(_read(pauses[0].parent / 'diagnostic.json'))
    if not isinstance(diagnostic, dict) or diagnostic.get('code') != 'command-paused' or diagnostic.get('exit_code') != 3:
        raise ConversationError('Native refinement command did not record a paused runtime outcome.')
    if _read(pauses[0].parent / 'output.json') != pause_raw:
        raise ConversationError('Native refinement pause differs from its validated command output.')
    try:
        output = decode_result(pause_raw, contract['schema'])
    except (ValueError, TypeError, RuntimeError) as exc:
        raise ConversationError('Native refinement pause violates the command output schema.') from exc
    questions = output.get('questions') if isinstance(output, dict) else None
    if (output.get('status') != 'user-decision-required'
            or output.get('status') not in contract['schema'].get('x-ai-evo-stop-statuses', [])
            or not isinstance(questions, list) or len(questions) != 1
            or not isinstance(questions[0], dict) or not isinstance(questions[0].get('question'), str)
            or not questions[0]['question'] or output.get('issue', {}).get('number') != issue):
        raise ConversationError('Native refinement pause has no single validated question for this issue.')
    sessions = {node.get('with', {}).get('worklog_session_name') for node in steps
                if isinstance(node, dict) and isinstance(node.get('with'), dict)
                and isinstance(node['with'].get('worklog_session_name'), str)}
    session = next(iter(sessions)) if len(sessions) == 1 else None
    match = re.fullmatch(rf'issue-{issue}/(attempt-[0-9]{{2,}})/[A-Za-z0-9_-]+', session or '')
    if (match is None or not isinstance(step.get('with'), dict)
            or (step['with'].get('issue') is not None and step['with']['issue'] != str(issue))):
        raise ConversationError('Native refinement plan has different issue or session coordinates.')
    if match[1] != _attempt(worklog / f'issue-{issue}'):
        raise ConversationError('Native refinement attempt changed after this question.')
    if (worklog / session / 'session.json').exists():
        raise ConversationError('Refinement checkpoint already exists; the question cannot be answered twice.')
    return {'issue': issue, 'session': session, 'attempt': match[1],
            'developer': developer,
            'question': questions[0]['question'], 'source': source,
            'pause_step': pauses[0].parent.name,
            'plan_raw': plan_raw, 'pause_raw': pause_raw,
            'plan_sha256': hashlib.sha256(plan_raw).hexdigest(),
            'pause_sha256': hashlib.sha256(pause_raw).hexdigest()}


def existing(workspace: Path, issue: int, artifacts_dir: str, *, adapter: str) -> dict | None:
    prepared = prepare(workspace, issue, artifacts_dir, adapter=adapter)
    marker = prepared['source'] / 'answer-receipt.json'
    if not marker.exists(): return None
    try:
        value = json.loads(_read(marker))
        turn = value['source_turn_id']
        if set(value) != {'schema_version','source_turn_id'} or value['schema_version'] != 1 or not re.fullmatch(r'[0-9a-f]{32}',turn):
            raise ValueError('invalid native answer marker')
        receipt = json.loads(_read(_worklog(Path(workspace).resolve()) / f'issue-{issue}' / 'conversations' / 'artifacts' / turn / 'native-answer.json'))
        envelope = receipt['answer']
        if (receipt['adapter'] != adapter or receipt['developer_id'] != prepared['developer']
                or receipt['source_artifacts'] != str(prepared['source'])
                or receipt['source_plan_sha256'] != prepared['plan_sha256']
                or receipt['source_pause_sha256'] != prepared['pause_sha256']
                or envelope['source_turn_id'] != turn or envelope['worklog_session_name'] != prepared['session']):
            raise ValueError('native answer receipt changed')
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise ConversationError('Native refinement answer receipt is invalid.') from exc
    return checked_result({'schema_version':1,'status':'answered','issue':issue,
        'worklog_session_name':prepared['session'],'adapter':adapter,
        'developer_instructions':json.dumps(envelope, ensure_ascii=False, sort_keys=True)})


def record(workspace: Path, prepared: dict, answer: str, *, adapter: str, session: str, actor: str) -> dict:
    if not isinstance(answer, str) or not 1 <= len(answer.strip()) <= 4000 or any(ord(c) < 32 for c in answer):
        raise ConversationError('Native refinement answer must be nonempty text of at most 4000 characters.')
    if not isinstance(session, str) or not re.fullmatch(r'[0-9a-f]{32}', session):
        raise ConversationError('Native refinement MCP session is invalid.')
    current = prepare(workspace, prepared['issue'], str(prepared['source']), adapter=adapter)
    if any(current[key] != prepared[key] for key in ('session', 'question', 'plan_sha256', 'pause_sha256', 'developer', 'pause_step')):
        raise ConversationError('Native refinement question changed while awaiting the answer.')
    if (prepared['source'] / 'answer-receipt.json').exists():
        raise ConversationError('Native refinement question was already answered.')
    worklog = _worklog(Path(workspace).resolve())
    root = worklog / f"issue-{prepared['issue']}" / 'conversations' / 'artifacts' / uuid.uuid4().hex
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    (root / prepared['pause_step']).mkdir(mode=0o700)
    (root / 'plan.json').write_bytes(prepared['plan_raw'])
    (root / prepared['pause_step'] / 'pause.json').write_bytes(prepared['pause_raw'])
    envelope = {'kind':'refinement-answer', 'source_kind':'native',
        'issue':prepared['issue'], 'source_turn_id':root.name,
        'pause_sha256':prepared['pause_sha256'],
        'worklog_session_name':prepared['session'],
        'pending_question':prepared['question'], 'developer_reply':answer.strip(),
        'authenticated_developer_id':prepared['developer'],
        'scope':'Answer only the recorded recipe 01 question; revalidate before checkpoint.'}
    receipt = {'schema_version':1,'adapter':adapter,'session':session,'actor':actor,
               'developer_id':prepared['developer'],
               'source_artifacts':str(prepared['source']),
               'source_plan_sha256':prepared['plan_sha256'],
               'source_pause_sha256':prepared['pause_sha256'],
               'answer':envelope}
    data = json.dumps(receipt, ensure_ascii=False, sort_keys=True).encode()
    (root / 'native-answer.json').write_bytes(data)
    os.chmod(root / 'native-answer.json', 0o600)
    marker = prepared['source'] / 'answer-receipt.json'
    descriptor = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
        json.dump({'schema_version':1,'source_turn_id':root.name}, stream)
    return {'schema_version':1,'status':'answered','issue':prepared['issue'],
            'worklog_session_name':prepared['session'], 'adapter':adapter,
            'developer_instructions':json.dumps(envelope, ensure_ascii=False, sort_keys=True)}
