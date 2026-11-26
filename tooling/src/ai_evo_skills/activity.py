"""Issue activity feed for recipe and command progress."""
from __future__ import annotations

import fcntl
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path


def worklog_root(start: Path) -> Path:
    for candidate in (start.resolve(), *start.resolve().parents):
        if (candidate / '.ai-evo').exists():
            return candidate / '.ai-evo-work'
    raise ValueError('cannot find .ai-evo from current directory')


def activity_dir(start: Path, issue: int) -> Path:
    if issue < 1:
        raise ValueError('issue must be positive')
    root = worklog_root(start).resolve(strict=True)
    if not root.is_dir():
        raise ValueError('worklog root must be a directory')
    directory = root / f'issue-{issue}'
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

    for step in visit(plan['execution']['steps']):
        values = step.get('with', {})
        for key in ('worklog_session_name', 'session_name'):
            session = values.get(key)
            if not isinstance(session, str):
                continue
            issues = re.findall(r'(?:^|/)issue-([1-9][0-9]*)(?:/|$)', session)
            if issues:
                return int(issues[-1]), session
    return None


def append(start: Path, issue: int, session: str, recipe: str, command: str,
           activity: str, status: str, event_id: str) -> dict:
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._/-]{0,255}', session):
        raise ValueError('invalid session')
    if status not in {'started', 'completed', 'failed', 'waiting', 'progress'}:
        raise ValueError('invalid status')
    if not activity.strip() or len(activity) > 500:
        raise ValueError('activity must contain 1-500 characters')
    if not event_id or len(event_id) > 300:
        raise ValueError('invalid event id')
    directory = activity_dir(start, issue)
    lock_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        events_path = directory / 'events.jsonl'
        events = [json.loads(line) for line in events_path.read_text(encoding='utf-8').splitlines()] if events_path.exists() else []
        for event in events:
            if event['event_id'] == event_id and event['session'] == session:
                return event
        event = {
            'schema_version': 1, 'sequence': len(events) + 1, 'event_id': event_id,
            'recorded_at': datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z'),
            'issue': issue, 'session': session, 'recipe': recipe,
            'recipe_number': (int(match.group(1)) if (match := re.search(r'-recipe-([0-9]{2})-', recipe)) else None),
            'command': command or None, 'activity': activity, 'status': status,
        }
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
        append(start, issue, session, recipe, '', recipe, 'completed' if transition['status'] == 'complete' else 'failed',
               f'{session}:recipe:{transition["status"]}')
