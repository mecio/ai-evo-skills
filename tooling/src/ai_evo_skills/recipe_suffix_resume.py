"""Verify a paused recipe's original journal before retrying its final command."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re

from .autopilot import _attempt
from .discord_publisher import resolve_worklog_root
from .output_contract import decode_result
from .recipe_runtime import advance_recipe, validate_recipe_snapshot


def _read(path: Path, limit: int = 4 * 1024 * 1024) -> bytes:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
        raise ValueError(f'unsafe or missing recipe artifact: {path.name}')
    return path.read_bytes()


def load(workspace: Path, source: Path, *, issue: int, recipe: str, adapter: str) -> tuple[dict, list[dict], str]:
    """Return the validated original plan and prefix; never trust a supplied prefix."""
    if type(issue) is not int or issue < 1:
        raise ValueError('resume requires a positive issue')
    worklog = resolve_worklog_root(workspace)
    issue_root = worklog / f'issue-{issue}'
    raw_source = Path(source).absolute()
    if any(path.is_symlink() and path.name != '.ai-evo-work'
           for path in (raw_source, *raw_source.parents) if path != worklog.parent):
        raise ValueError('recipe resume source contains a symlink')
    source = raw_source.resolve(strict=True)
    if not source.is_relative_to(issue_root) or source == issue_root:
        raise ValueError('recipe resume source must be an unlinked issue artifact directory')
    plan = json.loads(_read(source / 'plan.json'))
    journal = json.loads(_read(source / 'results.json'))
    validate_recipe_snapshot(plan)
    if (plan.get('recipe') != recipe or plan.get('profile', {}).get('adapter') != adapter
            or not isinstance(journal, dict) or set(journal) != {'results'}
            or not isinstance(journal['results'], list) or not journal['results']):
        raise ValueError('recipe resume source differs from the mapped recipe or adapter')
    recorded = journal['results']
    failed = recorded[-1]
    if not isinstance(failed, dict) or failed.get('status') != 'failed' or failed.get('exit_code') != 3:
        raise ValueError('recipe resume requires a recorded command pause')
    prefix = recorded[:-1]
    if not prefix or any(not isinstance(item, dict) or item.get('status') not in {'succeeded', 'skipped'} for item in prefix):
        raise ValueError('recipe resume prefix is not complete')
    for index, result in enumerate(prefix, 1):
        if result['status'] != 'succeeded':
            continue
        step = plan['execution']['steps'][index - 1]
        if (source / f'step-{index:03d}').is_symlink():
            raise ValueError('recipe resume step artifact is linked')
        execution = step.get('application', {}).get('execution', {})
        if execution.get('kind') == 'host' and execution.get('handler') == 'save_worklog_output':
            continue  # Its original bytes are checked against the completed session below.
        contract = step.get('application', {}).get('output_contract', {}).get('schema')
        if not isinstance(contract, dict):
            continue  # Host worklog steps are checked against the durable session below.
        original = json.loads(_read(source / f'step-{index:03d}' / 'output.json'))
        saved = result.get('output')
        if not isinstance(saved, str):
            raise ValueError('recipe resume result is not the original command output')
        expected = saved if contract.get('x-ai-evo-output-format') == 'text' else json.loads(saved)
        if original != expected:
            raise ValueError('recipe resume result differs from the original command artifact')
    transition = advance_recipe({'plan': plan, 'results': prefix})
    if (transition.get('status') != 'ready' or transition['step']['id'] != failed.get('step')
            or plan['execution']['steps'][-1]['id'] != failed['step']):
        raise ValueError('paused command is not the final step of this recipe')
    index = len(recorded)
    step_dir = source / f'step-{index:03d}'
    if step_dir.is_symlink():
        raise ValueError('recipe resume pause artifact is linked')
    diagnostic = json.loads(_read(step_dir / 'diagnostic.json', 64 * 1024))
    raw = _read(step_dir / 'pause.json', 512 * 1024)
    if (diagnostic.get('code') != 'command-paused' or diagnostic.get('exit_code') != 3
            or _read(step_dir / 'output.json', 512 * 1024) != raw):
        raise ValueError('recipe resume pause differs from its command receipt')
    contract = transition['step']['application'].get('output_contract', {}).get('schema')
    if not isinstance(contract, dict):
        raise ValueError('paused command has no output contract')
    pause = decode_result(raw, contract)
    if not isinstance(pause, dict) or pause.get('status') != 'input-required':
        raise ValueError('recipe resume requires a typed input-required pause')
    sessions = {node.get('with', {}).get('worklog_session_name') for node in plan['execution']['steps']
                if isinstance(node.get('with', {}).get('worklog_session_name'), str)}
    if len(sessions) != 1:
        raise ValueError('recipe resume has no unique worklog session')
    session = next(iter(sessions))
    match = re.fullmatch(rf'issue-{issue}/(attempt-[0-9]{{2,}})/[A-Za-z0-9_-]+', session)
    if match is None or match[1] != _attempt(issue_root):
        raise ValueError('recipe resume attempt changed')
    checkpoint = json.loads(_read(worklog / session / 'session.json', 512 * 1024))
    if (checkpoint.get('session_name') != session or checkpoint.get('recipe_name') != recipe
            or checkpoint.get('status') != 'completed' or not isinstance(checkpoint.get('entries'), list)):
        raise ValueError('recipe resume checkpoint is missing or incomplete')
    # The source command and the durable worklog must agree on the analysis bytes.
    output_hashes = {hashlib.sha256(item['output'].encode()).hexdigest() for item in prefix
                     if item.get('status') == 'succeeded' and isinstance(item.get('output'), str)}
    if not any(item.get('output_sha256') in output_hashes for item in checkpoint['entries']
               if isinstance(item, dict)):
        raise ValueError('recipe resume checkpoint does not match the original results')
    return plan, prefix, session
