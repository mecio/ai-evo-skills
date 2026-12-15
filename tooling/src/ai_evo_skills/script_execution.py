"""Catalog-owned, capability-scoped script commands; never interpolate shell code."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

from .execution import ExecutionError
from .input_contract import read_reference, normalize_inputs
from .recipe_output import load_contract, schema_check, strict_json


def _load_execution(skill_path, interface):
    from .command_execution import resolve_execution
    interface, _ = resolve_execution(skill_path, interface)
    if 'script-execution' not in interface:
        return None
    if not {'input-schema', 'output-schema'} <= interface.keys():
        raise ExecutionError('script-execution requires input-schema and output-schema')
    from .input_contract import load_command_inputs
    inputs, input_contract = load_command_inputs(skill_path, interface)
    spec = read_reference(skill_path, interface['script-execution'])
    contract_schema = strict_json(Path(__file__).with_name('script-execution.schema.json').read_text())
    error = next(Draft202012Validator(contract_schema).iter_errors(spec), None)
    if error: raise ExecutionError('invalid script execution contract: ' + error.message)
    spec = {key:value for key,value in spec.items() if key != 'kind'}
    if input_contract is not None:
        if 'codecs' in spec and spec['codecs'] != input_contract['codecs']:
            raise ExecutionError('execution codecs conflict with the input schema')
        spec = {**spec, 'codecs': input_contract['codecs']}
    elif 'codecs' not in spec:
        raise ExecutionError('legacy script-execution requires codecs')
    required = {'capability', 'arguments', 'codecs', 'output-template', 'output-markdown'}
    if not isinstance(spec, dict) or not required <= spec.keys() or spec.keys() - required - {'stdin'}:
        raise ExecutionError('invalid script-execution contract keys')
    schema = read_reference(skill_path, interface['input-schema'])
    schema_check(schema)
    if input_contract is not None:
        # Execution receives the complete values after defaults are resolved.
        schema = {**schema, 'required': list(inputs)}
    if (not isinstance(schema, dict) or schema.get('type') != 'object' or schema.get('additionalProperties') is not False
            or set(schema.get('properties', {})) != set(inputs)
            or set(schema.get('required', [])) != set(inputs)):
        raise ExecutionError('input schema must require exactly the resolved interface inputs and reject extras')
    from .output_contract import check_schema
    check_schema(schema)
    if not isinstance(spec['codecs'], dict) or set(spec['codecs']) - set(inputs):
        raise ExecutionError('unknown script input codec')
    if any(codec not in ('json', 'integer', 'boolean') for codec in spec['codecs'].values()):
        raise ExecutionError('script input codecs are json, integer or boolean')
    if not isinstance(spec['arguments'], list):
        raise ExecutionError('script arguments must be a list')
    def source(name):
        if not isinstance(name, str) or name not in inputs:
            raise ExecutionError('unknown script input reference')
    for arg in spec['arguments']:
        if isinstance(arg, str):
            if '\0' in arg: raise ExecutionError('NUL script argument')
        elif isinstance(arg, dict) and set(arg) == {'context'} and arg['context'] in ('adapter', 'note_context'):
            pass
        elif isinstance(arg, dict) and set(arg) == {'flag', 'input'}:
            source(arg['input'])
            if spec['codecs'].get(arg['input']) != 'boolean': raise ExecutionError('flag inputs require a boolean codec')
        elif isinstance(arg, dict) and set(arg) == {'input'}:
            source(arg['input'])
        elif isinstance(arg, dict) and set(arg) == {'json'} and isinstance(arg['json'], dict):
            for name in arg['json'].values(): source(name)
        else:
            raise ExecutionError('arguments must be literal strings, input references or JSON field maps')
    if 'stdin' in spec: source(spec['stdin'])
    policy = interface['execution-policy']
    if (not isinstance(spec['capability'], str) or spec['capability'] not in policy.get('capabilities', [])
            or spec['capability'] in policy.get('deny-capabilities', [])):
        raise ExecutionError('script-execution requires an explicitly granted capability')
    output = load_contract(skill_path.parent, {
        'template': spec['output-template'], 'schema': interface['output-schema'],
        'presentations': {'markdown': spec['output-markdown']}}, {}, {'script'})
    if (output['schema'].get('x-ai-evo-output-format') == 'text'
            and output['template'] != {'$value': '${{ steps.script.output }}'}):
        raise ExecutionError('text script output requires an identity template without decoding')
    return {**spec, 'input_schema': schema, 'output': output}


def snapshot(context, skill):
    spec = skill.script_execution
    capability = context.capabilities.get(spec['capability'])
    if not capability or (not capability.get('arguments') and (spec['arguments'] or 'stdin' in spec)):
        raise ExecutionError('script arguments/stdin are not allowed by the project capability')
    if skill.execution_policy['workspace'] not in capability['workspaces']:
        raise ExecutionError('script capability does not allow this workspace policy')
    script = context.project / 'scripts' / capability['script']
    if not script.is_file() or not os.access(script, os.X_OK):
        raise ExecutionError('script capability is not executable: ' + str(script))
    return {**spec, 'script': str(script.resolve()), 'operation': capability['operation'],
            'sha256': hashlib.sha256(script.read_bytes()).hexdigest()}


def invocation(spec, values, *, context_values=None):
    values = normalize_inputs(spec, values)
    def encode(value):
        return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, allow_nan=False)
    args = [spec['script'], spec['operation']]
    for arg in spec['arguments']:
        if isinstance(arg, str): args.append(arg)
        elif 'flag' in arg:
            if values[arg['input']]: args.append(arg['flag'])
        elif 'input' in arg: args.append(encode(values[arg['input']]))
        elif 'context' in arg: args.append((context_values or {})[arg['context']])
        else: args.append(json.dumps({key: values[name] for key, name in arg['json'].items()}, ensure_ascii=False, allow_nan=False))
    return args, encode(values[spec['stdin']]) if 'stdin' in spec else None


def execute(context, step, *, timeout, artifacts_dir=None):
    """Recheck catalog identity and grants before any host-side effect."""
    from .output_contract import execute_structured
    app = step['application']
    skill = context.registry.get(step.get('uses') or step.get('command'))
    if skill is None or skill.script_execution is None or Path(step['skill_path']).resolve() != skill.path.resolve():
        raise ExecutionError('script command differs from current catalog')
    expected = snapshot(context, skill)
    if (app['script_execution'] != expected or app['execution_policy'] != skill.execution_policy
            or Path(app['working_directory']).resolve() != context.repo.resolve()
            or app['output_contract'] != {'format': 'text' if skill.output_schema.get('x-ai-evo-output-format') == 'text' else 'json-' + skill.output_schema['type'], 'schema': skill.output_schema,
                                        'script_output': expected['output']}):
        raise ExecutionError('script execution snapshot changed; replan before executing')
    profile = context.profiles.get(app['profile']['profile'])
    if profile is None:
        raise ExecutionError('unknown script execution profile')
    if skill.execution_policy['network'] == 'enabled' and profile['resources']['network'] == 'disabled':
        raise ExecutionError('script command network requirement is blocked by profile')
    argv, stdin = invocation(expected, step['with'], context_values={'adapter': app['executor'], 'note_context': step.get('activity', {}).get('note_context', step['with'].get('note_context', ''))})
    env = dict(os.environ)
    env.pop('AI_EVO_EXECUTION_SCOPE', None)
    env['AI_EVO_EXECUTION_HANDOFF'] = 'resolved'
    env['AI_EVO_ADAPTER'] = app['executor']
    if step.get('activity', {}).get('note_context'):
        env['AI_EVO_ACTIVITY_NOTE_CONTEXT'] = step['activity']['note_context']
    return execute_structured(argv, cwd=str(context.repo), env=env, prompt=stdin, timeout=timeout,
                              contract=app['output_contract'], artifacts_dir=artifacts_dir)


def load_execution(skill_path, interface):
    try:
        return _load_execution(skill_path, interface)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise ExecutionError(f'{skill_path}: invalid script execution contract: {exc}') from exc
