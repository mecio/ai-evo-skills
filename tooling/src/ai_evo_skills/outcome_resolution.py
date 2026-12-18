"""Resolve catalog-declared outcome codes and safe navigation from validated JSON."""
from __future__ import annotations

import json
from functools import lru_cache
from importlib.resources import files
from typing import Any

from jsonschema import Draft202012Validator


ACTIONS = frozenset({'status', 'plan_info', 'revise_plan', 'run_menu',
                     'sync_base', 'resume', 'investigate_error'})


@lru_cache(maxsize=1)
def _validator() -> Draft202012Validator:
    schema = json.loads(files('ai_evo_skills').joinpath('outcome-resolution.schema.json').read_text())
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def validate_policy(policy: Any) -> None:
    if not isinstance(policy, dict) or set(policy) != {'version', 'rules'} or policy['version'] != 1:
        raise ValueError('invalid outcome resolution policy')
    rules = policy['rules']
    if not isinstance(rules, list) or not rules:
        raise ValueError('outcome resolution policy requires rules')
    for rule in rules:
        if (not isinstance(rule, dict) or set(rule) - {'status', 'reason_code', 'next_actions', 'when', 'fallback'}
                or set(rule) & {'status', 'reason_code', 'next_actions'} != {'status', 'reason_code', 'next_actions'}
                or ('fallback' in rule and type(rule['fallback']) is not bool)
                or not isinstance(rule['status'], str) or not rule['status']
                or not isinstance(rule['reason_code'], str)
                or not 1 <= len(rule['reason_code']) <= 96
                or not rule['reason_code'][0].isalpha()
                or any(ch not in 'abcdefghijklmnopqrstuvwxyz0123456789_' for ch in rule['reason_code'])
                or not isinstance(rule['next_actions'], list)
                or len(rule['next_actions']) > 3
                or any(not isinstance(action, str) or action not in ACTIONS for action in rule['next_actions'])
                or len(set(rule['next_actions'])) != len(rule['next_actions'])):
            raise ValueError('invalid outcome resolution rule')
        when = rule.get('when', {})
        if (not isinstance(when, dict) or set(when) - {'output', 'context'}
                or any(not isinstance(fields, dict) or any(not isinstance(key, str)
                    or not key or not isinstance(value, (str, int, bool, type(None)))
                    for key, value in fields.items()) for fields in when.values())):
            raise ValueError('invalid outcome resolution condition')


def resolve(schema: dict[str, Any], value: Any, *, context: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Use only typed fields. The human-facing reason is never a rule predicate."""
    policy = schema.get('x-ai-evo-resolution')
    if policy is None:
        return None
    validate_policy(policy)
    if not isinstance(value, dict) or not isinstance(value.get('status'), str):
        return None
    context = context or {}
    for rule in policy['rules']:
        if rule['status'] != value['status']:
            continue
        when = rule.get('when', {})
        if any(source.get(key) != expected for group, source in (
                ('output', value), ('context', context))
                for key, expected in when.get(group, {}).items()):
            continue
        result = {'schema_version': 1, 'mapping': 'fallback' if rule.get('fallback') else 'mapped',
                  'outcome_status': value['status'],
                  'reason_code': rule['reason_code'],
                  'next_actions': rule['next_actions']}
        _validator().validate(result)
        return result
    result = {'schema_version': 1, 'mapping': 'unmapped',
              'outcome_status': value['status'],
              'reason_code': 'unmapped_outcome', 'next_actions': []}
    _validator().validate(result)
    return result
