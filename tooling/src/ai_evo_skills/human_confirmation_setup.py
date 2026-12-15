"""Preserving project-local MCP registration for native human input adapters."""
import json
import os
from pathlib import Path
import tempfile
import tomllib
from .conversation_models import ConversationError

NAME = 'ai-evo-human-input'
BEGIN = '# BEGIN AI EVO HUMAN INPUT\n'
END = '# END AI EVO HUMAN INPUT\n'


def atomic_text(path, text):
    if path.is_symlink() or path.parent.is_symlink(): raise ConversationError('unsafe native adapter config path')
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix='.' + path.name, dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, 'w') as stream:
            stream.write(text); stream.flush(); os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally: temporary.unlink(missing_ok=True)


def install(workspace, adapters=('codex', 'claude')):
    workspace = Path(workspace).resolve()
    command = str(workspace / '.ai-evo/bin/ai-evo-skills')
    if not Path(command).is_file(): raise ConversationError('link the core before configuring native confirmation')
    changes = []
    for adapter in adapters:
        if adapter not in {'codex', 'claude'}: raise ConversationError('unknown native confirmation adapter')
        args = ['human-input', 'serve', '--workspace', str(workspace), '--adapter', adapter]
        if adapter == 'claude':
            path = workspace / '.mcp.json'
            if path.is_symlink(): raise ConversationError('unsafe Claude MCP config')
            value = json.loads(path.read_text()) if path.exists() else {}
            if not isinstance(value, dict): raise ConversationError('invalid Claude MCP config')
            servers = value.setdefault('mcpServers', {})
            expected = {'type': 'stdio', 'command': command, 'args': args}
            if not isinstance(servers, dict): raise ConversationError('invalid Claude MCP servers')
            if NAME in servers and servers[NAME] != expected:
                raise ConversationError('native human input MCP name is already configured differently')
            if servers.get(NAME) == expected: continue
            servers[NAME] = expected
            atomic_text(path, json.dumps(value, ensure_ascii=False, indent=2) + '\n')
        else:
            path = workspace / '.codex/config.toml'
            if path.is_symlink() or path.parent.is_symlink(): raise ConversationError('unsafe Codex MCP config')
            old = path.read_text() if path.exists() else ''
            value = tomllib.loads(old)
            if old.count(BEGIN) != old.count(END) or old.count(BEGIN) > 1:
                raise ConversationError('invalid managed Codex MCP block')
            if BEGIN in old:
                a = old.index(BEGIN); b = old.index(END)
                if b < a: raise ConversationError('invalid managed Codex MCP block')
                preserved = old[:a] + old[b + len(END):]
            else:
                if NAME in value.get('mcp_servers', {}):
                    raise ConversationError('native human input MCP name is already configured differently')
                preserved = old
            # A fresh table header makes appending independent of the previous TOML table.
            text = preserved.rstrip() + ('\n\n' if preserved.strip() else '') + BEGIN
            text += '[mcp_servers."' + NAME + '"]\ncommand = ' + json.dumps(command) + '\nargs = ' + json.dumps(args) + '\n' + END
            tomllib.loads(text)
            if old == text: continue
            atomic_text(path, text)
        changes.append(str(path))
    return changes
