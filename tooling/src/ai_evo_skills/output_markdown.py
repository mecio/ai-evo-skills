"""Deterministic JSON-to-Markdown templates; no evaluation or model calls."""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from .execution import ExecutionError
from .output_transformers import (OutputTransformer, get_transformer,
                                  escape, scalar, label, blocks, discord_markdown)

TOKENS = re.compile(r'\{\{(.*?)\}\}', re.S)
PATH = re.compile(r'(?:/(?:[^\s{}|~]|~[01])*)?\Z')
MISSING = object()


def lookup(value, path):
    if not PATH.fullmatch(path):
        raise ExecutionError('invalid Markdown JSON pointer: ' + path)
    for key in path.split('/')[1:] if path else []:
        key = key.replace('~1', '/').replace('~0', '~')
        if isinstance(value, dict):
            value = value.get(key, MISSING)
        elif isinstance(value, list) and re.fullmatch(r'0|[1-9][0-9]*', key) and int(key) < len(value):
            value = value[int(key)]
        else:
            return MISSING
    return value


def parse(template):
    root = []
    stack = [root]
    offset = 0
    for match in TOKENS.finditer(template):
        literal = template[offset:match.start()]
        if '{{' in literal or '}}' in literal:
            raise ExecutionError('invalid Markdown placeholder')
        stack[-1].append(('text', literal))
        token = match.group(1).strip()
        if token.startswith('#has '):
            path = token[5:].strip()
            if not PATH.fullmatch(path):
                raise ExecutionError('invalid Markdown condition pointer')
            children = []
            stack[-1].append(('has', path, children))
            stack.append(children)
        elif token == '/has':
            if len(stack) == 1:
                raise ExecutionError('unmatched Markdown /has')
            stack.pop()
        else:
            parts = token.split(' ', 1)
            kind = parts[0] if parts[0] in ('list', 'fields', 'table', 'markdown') else 'value'
            argument = (parts[1].strip() if len(parts) == 2 else '') if kind != 'value' else token
            columns = []
            if kind == 'table':
                fields = [part.strip() for part in argument.split('|')]
                argument = fields[0]
                for field in fields[1:]:
                    title, sep, path = field.partition('=')
                    if not sep or not title.strip() or not PATH.fullmatch(path.strip()):
                        raise ExecutionError('table columns require Label=/pointer')
                    columns.append((title.strip(), path.strip()))
                if not columns:
                    raise ExecutionError('Markdown table requires explicit columns')
            if not PATH.fullmatch(argument):
                raise ExecutionError('invalid Markdown placeholder: ' + token)
            stack[-1].append((kind, argument, columns))
        offset = match.end()
    tail = template[offset:]
    if '{{' in tail or '}}' in tail or len(stack) != 1:
        raise ExecutionError('unclosed Markdown placeholder or section')
    root.append(('text', tail))
    return root


def render(template, value, *, format="markdown", transformer: OutputTransformer | None = None):
    """Resolve the template and delegate presentation to a reusable transformer."""
    selected = transformer if transformer is not None else get_transformer(format)

    def emit(nodes):
        result = []
        for node in nodes:
            kind, argument = node[:2]
            if kind == 'text':
                result.append(argument)
                continue
            item = lookup(value, argument)
            if kind == 'has':
                if item is not MISSING and item is not None:
                    result.append(emit(node[2]))
                continue
            if item is MISSING:
                raise ExecutionError('missing Markdown JSON pointer: ' + argument)
            if kind == 'table':
                if not isinstance(item, list):
                    raise ExecutionError('table placeholder requires an array')
                columns = node[2]
                rows = []
                for entry in item:
                    row = [lookup(entry, path) for _, path in columns]
                    rows.append([None if field is MISSING else field for field in row])
                result.append(selected.table([title for title, _ in columns], rows))
            elif kind == 'markdown':
                result.append(selected.markdown(item))
            elif kind == 'list':
                result.append(selected.list(item))
            elif kind == 'fields':
                result.append(selected.fields(item))
            else:
                result.append(selected.value(item))
        return ''.join(result)
    return emit(parse(template))


def main(argv=None):
    parser = argparse.ArgumentParser(description='Validate JSON and render a Markdown template without AI.')
    parser.add_argument('--json', type=Path, required=True, help='JSON input file')
    parser.add_argument('--schema', type=Path, required=True, help='JSON Schema file')
    parser.add_argument('--template', type=Path, required=True, help='Markdown template file')
    parser.add_argument('--format', choices=('markdown', 'discord'), default='markdown')
    args = parser.parse_args(argv)
    from .recipe_output import strict_json, schema_check
    from jsonschema import Draft202012Validator
    try:
        value = strict_json(args.json.read_text(encoding='utf-8'))
        schema = strict_json(args.schema.read_text(encoding='utf-8'))
        schema_check(schema)
        errors = list(Draft202012Validator(schema).iter_errors(value))
        if errors:
            raise ExecutionError('invalid output JSON: ' + errors[0].message)
        rendered = render(args.template.read_text(encoding='utf-8'), value, format=args.format)
    except (OSError, ValueError, ExecutionError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    sys.stdout.write(rendered)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
