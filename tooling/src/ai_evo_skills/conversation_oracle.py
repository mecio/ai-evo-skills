"""Project-configured, read-only next-step resolution for supervisor outcomes."""
from __future__ import annotations

import json
import re
from functools import lru_cache
from importlib.resources import files
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, ValidationError
import yaml

from .conversation_models import ConversationError
from .yaml_loading import load_strict_yaml


@lru_cache(maxsize=1)
def _schema() -> dict[str, Any]:
    schema = json.loads(files('ai_evo_skills').joinpath('next-step-oracle.schema.json').read_text())
    Draft202012Validator.check_schema(schema)
    return schema


def _validate(kind: str, value: Any) -> None:
    schema = _schema()
    try:
        Draft202012Validator({'$ref': f'#/$defs/{kind}', '$defs': schema['$defs']}).validate(value)
    except ValidationError as exc:
        raise ConversationError(f'invalid next-step oracle {kind}: {exc.message}') from exc


def validate_output(value: Any) -> None:
    _validate('output', value)


def validate_transition(value: Any, snapshot: dict[str, Any]) -> None:
    _validate('transition', value)
    report = snapshot.get('report')
    if (value['snapshot_id'] != snapshot.get('snapshot_id')
            or not isinstance(report, dict)
            or value['report_status'] != report.get('status')
            or any(recipe not in value['candidates'] for recipe in value['allowed_recipes'])
            or (value['mapping'] == 'unmapped' and value['allowed_recipes'])):
        raise ConversationError('oracle transition does not match the reviewed snapshot')


def validate_transition_proposal(value: Any, route: dict[str, Any],
                                 snapshot: dict[str, Any]) -> None:
    _validate('transition_proposal', value)
    evidence = snapshot.get('evidence')
    known = {item.get('id') for item in evidence if isinstance(item, dict)} if isinstance(evidence, list) else set()
    if (value['snapshot_id'] != route['snapshot_id']
            or (value['recipe'] is not None and value['recipe'] not in route['candidates'])
            or any(item not in known for item in value['evidence_ids'])):
        raise ConversationError('oracle AI proposal is not grounded in the reviewed snapshot')


def load_policy(project: Path) -> dict[str, Any] | None:
    """Resolve an optional project mapping; reject a malformed configured policy."""
    index = project / '.ai-evo-prj/skills/config/conversations.yaml'
    if not index.is_file():
        return None
    if index.is_symlink() or index.stat().st_size > 64 * 1024:
        raise ConversationError('invalid project conversation mapping for next-step oracle')
    try:
        mapping = load_strict_yaml(index.read_text(encoding='utf-8'))
    except (OSError, UnicodeError, ValueError, yaml.YAMLError) as exc:
        raise ConversationError('cannot read project conversation mapping for next-step oracle') from exc
    handoffs = mapping.get('handoffs') if isinstance(mapping, dict) else None
    entry = handoffs.get('next_step_oracle') if isinstance(handoffs, dict) else None
    if entry is None:
        return None
    if (not isinstance(entry, dict) or set(entry) != {'kind', 'path', 'protocol'}
            or entry['kind'] != 'json-policy' or type(entry['protocol']) is not int
            or entry['protocol'] != 1 or not isinstance(entry['path'], str)
            or not re.fullmatch(r'skills/config/[A-Za-z0-9_.-]+\.json', entry['path'])):
        raise ConversationError('invalid next-step oracle mapping')
    path = project / '.ai-evo-prj' / entry['path']
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 64 * 1024:
        raise ConversationError('missing or unsafe next-step oracle policy')
    try:
        policy = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, UnicodeError, ValueError) as exc:
        raise ConversationError('invalid next-step oracle policy JSON') from exc
    _validate('policy', policy)
    return policy


def consult(project: Path, request: dict[str, Any]) -> dict[str, Any] | None:
    """Resolve navigation only. No command, confirmation, or effect is executed."""
    policy = load_policy(project)
    if policy is None:
        return None
    _validate('input', request)
    status = request['status']
    facts = request['facts']
    declared = request['declared_next_actions']
    # Specific, typed facts outrank a catalog suggestion. A generic rule does not.
    specific = next((rule for rule in policy['rules'] if rule['status'] == status
                     and rule.get('when') and all(facts.get(key) == value
                     for key, value in rule['when'].items())), None)
    if specific is not None:
        source, code, actions = 'rule', specific['reason_code'], specific['next_actions']
    elif declared:
        if any(action not in policy['allowed_declared_actions'] for action in declared):
            raise ConversationError('next-step oracle rejected catalog-declared action')
        source, code, actions = 'declared', 'catalog_declared_next_step', declared
    else:
        rule = next((item for item in policy['rules'] if item['status'] == status
                     and not item.get('when')), None)
        if rule is None:
            source, code, actions = 'unmapped', 'unmapped_outcome', []
        else:
            source, code, actions = 'rule', rule['reason_code'], rule['next_actions']
    response = {'schema_version': 1, 'status': status, 'source': source,
                'reason_code': code, 'next_actions': actions}
    _validate('output', response)
    return response
