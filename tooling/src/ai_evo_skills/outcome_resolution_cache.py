"""Evidence-backed resolution proposals. Candidates never authorize execution."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import stat
from typing import Any
from functools import lru_cache
from importlib.resources import files
from jsonschema import Draft202012Validator

from .outcome_resolution import resolve, validate_policy

MAX_FILE = 4 * 1024 * 1024
ID = re.compile(r'^[a-f0-9]{64}$')
ATTEMPT = re.compile(r'^attempt-[0-9]{2,}$')


def _read(path: Path) -> tuple[Any, str]:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_FILE:
        raise ValueError(f'unsafe resolution evidence: {path.name}')
    raw = path.read_bytes()
    def pairs(items):
        value = {}
        for key, item in items:
            if key in value:
                raise ValueError('duplicate evidence key')
            value[key] = item
        return value
    value = json.loads(raw, object_pairs_hook=pairs,
                       parse_constant=lambda _: (_ for _ in ()).throw(ValueError('nonfinite evidence number')))
    return value, hashlib.sha256(raw).hexdigest()


def _inside_attempt(worklog: Path, issue: int, attempt: str, folder: Path) -> Path:
    if type(issue) is not int or issue < 1 or not ATTEMPT.fullmatch(attempt):
        raise ValueError('invalid issue or attempt')
    root = worklog / f'issue-{issue}' / attempt
    if (not root.is_dir() or root.is_symlink()
            or not root.resolve(strict=True).is_relative_to(worklog.resolve(strict=True))):
        raise ValueError('issue attempt is missing or unsafe')
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError('artifact directory is missing or unsafe')
    resolved = folder.resolve(strict=True)
    if not resolved.is_relative_to(root.resolve(strict=True)):
        raise ValueError('artifact directory is outside the issue attempt')
    return resolved


def verified_outcome(worklog: Path, issue: int, attempt: str, folder: Path) -> dict[str, Any]:
    """Replay a recipe or revalidate a command result and its resolution sidecar."""
    folder = _inside_attempt(worklog, issue, attempt, folder)
    plan, plan_digest = _read(folder / 'plan.json')
    receipt, receipt_digest = _read(folder / 'resolution.json')
    if (folder / 'complete.json').exists():
        from .recipe_runtime import advance_recipe
        journal, journal_digest = _read(folder / 'results.json')
        complete, complete_digest = _read(folder / 'complete.json')
        if not isinstance(journal, dict) or not isinstance(journal.get('results'), list):
            raise ValueError('invalid recipe journal')
        replay = advance_recipe({'plan': plan, 'results': journal['results']})
        if (replay.get('status') != 'complete' or replay.get('output') != complete.get('output')
                or replay.get('resolution') != receipt or complete.get('resolution') != receipt):
            raise ValueError('recipe outcome does not replay')
        digests = {'plan': plan_digest, 'journal': journal_digest,
                   'result': complete_digest, 'resolution': receipt_digest}
    else:
        from .output_contract import decode_result
        output, output_digest = _read(folder / 'output.json')
        diagnostic, diagnostic_digest = _read(folder / 'diagnostic.json')
        contract = plan.get('application', {}).get('output_contract') if isinstance(plan, dict) else None
        if not isinstance(contract, dict) or not isinstance(contract.get('schema'), dict):
            raise ValueError('command plan has no output contract')
        if not isinstance(diagnostic, dict) or diagnostic.get('exit_code') not in (0, 3):
            raise ValueError('command result has no successful or declared-pause diagnostic')
        parsed = decode_result(json.dumps(output, ensure_ascii=False).encode(), contract['schema'])
        if parsed != output or resolve(contract['schema'], output) != receipt:
            raise ValueError('command outcome does not match its contract')
        digests = {'plan': plan_digest, 'result': output_digest,
                   'diagnostic': diagnostic_digest, 'resolution': receipt_digest}
    if not isinstance(receipt, dict) or receipt.get('schema_version') != 1:
        raise ValueError('invalid resolution receipt')
    return {'path': str(folder.relative_to(worklog.resolve(strict=True))),
            'digests': digests, 'resolution': receipt}


def _output_value(folder: Path) -> dict[str, Any]:
    if (folder / 'complete.json').exists():
        complete, _ = _read(folder / 'complete.json')
        output = json.loads(complete['output'])
    else:
        output, _ = _read(folder / 'output.json')
    if not isinstance(output, dict):
        raise ValueError('resolution output must be an object')
    return output


def _candidate_dir(worklog: Path, issue: int, attempt: str) -> Path:
    root = worklog / f'issue-{issue}' / attempt
    if (not root.is_dir() or root.is_symlink()
            or not root.resolve(strict=True).is_relative_to(worklog.resolve(strict=True))):
        raise ValueError('issue attempt is missing or unsafe')
    directory = root / 'resolution-candidates'
    if directory.exists() and (directory.is_symlink() or not directory.is_dir()):
        raise ValueError('unsafe candidate directory')
    directory.mkdir(mode=0o700, exist_ok=True)
    return directory


@lru_cache(maxsize=1)
def _proposal_validator() -> Draft202012Validator:
    schema = json.loads(files('ai_evo_skills').joinpath('outcome-resolution-proposal.schema.json').read_text())
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def _evidence(worklog: Path, issue: int, attempt: str, paths: list[str]) -> list[dict[str, str]]:
    root = worklog / f'issue-{issue}' / attempt
    recorded = []
    for name in paths:
        path = Path(name)
        if path.is_absolute() or '..' in path.parts or path == Path('.'):
            raise ValueError('evidence path must be relative to the issue attempt')
        target = root / path
        if target.resolve(strict=True).is_relative_to(root.resolve(strict=True)) is False:
            raise ValueError('evidence path leaves the issue attempt')
        _, digest = _read(target)
        recorded.append({'path': name, 'sha256': digest})
    return recorded


def propose(worklog: Path, issue: int, attempt: str, source: Path, proposal: dict[str, Any]) -> dict[str, Any]:
    evidence = verified_outcome(worklog, issue, attempt, source)
    if evidence['resolution']['mapping'] not in {'unmapped', 'fallback'}:
        raise ValueError('source outcome already has a specific catalog mapping')
    if not isinstance(proposal, dict):
        raise ValueError('invalid resolution proposal')
    error = next(_proposal_validator().iter_errors(proposal), None)
    if error is not None:
        raise ValueError('invalid resolution proposal: ' + error.message)
    if proposal['expected_status'] == evidence['resolution']['outcome_status']:
        raise ValueError('postcondition must change the outcome status')
    source_value = _output_value(source)
    if ('reason' in proposal['match'] or 'status' in proposal['match']
            or any(key not in source_value or type(source_value[key]) is not type(expected)
                   or source_value[key] != expected
                   for key, expected in proposal['match'].items())):
        raise ValueError('resolution match is not grounded in typed source fields')
    evidence_files = _evidence(worklog, issue, attempt, proposal['evidence'])
    body = {'schema_version': 1, 'issue': issue, 'attempt': attempt,
            'state': 'proposed', 'source': evidence, 'proposal': proposal,
            'evidence_files': evidence_files}
    identity = hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    body['id'] = identity
    destination = _candidate_dir(worklog, issue, attempt) / f'{identity}.json'
    if destination.exists():
        old, _ = _read(destination)
        if old != body:
            raise ValueError('candidate identity collision')
        return old
    with destination.open('x', encoding='utf-8') as stream:
        os.chmod(destination, 0o600)
        json.dump(body, stream, ensure_ascii=False, sort_keys=True)
        stream.write('\n')
    return body


def verify(worklog: Path, issue: int, attempt: str, candidate_id: str, after: Path,
           action_evidence: str) -> dict[str, Any]:
    if not ID.fullmatch(candidate_id):
        raise ValueError('invalid candidate id')
    directory = _candidate_dir(worklog, issue, attempt)
    candidate, candidate_digest = _read(directory / f'{candidate_id}.json')
    if (not isinstance(candidate, dict) or candidate.get('id') != candidate_id
            or candidate.get('issue') != issue or candidate.get('attempt') != attempt
            or candidate.get('state') != 'proposed'):
        raise ValueError('candidate does not match issue attempt')
    identity = hashlib.sha256(json.dumps({key: value for key, value in candidate.items() if key != 'id'},
                                     sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    if identity != candidate_id:
        raise ValueError('candidate contents changed')
    expected_evidence = _evidence(worklog, issue, attempt,
                                  [item['path'] for item in candidate['evidence_files']])
    if expected_evidence != candidate['evidence_files']:
        raise ValueError('proposal evidence changed')
    source = candidate['source']
    original = verified_outcome(worklog, issue, attempt, worklog / source['path'])
    if original != source:
        raise ValueError('source evidence changed')
    observed = verified_outcome(worklog, issue, attempt, after)
    if observed['path'] == source['path']:
        raise ValueError('postcondition must use a later result')
    if observed['resolution']['outcome_status'] != candidate['proposal']['expected_status']:
        raise ValueError('declared postcondition was not observed')
    performed = _evidence(worklog, issue, attempt, [action_evidence])[0]
    result = {'schema_version': 1, 'state': 'postcondition-observed', 'candidate_id': candidate_id,
              'candidate_sha256': candidate_digest, 'after': observed,
              'action_evidence': performed, 'review_required': True}
    destination = directory / f'{candidate_id}.verification.json'
    if destination.exists():
        old, _ = _read(destination)
        if old != result:
            raise ValueError('candidate already has another verification')
        return old
    with destination.open('x', encoding='utf-8') as stream:
        os.chmod(destination, 0o600)
        json.dump(result, stream, ensure_ascii=False, sort_keys=True)
        stream.write('\n')
    return result


def review_bundle(worklog: Path, issue: int, attempt: str, candidate_id: str) -> dict[str, Any]:
    """Export evidence and a draft rule; only catalog code review can activate it."""
    if not ID.fullmatch(candidate_id):
        raise ValueError('invalid candidate id')
    directory = _candidate_dir(worklog, issue, attempt)
    candidate, _ = _read(directory / f'{candidate_id}.json')
    recorded, _ = _read(directory / f'{candidate_id}.verification.json')
    if recorded.get('candidate_id') != candidate_id:
        raise ValueError('verification does not match candidate')
    fresh = verify(worklog, issue, attempt, candidate_id,
                   worklog / recorded['after']['path'],
                   recorded['action_evidence']['path'])
    if fresh != recorded:
        raise ValueError('verification evidence changed')
    proposed = candidate['proposal']
    rule = {'status': candidate['source']['resolution']['outcome_status'],
            'reason_code': proposed['reason_code'], 'next_actions': [proposed['action']]}
    if proposed['match']:
        rule['when'] = {'output': proposed['match']}
    validate_policy({'version': 1, 'rules': [rule]})
    return {'schema_version': 1, 'state': 'review-required',
            'candidate': candidate, 'verification': recorded,
            'draft_catalog_rule': rule, 'broad_match': not bool(proposed['match']),
            'active': False}


def latest_source(worklog: Path, issue: int, attempt: str) -> Path | None:
    """Find the newest replayable fallback/unmapped artifact in this issue attempt."""
    root = worklog / f'issue-{issue}' / attempt
    if not root.is_dir() or root.is_symlink():
        return None
    candidates = []
    for path in root.rglob('resolution.json'):
        if path.is_symlink() or not path.is_file():
            continue
        try:
            candidates.append((path.stat().st_mtime_ns, path.parent))
        except OSError:
            continue
        if len(candidates) > 1000:
            return None
    from .execution import ExecutionError
    for _, folder in sorted(candidates, reverse=True):
        try:
            receipt = verified_outcome(worklog, issue, attempt, folder)
        except (OSError, ValueError, KeyError, TypeError, ExecutionError):
            continue
        if receipt['resolution']['mapping'] == 'fallback':
            return folder
        if receipt['resolution']['mapping'] == 'unmapped':
            plan, _ = _read(folder / 'plan.json')
            schema = (plan.get('result', {}).get('schema') if (folder / 'complete.json').exists()
                      else plan.get('application', {}).get('output_contract', {}).get('schema'))
            if (isinstance(schema, dict) and receipt['resolution']['outcome_status']
                    in schema.get('x-ai-evo-stop-statuses', [])):
                return folder
            if not (folder / 'complete.json').exists():
                diagnostic, _ = _read(folder / 'diagnostic.json')
                if diagnostic.get('exit_code') == 3:
                    return folder
    return None
