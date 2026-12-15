"""Resolve explicit AI/script execution without duplicating model or policy data."""
from pathlib import Path
from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from .execution import ExecutionError
from .input_contract import read_reference
from .recipe_output import strict_json


def resolve_execution(skill_path, interface):
    """Return a legacy-compatible interface and an optional execution descriptor.

    Old implicit AI commands and script-execution declarations retain their
    original behavior. Explicit declarations are validated against local schemas.
    """
    if 'execution' not in interface:
        return interface, None
    if 'script-execution' in interface:
        raise ExecutionError('declare either execution or script-execution, never both')
    definition = read_reference(skill_path, interface['execution'])
    directory = Path(__file__).parent
    schema = strict_json((directory/'command-execution.schema.json').read_text())
    script_schema = strict_json((directory/'script-execution.schema.json').read_text())
    registry = Registry().with_resource(script_schema['$id'], Resource.from_contents(script_schema))
    errors = list(Draft202012Validator(schema, registry=registry).iter_errors(definition))
    if errors:
        raise ExecutionError('invalid command execution definition: ' + errors[0].message)
    if not {'input-schema','output-schema'} <= interface.keys():
        raise ExecutionError('explicit execution requires input-schema and output-schema')
    if definition['kind'] == 'script':
        compatible = {key:value for key,value in interface.items() if key != 'execution'}
        compatible['script-execution'] = interface['execution']
        return compatible, {'kind':'script'}
    return interface, definition


def validate_host_binding(context, skill, definition=None):
    """Host handlers are fixed core entrypoints selected by validated catalog roles."""
    definition = definition if definition is not None else skill.execution_definition
    if not definition or definition.get('kind') != 'host':
        return
    handler = definition.get('handler')
    if handler not in {'save_worklog_output', 'supervisor_workflow'}:
        raise ExecutionError('unknown host command handler')
    if (context.skill_roles or {}).get(handler) != skill.name:
        raise ExecutionError('host command does not match its catalog skill role: ' + handler)
    if bool(skill.recipe_coordinator) != (handler == 'supervisor_workflow'):
        raise ExecutionError('host handler does not match coordinator metadata')
