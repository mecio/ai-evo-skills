"""Typed recipe results and presentations, compiled without model execution."""
from __future__ import annotations
import json
import re
from pathlib import Path
from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from .execution import ExecutionError
from .output_markdown import parse as parse_markdown, render as render_markdown

def strict_json(text):
    def pairs(items):
        value = {}
        for key, item in items:
            if key in value: raise ValueError('duplicate JSON key: ' + key)
            value[key] = item
        return value
    def constant(value):
        raise ValueError('non-finite JSON number: ' + value)
    return json.loads(text, object_pairs_hook=pairs, parse_constant=constant)


TOKEN = re.compile(r'\$\{\{ (inputs\.[a-z][a-z0-9_]*|steps\.[a-z][a-z0-9_]*\.output) \}\}')
MD = re.compile(r'\{\{ (/[\w/~.-]*)? \}\}')


def schema_check(schema):
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:
        raise ExecutionError("invalid output schema: " + exc.message) from exc
    from .outcome_resolution import validate_policy
    if 'x-ai-evo-resolution' in schema:
        try:
            validate_policy(schema['x-ai-evo-resolution'])
        except ValueError as exc:
            raise ExecutionError(f'invalid outcome resolution policy: {exc}') from exc
    def walk(v):
        if isinstance(v, dict):
            for k, x in v.items():
                if k in ('$ref', '$dynamicRef') and (not isinstance(x, str) or not x.startswith('#')):
                    raise ExecutionError('output schema references must be local fragments')
                walk(x)
        elif isinstance(v, list):
            for x in v: walk(x)
    walk(schema)


def load_contract(directory, spec, inputs, steps):
    def read(name):
        path = Path(name)
        if path.is_absolute() or '..' in path.parts:
            raise ExecutionError('output files must be inside the recipe directory')
        current = directory
        for part in path.parts:
            current = current / part
            if current.is_symlink(): raise ExecutionError('symlink output file is forbidden')
        if not current.is_file() or current.stat().st_size > 1024 * 1024:
            raise ExecutionError('missing or oversized output file: ' + str(current))
        return current.read_text(encoding='utf-8')
    try:
        template = strict_json(read(spec['template']))
        schema = strict_json(read(spec['schema']))
        schema_check(schema)
        markdown = read(spec['presentations']['markdown']) if spec.get('presentations') else None
        def check(v):
            if isinstance(v, dict):
                if '$value' in v:
                    if set(v) - {'$value', 'decode', 'pointer'} or not isinstance(v['$value'], str) or not TOKEN.fullmatch(v['$value']):
                        raise ExecutionError('invalid output template reference')
                    ref = TOKEN.fullmatch(v['$value']).group(1).split('.')
                    if ref[1] not in (inputs if ref[0] == 'inputs' else steps):
                        raise ExecutionError('unknown output template reference: ' + v['$value'])
                    if v.get('decode', 'raw') not in ('raw', 'json'):
                        raise ExecutionError('invalid output decoding')
                    if 'pointer' in v and (not isinstance(v['pointer'], str) or not v['pointer'].startswith('/')):
                        raise ExecutionError('output pointer must be a JSON pointer')
                else:
                    for x in v.values(): check(x)
            elif isinstance(v, list):
                for x in v: check(x)
        check(template)
        if markdown is not None:
            parse_markdown(markdown)
        return {'template': template, 'schema': schema, 'markdown': markdown}
    except (ValueError, OSError, TypeError, KeyError) as exc:
        raise ExecutionError('invalid recipe output contract: ' + str(exc)) from exc


def bind_contract(contract, resolve):
    def bind(v):
        if isinstance(v, dict):
            if '$value' in v:
                return {**v, '$value': resolve(v['$value'])}
            return {k: bind(x) for k, x in v.items()}
        if isinstance(v, list): return [bind(x) for x in v]
        return v
    return {'type': 'ai-evo-compiled-output', **contract, 'template': bind(contract['template'])}


def validate_bound_contract(contract):
    schema_check(contract['schema'])
    markdown = contract.get('markdown')
    if markdown is not None:
        parse_markdown(markdown)
    def walk(v):
        if isinstance(v, dict):
            if '$value' in v:
                if set(v) - {'$value', 'decode', 'pointer'} or v.get('decode', 'raw') not in ('raw', 'json'):
                    raise ExecutionError('invalid bound output reference')
                path = v.get('pointer', '')
                if not isinstance(path, str) or (path and not path.startswith('/')) or re.search(r'~(?![01])', path):
                    raise ExecutionError('invalid output JSON pointer')
            else:
                for x in v.values(): walk(x)
        elif isinstance(v, list):
            for x in v: walk(x)
    walk(contract['template'])


def references(contract):
    def walk(v):
        if isinstance(v, dict):
            if '$value' in v:
                yield v['$value']
            else:
                for x in v.values(): yield from walk(x)
        elif isinstance(v, list):
            for x in v: yield from walk(x)
    return walk(contract['template'])


def pointer(value, path):
    for key in path.split('/')[1:] if path else []:
        key = key.replace('~1', '/').replace('~0', '~')
        try:
            if isinstance(value, list):
                if not re.fullmatch(r'0|[1-9][0-9]*', key): raise ValueError('invalid array index')
                value = value[int(key)]
            elif isinstance(value, dict): value = value[key]
            else: raise TypeError('pointer traverses a scalar')
        except (KeyError, IndexError, ValueError, TypeError) as exc:
            raise ExecutionError('missing output JSON pointer: ' + path) from exc
    return value


def compile_output(contract, resolve):
    def compile(v):
        if isinstance(v, dict):
            if '$value' in v:
                value = resolve(v['$value'])
                if v.get('decode') == 'json' and isinstance(value, str):
                    try: value = strict_json(value)
                    except ValueError as exc: raise ExecutionError('output reference is not valid JSON') from exc
                return pointer(value, v.get('pointer', ''))
            return {k: compile(x) for k, x in v.items()}
        if isinstance(v, list): return [compile(x) for x in v]
        return v
    schema_check(contract['schema'])
    value = compile(contract['template'])
    errors = list(Draft202012Validator(contract['schema']).iter_errors(value))
    if errors: raise ExecutionError('invalid compiled recipe output: ' + errors[0].message)
    return value


def present(contract, value, *, format="markdown"):
    return render_markdown(contract['markdown'], value, format=format) if contract.get('markdown') else None
