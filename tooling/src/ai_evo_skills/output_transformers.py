"""Reusable presentation transformers, independent of templates, files and CLI."""
from __future__ import annotations

import re
from typing import Any, Protocol, Sequence
from .execution import ExecutionError

def escape(text):
    return re.sub(r'([\\`*_{}\[\]()<>#!|~])', r'\\\1', str(text)).replace('&', '&amp;')


def scalar(value):
    if value is None:
        return '—'
    if isinstance(value, bool):
        return 'Sì' if value else 'No'
    if isinstance(value, (dict, list)):
        raise ExecutionError('structured Markdown value requires list, fields or table')
    return escape(value)


def label(key):
    return escape(key.replace('_', ' ').capitalize())


def blocks(value, depth=0):
    """Readable fallback for open objects and heterogeneous evidence lists."""
    indent = '  ' * depth
    if isinstance(value, dict):
        if not value:
            return indent + 'Nessun dato.\n'
        lines = []
        for key, item in value.items():
            if isinstance(item, (dict, list)):
                lines.append(indent + '- **' + label(key) + '**:\n' + blocks(item, depth + 1))
            else:
                lines.append(indent + '- **' + label(key) + '**: ' + scalar(item).replace('\n', '\n' + indent + '  ') + '\n')
        return ''.join(lines)
    if isinstance(value, list):
        if not value:
            return indent + 'Nessuno.\n'
        return ''.join(indent + '-\n' + blocks(item, depth + 1) if isinstance(item, (dict, list))
                       else indent + '- ' + scalar(item).replace('\n', '\n' + indent + '  ') + '\n'
                       for item in value)
    return indent + scalar(value) + '\n'


def discord_markdown(text):
    """Convert pipe tables in authored Markdown, keeping fenced code untouched."""
    lines = text.splitlines(keepends=True)
    result = []
    index = 0
    fence = None
    def cells(line):
        return [cell.strip() for cell in re.split(r'(?<!\\)\|', line.strip().strip('|'))]
    while index < len(lines):
        line = lines[index]
        marker = re.match(r'^\s*(`{3,}|~{3,})', line)
        if marker:
            token = marker.group(1)
            if fence is None:
                fence = token
            elif token[0] == fence[0] and len(token) >= len(fence):
                fence = None
        if fence is None and index + 1 < len(lines) and '|' in line:
            headers = cells(line)
            separators = cells(lines[index + 1])
            if len(headers) == len(separators) and all(re.fullmatch(r':?-{3,}:?', x) for x in separators):
                index += 2
                count = 0
                while index < len(lines) and '|' in lines[index] and lines[index].strip():
                    row = cells(lines[index])
                    count += 1
                    result.append(f'- **{count}**\n')
                    for column, title in enumerate(headers):
                        value = row[column] if column < len(row) else '—'
                        result.append(f'  - **{title}**: {value}\n')
                    result.append('\n')
                    index += 1
                continue
        result.append(line)
        index += 1
    return ''.join(result)



class OutputTransformer(Protocol):
    """Consume resolved values and rows; never interpret template pointers."""

    def value(self, value: Any) -> str: ...
    def list(self, values: list[Any]) -> str: ...
    def fields(self, values: dict[str, Any]) -> str: ...
    def table(self, headers: Sequence[str], rows: Sequence[Sequence[Any]]) -> str: ...
    def markdown(self, text: str) -> str: ...


class MarkdownTransformer:
    """Render scalars, structured lists and tables as GitHub-flavored Markdown."""

    def value(self, value: Any) -> str:
        return blocks(value).rstrip() if isinstance(value, (dict, list)) else scalar(value)

    def list(self, values: list[Any]) -> str:
        if not isinstance(values, list):
            raise ExecutionError('list placeholder has the wrong type')
        return blocks(values).rstrip()

    def fields(self, values: dict[str, Any]) -> str:
        if not isinstance(values, dict):
            raise ExecutionError('fields placeholder has the wrong type')
        return blocks(values).rstrip()

    @staticmethod
    def _check_rows(headers: Sequence[str], rows: Sequence[Sequence[Any]]) -> None:
        if not headers or any(not isinstance(title, str) for title in headers):
            raise ExecutionError('table requires named columns')
        if any(len(row) != len(headers) for row in rows):
            raise ExecutionError('table row width differs from its headers')

    def table(self, headers: Sequence[str], rows: Sequence[Sequence[Any]]) -> str:
        self._check_rows(headers, rows)
        if not rows:
            return 'Nessuno.'
        def cell(item: Any) -> str:
            text = blocks(item).strip() if isinstance(item, (dict, list)) else scalar(item)
            return text.replace('\r\n', '\n').replace('\r', '\n').replace('\n', '<br>')
        lines = ['| ' + ' | '.join(escape(title) for title in headers) + ' |',
                 '| ' + ' | '.join('---' for _ in headers) + ' |']
        lines.extend('| ' + ' | '.join(cell(item) for item in row) + ' |' for row in rows)
        return '\n'.join(lines)

    def markdown(self, text: str) -> str:
        if not isinstance(text, str):
            raise ExecutionError('markdown placeholder requires a string')
        return text


class DiscordTransformer(MarkdownTransformer):
    """Render tables as labeled records, preserving Markdown text and code."""

    def table(self, headers: Sequence[str], rows: Sequence[Sequence[Any]]) -> str:
        self._check_rows(headers, rows)
        if not rows:
            return 'Nessuno.'
        entries = []
        for index, row in enumerate(rows, 1):
            fields = ['  - **' + escape(title) + '**: ' + self.value(item).replace('\n', '\n    ')
                      for title, item in zip(headers, row)]
            entries.append(f'- **{index}**\n' + '\n'.join(fields))
        return '\n\n'.join(entries)

    def markdown(self, text: str) -> str:
        return discord_markdown(super().markdown(text))


def get_transformer(format: str = 'markdown') -> OutputTransformer:
    if format == 'markdown':
        return MarkdownTransformer()
    if format == 'discord':
        return DiscordTransformer()
    raise ExecutionError('unknown presentation format')
