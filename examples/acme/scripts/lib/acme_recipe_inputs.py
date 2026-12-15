"""Read recipe input metadata from its single declared source (no YAML dependency)."""
from pathlib import Path
import json
import re


def recipe_input_schema(path: Path):
    text = path.read_text(encoding='utf-8')
    matches = re.findall(r'^input-schema:\s*([^\n]+)$', text, re.M)
    if not matches:
        return None
    if len(matches) != 1 or re.search(r'^inputs:', text, re.M):
        raise ValueError('recipe must declare one input source')
    relative = Path(matches[0].split(' #', 1)[0].strip().strip('"\''))
    if not relative.parts or relative.is_absolute() or '..' in relative.parts or relative.parts[0] != 'references':
        raise ValueError('input-schema must be under references/')
    target = path.parent
    for part in relative.parts:
        target = target / part
        if target.is_symlink():
            raise ValueError('symlink input schema is forbidden')
    if target.stat().st_size > 1024 * 1024:
        raise ValueError('oversized input schema')
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result: raise ValueError('duplicate schema key: ' + key)
            result[key] = value
        return result
    schema = json.loads(target.read_text(encoding='utf-8'), object_pairs_hook=pairs)
    if not isinstance(schema, dict) or schema.get('type') != 'object' or not isinstance(schema.get('properties'), dict):
        raise ValueError('invalid recipe input schema')
    return schema


def recipe_inputs(path: Path):
    schema = recipe_input_schema(path)
    if schema is None:
        # Legacy readers retain support for inline YAML.
        import yaml
        return yaml.safe_load(path.read_text(encoding='utf-8'))['inputs']
    result = {}
    for key, prop in schema['properties'].items():
        value = {'description': prop['description']}
        if key in schema.get('required', []):
            value['required'] = True
        else:
            default = prop['default']
            raw = (isinstance(default, str) and
                   (prop.get('x-ai-evo-codec') != 'json' or (default == '' and prop.get('x-ai-evo-allow-empty'))))
            value['default'] = default if raw else json.dumps(default, ensure_ascii=False, separators=(',', ':'))
        result[key] = value
    return result


def recipe_input_names(path: Path):
    schema = recipe_input_schema(path)
    if schema is not None:
        return set(schema['properties'])
    # The report only needs names; preserve its dependency-free legacy reader.
    names = set()
    inside = False
    for line in path.read_text(encoding='utf-8').splitlines():
        if line == 'inputs:':
            inside = True
            continue
        if inside and line and not line.startswith(' '):
            break
        if inside:
            match = re.fullmatch(r'  ([a-z][a-z0-9_]*):.*', line)
            if match: names.add(match.group(1))
    if not names:
        raise ValueError('recipe has no readable inputs')
    return names


def command_inputs(path: Path):
    """Metadata for external command schemas, with legacy inline compatibility."""
    import yaml
    match = re.search(r'```yaml ai-evo-interface\n(.*?)\n```', path.read_text(encoding='utf-8'), re.S)
    if not match:
        raise ValueError('missing command interface')
    interface = yaml.safe_load(match.group(1))
    if 'inputs' in interface:
        if 'input-schema' in interface and 'script-execution' not in interface:
            raise ValueError('command must declare one input source')
        return interface['inputs']
    return recipe_inputs(path)
