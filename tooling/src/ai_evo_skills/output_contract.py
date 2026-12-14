"""Snapshot and enforce a command's structured result at the execution boundary."""
from __future__ import annotations

import json
import re
from pathlib import Path
import shutil
import sys
import tempfile

from jsonschema import Draft202012Validator, FormatChecker
from jsonschema.exceptions import SchemaError

from .execution import ExecutionError, ExecutionTimeout, run_delegated


def strict_json(text):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError(f"duplicate JSON key: {key}")
            result[key] = value
        return result

    def constant(value):
        raise ValueError(f"invalid JSON constant: {value}")

    return json.loads(text, object_pairs_hook=pairs, parse_constant=constant)


def check_schema(schema):
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:
        raise ExecutionError(f"invalid output schema: {exc.message}") from exc
    if (not isinstance(schema, dict) or schema.get("type") not in ("object", "array", "string")
            or (schema.get("type") == "string" and schema.get("x-ai-evo-output-format") != "text")
            or (schema.get("type") != "string" and "x-ai-evo-output-format" in schema)):
        raise ExecutionError("output schema must describe an object or array, or an explicitly declared text string")
    stops = schema.get('x-ai-evo-stop-statuses', [])
    if (not isinstance(stops, list) or any(not isinstance(status, str) or not status for status in stops)
            or len(set(stops)) != len(stops)):
        raise ExecutionError('x-ai-evo-stop-statuses must be a list of unique status strings')

    def visit(node):
        if isinstance(node, dict):
            if "$ref" in node:
                ref = node["$ref"]
                if ref != "#" and not ref.startswith("#/"):
                    raise ExecutionError("output schema supports only local JSON-pointer references")
                target = schema
                try:
                    for part in ref[2:].split("/") if ref != "#" else []:
                        key = part.replace("~1", "/").replace("~0", "~")
                        target = target[int(key)] if isinstance(target, list) else target[key]
                except (KeyError, TypeError, ValueError, IndexError):
                    raise ExecutionError(f"unresolved output schema reference: {ref}") from None
            for value in node.values():
                visit(value)
        elif isinstance(node, list):
            for value in node:
                visit(value)
    visit(schema)


def load_output_schema(skill_path, relative):
    if not isinstance(relative, str) or not relative.startswith("references/"):
        raise ExecutionError("output-schema must name a JSON file under references/")
    root = skill_path.parent.resolve()
    path = root / relative
    if not path.resolve().is_relative_to(root / "references") or path.is_symlink():
        raise ExecutionError("output-schema must stay inside the skill references directory")
    try:
        schema = strict_json(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ExecutionError(f"cannot load output-schema {relative}: {exc}") from exc
    check_schema(schema)
    return schema


def decode_result(raw, schema):
    text = raw.decode("utf-8")
    if schema.get('x-ai-evo-output-format') == 'text':
        error = next(Draft202012Validator(schema, format_checker=FormatChecker()).iter_errors(text), None)
        if error: raise ValueError('text output schema violation: ' + error.message)
        return text
    try:
        value = strict_json(text)
    except ValueError:
        # Accept one explicitly delimited JSON block, never guess boundaries
        # from the first/last brace or choose among multiple candidates.
        fences = list(re.finditer(r"(?m)^ {0,3}(`{3,}|~{3,})([^\r\n]*)\r?$", text))
        if len(fences) != 2:
            raise ValueError("expected a single JSON object/array or exactly one fenced JSON block") from None
        start, end = fences
        if (start[1] != end[1] or start[2].strip().lower() not in ("", "json")
                or end[2].strip()):
            raise ValueError("invalid JSON fence: expected matching delimiters and a json or empty language label")
        surrounding = text[:start.start()] + text[end.end():]
        # Brackets in Markdown links are prose, not JSON candidates. Use the
        # JSON parser to detect additional objects/arrays, independent of schema.
        decoder = json.JSONDecoder()
        for match in re.finditer(r"[\[{]", surrounding):
            try:
                candidate, _ = decoder.raw_decode(surrounding, match.start())
            except ValueError:
                continue
            if isinstance(candidate, (dict, list)):
                raise ValueError("ambiguous output: multiple JSON candidates")
        value = strict_json(text[start.end():end.start()])
    error = next(Draft202012Validator(schema, format_checker=FormatChecker()).iter_errors(value), None)
    if error:
        path = "/" + "/".join(str(part).replace("~", "~0").replace("/", "~1") for part in error.absolute_path)
        raise ValueError(f"output schema violation at {path}: {error.message}")
    return value


def decode_contract(raw, contract):
    if 'script_output' not in contract:
        value = decode_result(raw, contract['schema'])
        if 'presentation' in contract:
            from .recipe_output import compile_output
            def resolve(reference):
                if reference != '${{ steps.command.output }}':
                    raise ExecutionError('unknown command output reference')
                return value
            value = compile_output(contract['presentation'], resolve)
        return value
    from .recipe_output import compile_output
    value = strict_json(raw.decode('utf-8'))
    def resolve(reference):
        if reference != '${{ steps.script.output }}':
            raise ExecutionError('unknown script output reference')
        return value
    compiled = compile_output(contract['script_output'], resolve)
    return decode_result(json.dumps(compiled, ensure_ascii=False, allow_nan=False).encode(), contract['schema'])


def recover_failed_delivery(artifacts_dir, schema, *, contract=None):
    """Revalidate native output after a successful command lost its result pipe."""
    artifacts = Path(artifacts_dir)
    diagnostic_path = artifacts / "diagnostic.json"
    output_path = artifacts / "native.stdout"
    if artifacts.is_symlink() or diagnostic_path.is_symlink() or output_path.is_symlink():
        raise ExecutionError("unsafe output recovery artifacts")
    try:
        if diagnostic_path.stat().st_size > 64 * 1024 or output_path.stat().st_size > 512 * 1024:
            raise ExecutionError("output recovery artifacts exceed size limits")
        diagnostic = strict_json(diagnostic_path.read_text(encoding="utf-8"))
        if (not isinstance(diagnostic, dict) or diagnostic.get("code") != "output-delivery-failed"
                or diagnostic.get("native_exit_code") != 0 or diagnostic.get("exit_code") != 1):
            raise ExecutionError("output recovery requires a completed native command and failed delivery")
        value = decode_contract(output_path.read_bytes(), contract or {"schema": schema})
    except (OSError, UnicodeError, ValueError) as exc:
        raise ExecutionError(f"cannot recover delivered output: {exc}") from exc
    if isinstance(value, dict) and value.get("status") in schema.get("x-ai-evo-stop-statuses", []):
        raise ExecutionError("paused command output cannot be recovered as success")
    return value


def execute_structured(argv, *, contract, artifacts_dir=None, **kwargs):
    # A fresh directory per attempt prevents accidental loss of previous evidence.
    if artifacts_dir:
        artifacts = Path(artifacts_dir).absolute()
        artifacts.mkdir(parents=True, exist_ok=False)
    else:
        artifacts = Path(tempfile.mkdtemp(prefix="ai-evo-execution-"))
    print(f"execution artifacts: {artifacts}", file=sys.stderr, flush=True)
    native_status = None
    status = 1
    diagnostic = {}
    payload = None
    with (artifacts / "native.stdout").open("wb") as out, (artifacts / "native.stderr").open("wb") as err:
        try:
            native_status = run_delegated(argv, stdout=out, stderr=err, **kwargs)
            status = native_status
            if native_status:
                diagnostic = {"code": "native-execution-failed", "message": f"native CLI exited with {native_status}"}
            else:
                value = decode_contract((artifacts / "native.stdout").read_bytes(), contract)
                if 'script_output' in contract or 'presentation' in contract:
                    from .recipe_output import present
                    for format, name in [('markdown', 'output.md'), ('discord', 'output.discord.md')]:
                        rendered = present(contract.get('script_output') or contract['presentation'], value, format=format)
                        if rendered is not None:
                            (artifacts / name).write_text(rendered, encoding='utf-8')
                # Finish serialization before emitting any bytes or success.
                payload = (json.dumps(value, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
                (artifacts / 'output.json').write_bytes(payload)
                if contract['schema'].get('x-ai-evo-output-format') == 'text':
                    payload = value.encode('utf-8')
                stops = contract['schema'].get('x-ai-evo-stop-statuses', [])
                if isinstance(value, dict) and value.get('status') in stops:
                    status = 3
                    diagnostic = {'code': 'command-paused', 'message': value.get('reason', 'decision required')}
                    (artifacts / 'pause.json').write_bytes(payload)
        except ExecutionTimeout as exc:
            status = 124
            diagnostic = {"code": "execution-timeout", "message": str(exc)}
        except (ExecutionError, ValueError, OSError) as exc:
            status = 1
            diagnostic = {"code": "invalid-output" if native_status == 0 else "execution-failed", "message": str(exc)}
    try:
        with (artifacts / "native.stderr").open("rb") as source:
            shutil.copyfileobj(source, sys.stderr.buffer)
        sys.stderr.buffer.flush()
        if status:
            # Failed extraction must not replace the original evidence.
            with (artifacts / "native.stdout").open("rb") as source:
                shutil.copyfileobj(source, sys.stdout.buffer)
        else:
            sys.stdout.buffer.write(payload)
        sys.stdout.buffer.flush()
    except OSError as exc:
        if status == 0:
            status = 1
            diagnostic = {"code": "output-delivery-failed", "message": str(exc)}
        else:
            diagnostic["delivery_error"] = str(exc)
    # Record success only after serialization, writing and flushing succeeded.
    diagnostic.update(native_exit_code=native_status, exit_code=status)
    (artifacts / "diagnostic.json").write_text(json.dumps(diagnostic, ensure_ascii=True, indent=2) + "\n", encoding="utf-8")
    if status:
        try:
            print(f"error: {diagnostic['code']}: {diagnostic['message']} (native exit {native_status})", file=sys.stderr, flush=True)
        except OSError:
            pass  # The durable diagnostic remains available if stderr is closed.
    return status


def load_command_presentation(skill_path, interface):
    """Load optional command templates, independently of the executor."""
    from .command_execution import resolve_execution
    interface, _ = resolve_execution(skill_path, interface)
    keys = {'output-template', 'output-markdown'}
    if not keys & interface.keys():
        return None
    if not keys <= interface.keys() or 'output-schema' not in interface:
        raise ExecutionError('command presentation requires output-schema, output-template and output-markdown')
    if 'script-execution' in interface:
        raise ExecutionError('direct scripts declare output templates in execution.json only')
    for key in (*keys, 'output-schema'):
        if not isinstance(interface[key], str) or not interface[key].startswith('references/'):
            raise ExecutionError('command output files must be under references/')
    from .recipe_output import load_contract
    return load_contract(skill_path.parent, {'template':interface['output-template'],
        'schema':interface['output-schema'], 'presentations':{'markdown':interface['output-markdown']}}, {}, {'command'})


def format_command_output(contract, raw, *, format='markdown'):
    """Validate and compile before rendering; text wire protocols stay unchanged."""
    value = decode_contract(raw, contract)
    if format == 'json':
        return json.dumps(value, ensure_ascii=False, allow_nan=False) + '\n'
    if format == 'wire':
        return value if contract['schema'].get('x-ai-evo-output-format') == 'text' else json.dumps(value, ensure_ascii=False, allow_nan=False) + '\n'
    from .recipe_output import present
    presentation = contract.get('presentation') or contract.get('script_output')
    if presentation is None: raise ExecutionError('command has no presentation template')
    return present(presentation, value, format=format)


def main():
    import argparse
    parser = argparse.ArgumentParser(description='Validate and format one command result from its resolved plan')
    parser.add_argument('--plan', required=True, type=Path)
    parser.add_argument('--input', required=True, type=Path)
    parser.add_argument('--format', choices=['json','wire','markdown','discord'], default='markdown')
    args = parser.parse_args()
    try:
        plan = strict_json(args.plan.read_text(encoding='utf-8'))
        contract = plan['application']['output_contract']
        check_schema(contract['schema'])
        rendered = format_command_output(contract, args.input.read_bytes(), format=args.format)
        sys.stdout.write(rendered)
    except (ValueError, KeyError, OSError) as exc:
        parser.exit(1, 'error: ' + str(exc) + '\n')


if __name__ == '__main__':
    main()
