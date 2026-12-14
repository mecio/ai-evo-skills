"""Shared input schema loading, explicit decoding and wire-compatible metadata."""
from __future__ import annotations

import json
from pathlib import Path
import re
from jsonschema import Draft202012Validator, FormatChecker

from .execution import ExecutionError
from .recipe_output import schema_check, strict_json


def read_reference(skill_path, name):
    if not isinstance(name, str) or not name.startswith('references/'):
        raise ExecutionError('input contract files must be under references/')
    relative = Path(name)
    if '..' in relative.parts or relative.is_absolute():
        raise ExecutionError('input contract path escapes references/')
    path = skill_path.parent
    for part in relative.parts:
        path = path / part
        if path.is_symlink():
            raise ExecutionError('symlink input contract is forbidden')
    if not path.is_file() or path.stat().st_size > 1024 * 1024:
        raise ExecutionError('missing or oversized input contract: ' + str(path))
    try:
        return strict_json(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise ExecutionError(f'invalid input contract {path}: {exc}') from exc


def check_input_schema(schema):
    from .output_contract import check_schema
    schema_check(schema)
    if not isinstance(schema, dict) or schema.get('type') != 'object' or schema.get('additionalProperties') is not False:
        raise ExecutionError('input schema must describe an object and reject additional properties')
    check_schema(schema)


def wire_value(value, codec=None, *, allow_empty=False):
    if isinstance(value, str) and (codec != 'json' or (allow_empty and value == '')):
        return value
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':'))


def normalize_inputs(spec, values, *, partial=False):
    if not isinstance(values, dict):
        raise ExecutionError('inputs must be an object')
    schema = spec['input_schema']
    check_input_schema(schema)
    normalized = {}
    for key, raw in values.items():
        if not isinstance(raw, str) or '\0' in raw:
            raise ExecutionError('inputs must be strings without NUL')
        codec = spec['codecs'].get(key)
        definition = schema.get('properties', {}).get(key, {})
        try:
            if raw == '' and definition.get('x-ai-evo-allow-empty') is True:
                value = ''
            elif codec == 'integer':
                if not re.fullmatch(r'[0-9]+', raw):
                    raise ValueError('expected decimal integer')
                value = int(raw)
            elif codec == 'boolean':
                if raw not in ('true', 'false'):
                    raise ValueError('expected true or false')
                value = raw == 'true'
            elif codec == 'json':
                value = strict_json(raw)
            else:
                value = raw
        except ValueError as exc:
            raise ExecutionError(f'invalid input {key}: {exc}') from exc
        normalized[key] = value
    if partial:
        # Validate supplied fields before a resolver can run; cross-field constraints
        # are evaluated on the complete resolved input object afterwards.
        schema = {key: value for key, value in schema.items()
                  if key in ('$schema', '$defs', 'definitions', 'type', 'properties', 'additionalProperties')}
    error = next(Draft202012Validator(schema, format_checker=FormatChecker()).iter_errors(normalized), None)
    if error:
        raise ExecutionError('input schema violation at /' + '/'.join(map(str, error.absolute_path)) + ': ' + error.message)
    return normalized


def load_recipe_inputs(path, recipe):
    """Return legacy-compatible interface metadata plus the immutable contract."""
    if 'input-schema' not in recipe:
        return recipe.get('inputs', {}), None
    if 'inputs' in recipe:
        raise ExecutionError('declare either inputs or input-schema, never both')
    schema = read_reference(path, recipe['input-schema'])
    check_input_schema(schema)
    props = schema.get('properties')
    required = schema.get('required', [])
    if not isinstance(props, dict) or set(required) - set(props):
        raise ExecutionError('input schema requires declared properties')
    definitions, codecs = {}, {}
    for name, prop in props.items():
        if not re.fullmatch(r'[a-z][a-z0-9_]*', name) or not isinstance(prop, dict):
            raise ExecutionError('invalid input property')
        if not isinstance(prop.get('description'), str) or not prop['description'].strip():
            raise ExecutionError(f'input {name} requires a description')
        if (name in required) == ('default' in prop):
            raise ExecutionError(f'input {name} must be required or have a default, exclusively')
        codec = prop.get('x-ai-evo-codec')
        if codec is not None:
            if codec not in ('json', 'integer', 'boolean'):
                raise ExecutionError(f'invalid input codec for {name}')
            codecs[name] = codec
        if 'x-ai-evo-allow-empty' in prop and not isinstance(prop['x-ai-evo-allow-empty'], bool):
            raise ExecutionError('x-ai-evo-allow-empty must be boolean')
        info = {'description': prop['description']}
        if name in required:
            info['required'] = True
        else:
            info['default'] = wire_value(prop['default'], codec, allow_empty=prop.get('x-ai-evo-allow-empty', False))
        definitions[name] = info
    contract = {'input_schema': schema, 'codecs': codecs}
    normalize_inputs(contract, {key: info['default'] for key, info in definitions.items() if 'default' in info}, partial=True)
    return definitions, contract


def validate_checks(checks):
    for check in checks:
        normalize_inputs(check, check['with'])


def input_glossary(contract):
    """Help metadata is derived from the local schema, not the global glossary."""
    result = {}
    for key, prop in contract['input_schema']['properties'].items():
        definition = prop
        if 'anyOf' in prop:
            definition = prop['anyOf'][0]
        kind = prop.get('x-ai-evo-codec', definition.get('type', 'string'))
        if isinstance(kind, list): kind = '/'.join(kind)
        result[key] = {'type': kind}
        if 'enum' in definition:
            result[key]['choices'] = [str(value) for value in definition['enum']]
    return result


def load_command_inputs(path, interface):
    """New commands use one schema; legacy direct commands retain inline metadata."""
    if 'inputs' in interface and 'input-schema' in interface:
        if 'script-execution' not in interface:
            raise ExecutionError('declare either inputs or input-schema, never both')
        # Original direct-script format: execution.json owns codecs, inline inputs
        # own defaults, and the schema validates the fully resolved values.
        return interface['inputs'], None
    if not {'inputs', 'input-schema'} & interface.keys():
        raise ExecutionError('command requires inputs or input-schema')
    return load_recipe_inputs(path, interface)
