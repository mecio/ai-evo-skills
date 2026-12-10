"""Present a verified, completed direct command without changing its machine result."""
from pathlib import Path

from .execution import ExecutionError, validate_plan
from .output_contract import decode_contract, strict_json
from .recipe_output import present


def command_presentations(directory: Path, *, format='discord') -> list[str]:
    step = directory / 'step-001'
    if directory.is_symlink() or step.is_symlink():
        return []
    paths = [directory / 'plan.json', directory / 'result.json',
             step / 'diagnostic.json', step / 'native.stdout']
    try:
        if any(path.is_symlink() or not path.is_file() or path.stat().st_size > 4 * 1024 * 1024 for path in paths):
            return []
        plan, result, diagnostic = [strict_json(path.read_text(encoding='utf-8')) for path in paths[:3]]
        validate_plan(plan)
        contract = plan['application'].get('output_contract', {})
        if ('script_execution' not in plan['application'] or 'script_output' not in contract
                or result.get('kind') != 'cmd' or result.get('name') != plan.get('command')
                or diagnostic.get('native_exit_code') != 0 or diagnostic.get('exit_code') != 0):
            return []
        value = decode_contract(paths[3].read_bytes(), contract)
        if strict_json(result['output']) != value:
            return []
        text = present(contract['script_output'], value, format=format)
        return [text.strip()] if text and text.strip() else []
    except (OSError, ValueError, KeyError, TypeError, ExecutionError):
        return []
