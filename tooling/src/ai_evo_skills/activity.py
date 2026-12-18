"""Issue activity feed for recipe and command progress."""
from __future__ import annotations

import base64
import binascii
import fcntl
import hashlib
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from .worklog_paths import locate_issue_worklog


SESSION_RE = re.compile(r'[A-Za-z0-9][A-Za-z0-9._/-]{0,255}')
STEP_RE = re.compile(r'[a-z][a-z0-9_]*(?:\.(?:[a-z][a-z0-9_]*|[0-9]+))*')
NOTE_ID_RE = re.compile(r'[a-z0-9][a-z0-9._-]{0,63}')
PULL_REQUEST_PATH_RE = re.compile(r'/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/pull/[1-9][0-9]*')


class ActivityConflict(ValueError):
    """A session-scoped event id was reused with a different payload."""


def validate_pull_request_url(value: str | None) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > 500:
        raise ValueError('invalid GitHub pull request URL')
    parsed = urlsplit(value)
    if (parsed.scheme != 'https' or parsed.netloc != 'github.com'
            or parsed.query or parsed.fragment or not PULL_REQUEST_PATH_RE.fullmatch(parsed.path)):
        raise ValueError('invalid GitHub pull request URL')
    return value


def _issue_from_session(session: str) -> int | None:
    issues = re.findall(r'(?:^|/)issue-([1-9][0-9]*)(?:/|$)', session)
    return int(issues[-1]) if issues else None


def validate_coordinates(issue: int, session: str) -> tuple[int, str]:
    if not isinstance(issue, int) or isinstance(issue, bool) or issue < 1:
        raise ValueError('issue must be positive')
    if not isinstance(session, str) or not SESSION_RE.fullmatch(session):
        raise ValueError('invalid session')
    if _issue_from_session(session) != issue:
        raise ValueError('activity session must identify the selected issue')
    return issue, session


def _context_payload(issue: int, session: str, recipe: str | None,
                     step: str | None, command: str) -> dict:
    validate_coordinates(issue, session)
    if recipe is not None and (not isinstance(recipe, str) or not recipe or len(recipe) > 64):
        raise ValueError('invalid activity recipe')
    if step is not None and (not isinstance(step, str) or not STEP_RE.fullmatch(step)):
        raise ValueError('invalid activity step')
    if (recipe is None) != (step is None):
        raise ValueError('activity recipe and step must either both be present or both be null')
    if not isinstance(command, str) or not command or len(command) > 128:
        raise ValueError('invalid activity command')
    return {
        'type': 'ai-evo-activity-context',
        'version': '1.0',
        'issue': issue,
        'session': session,
        'recipe': recipe,
        'step': step,
        'command': command,
    }


def _encode_context(payload: dict) -> str:
    raw = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(',', ':')).encode('ascii')
    encoded = base64.urlsafe_b64encode(raw).decode('ascii').rstrip('=')
    return 'v1.' + encoded


def make_context(issue: int, session: str, recipe: str | None,
                 step: str | None, command: str) -> dict:
    """Build the structured executor context and its opaque CLI token."""
    payload = _context_payload(issue, session, recipe, step, command)
    return {**payload, 'note_context': _encode_context(payload)}


def decode_context(token: str) -> dict:
    """Decode and validate an activity-note context token."""
    if not isinstance(token, str) or not token.startswith('v1.'):
        raise ValueError('invalid activity context token')
    encoded = token[3:]
    try:
        raw = base64.b64decode(encoded + '=' * (-len(encoded) % 4), altchars=b'-_', validate=True)
        value = json.loads(raw.decode('ascii'))
    except (binascii.Error, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError('invalid activity context token') from exc
    if not isinstance(value, dict) or set(value) != {
        'type', 'version', 'issue', 'session', 'recipe', 'step', 'command'
    }:
        raise ValueError('invalid activity context token')
    if value.get('type') != 'ai-evo-activity-context' or value.get('version') != '1.0':
        raise ValueError('unsupported activity context token')
    payload = _context_payload(value.get('issue'), value.get('session'), value.get('recipe'),
                               value.get('step'), value.get('command'))
    if _encode_context(payload) != token:
        raise ValueError('activity context token is not canonical')
    return {**payload, 'note_context': token}


def validate_context(context: dict) -> None:
    """Validate that structured fields and the note token describe the same context."""
    if not isinstance(context, dict) or 'note_context' not in context:
        raise ValueError('invalid activity context')
    decoded = decode_context(context['note_context'])
    if decoded != context:
        raise ValueError('activity context fields do not match note_context')


def note_event_id(context: dict, note_id: str) -> str:
    """Derive one stable event id for a logical note in a resolved step instance."""
    validate_context(context)
    if not isinstance(note_id, str) or not NOTE_ID_RE.fullmatch(note_id):
        raise ValueError('note id must use 1-64 lowercase letters, digits, dot, underscore or hyphen')
    identity = {
        key: context[key]
        for key in ('issue', 'session', 'recipe', 'step', 'command')
    }
    identity['note_id'] = note_id
    canonical = json.dumps(identity, ensure_ascii=True, sort_keys=True, separators=(',', ':'))
    return 'note:v1:' + hashlib.sha256(canonical.encode('ascii')).hexdigest()


def worklog_root(start: Path) -> Path:
    for candidate in (start.resolve(), *start.resolve().parents):
        if (candidate / '.ai-evo').exists():
            return candidate / '.ai-evo-work'
    raise ValueError('cannot find .ai-evo from current directory')


def activity_dir(start: Path, issue: int) -> Path:
    if isinstance(issue, bool) or not isinstance(issue, int) or issue < 1:
        raise ValueError('issue must be positive')
    root = worklog_root(start).resolve(strict=True)
    if not root.is_dir():
        raise ValueError('worklog root must be a directory')
    existing = locate_issue_worklog(root, issue)
    if existing is not None and not existing.active:
        raise ValueError(f'issue {issue} worklog is archived')
    directory = existing.path if existing is not None else root / f'issue-{issue}'
    if directory.is_symlink():
        raise ValueError('issue directory must not be a symlink')
    directory.mkdir(exist_ok=True)
    path = directory / 'activity'
    if path.is_symlink():
        raise ValueError('activity directory must not be a symlink')
    path.mkdir(exist_ok=True)
    return path


def coordinates_from_plan(plan: dict) -> tuple[int, str] | None:
    """Find the issue worklog session carried by a planned command."""
    def visit(nodes):
        for node in nodes:
            if 'for_each' in node:
                yield from visit(node['steps'])
            else:
                yield node

    coordinates: list[tuple[int, str]] = []
    for step in visit(plan['execution']['steps']):
        values = step.get('with', {})
        for key in ('worklog_session_name', 'session_name'):
            session = values.get(key)
            if not isinstance(session, str):
                continue
            issue = _issue_from_session(session)
            if issue is not None:
                coordinates.append((issue, session))
    unique = list(dict.fromkeys(coordinates))
    if len(unique) > 1:
        raise ValueError('plan contains conflicting activity coordinates')
    return unique[0] if unique else None


def append(start: Path, issue: int, session: str, recipe: str, command: str,
           activity: str, status: str, event_id: str, *,
           pull_request_url: str | None = None,
           outcome_status: str | None = None) -> dict:
    """Append locally, sharing the work-root lock only with mute transitions."""
    root = worklog_root(start).resolve(strict=True)
    descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_SH)
        return _append_locked(start, issue, session, recipe, command, activity, status, event_id,
                              pull_request_url=pull_request_url, outcome_status=outcome_status)
    finally:
        os.close(descriptor)


def _append_locked(start: Path, issue: int, session: str, recipe: str, command: str,
                   activity: str, status: str, event_id: str, *,
                   pull_request_url: str | None = None,
                   outcome_status: str | None = None) -> dict:
    if not SESSION_RE.fullmatch(session):
        raise ValueError('invalid session')
    if status not in {'started', 'completed', 'failed', 'waiting', 'progress'}:
        raise ValueError('invalid status')
    if not activity.strip() or len(activity) > 500:
        raise ValueError('activity must contain 1-500 characters')
    if not event_id or len(event_id) > 300:
        raise ValueError('invalid event id')
    pull_request_url = validate_pull_request_url(pull_request_url)
    if outcome_status is not None and (not isinstance(outcome_status, str)
            or outcome_status not in {'completed', 'adopted', 'incomplete',
                                      'input-required', 'blocked'}):
        raise ValueError('invalid structured outcome status')
    directory = activity_dir(start, issue)
    lock_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        events_path = directory / 'events.jsonl'
        events = [json.loads(line) for line in events_path.read_text(encoding='utf-8').splitlines()] if events_path.exists() else []
        for event in events:
            if event['event_id'] == event_id and event['session'] == session:
                expected = {
                    'issue': issue, 'session': session, 'recipe': recipe,
                    'command': command or None, 'activity': activity, 'status': status,
                    'event_id': event_id, 'pull_request_url': pull_request_url,
                    'outcome_status': outcome_status,
                }
                if all(event.get(key) == value for key, value in expected.items()):
                    return event
                raise ActivityConflict(
                    f'activity event conflict for session {session!r} and event_id {event_id!r}'
                )
        event = {
            'schema_version': 1, 'sequence': len(events) + 1, 'event_id': event_id,
            'recorded_at': datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z'),
            'issue': issue, 'session': session, 'recipe': recipe,
            'recipe_number': (int(match.group(1)) if (match := re.search(r'-recipe-([0-9]{2})-', recipe)) else None),
            'command': command or None, 'activity': activity, 'status': status,
        }
        if pull_request_url is not None:
            event['pull_request_url'] = pull_request_url
        if outcome_status is not None:
            event['outcome_status'] = outcome_status
        with events_path.open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(event, ensure_ascii=False, sort_keys=True) + '\n')
            stream.flush()
            os.fsync(stream.fileno())
        descriptor, temporary = tempfile.mkstemp(dir=directory, prefix='.current-')
        try:
            with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
                json.dump(event, stream, ensure_ascii=False, indent=2)
                stream.write('\n')
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, directory / 'current.json')
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        return event
    finally:
        os.close(lock_fd)


def _structured_outcome_status(output: object) -> str | None:
    """Read a typed outcome without interpreting its reason text."""
    try:
        value = json.loads(output) if isinstance(output, str) else output
    except (ValueError, TypeError):
        return None
    if (not isinstance(value, dict) or value.get('schema_version') != 1
            or not isinstance(value.get('reason'), str)):
        return None
    status = value.get('status')
    return status if status in {'completed', 'adopted', 'incomplete',
                                'input-required', 'blocked'} else None


def observe_transition(start: Path, issue: int, session: str, request: dict, transition: dict) -> None:
    recipe = request['plan']['recipe']
    results = request['results']
    if not results:
        append(start, issue, session, recipe, '', recipe, 'started', f'{session}:recipe:start')
    else:
        result = results[-1]
        step_name = result['step']
        step = next((item for item in request['plan']['execution']['steps'] if item['id'] == step_name), None)
        if step is None:
            for node in request['plan']['execution']['steps']:
                if 'for_each' not in node:
                    continue
                template_id = re.sub(rf'^{re.escape(node["id"])}\.[0-9]+\.', node['id'] + '.', step_name)
                step = next((item for item in node['steps'] if item['id'] == template_id), None)
                if step is not None:
                    break
        command = step.get('uses', '') if step else ''
        state = 'failed' if result['status'] == 'failed' else 'completed'
        append(start, issue, session, recipe, command, step_name, state,
               f'{session}:step:{step_name}:{state}')
    if transition['status'] == 'ready':
        step = transition['step']
        append(start, issue, session, recipe, step['uses'], step['id'], 'started',
               f'{session}:step:{step["id"]}:started')
    elif transition['status'] in {'complete', 'failed'}:
        outcome_status = (_structured_outcome_status(transition.get('output'))
                          if transition['status'] == 'complete' else None)
        state = ('failed' if transition['status'] == 'failed' else
                 {'completed': 'completed', 'adopted': 'completed',
                  'incomplete': 'waiting', 'input-required': 'waiting',
                  'blocked': 'failed'}.get(outcome_status, 'completed'))
        suffix = 'failed' if state == 'failed' else 'waiting' if state == 'waiting' else 'complete'
        append(start, issue, session, recipe, '', recipe, state,
               f'{session}:recipe:{suffix}', outcome_status=outcome_status)
