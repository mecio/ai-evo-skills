"""Read-only local orientation; never runs setup, model clients or remote probes."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import tomllib

from .conversation_activity_status import workflow_status
from .conversation_models import ConversationError
from .conversation_progress import station_progress
from .conversation_progression import load_progression
from .human_confirmation_setup import NAME
from .setup_sync import load_requirements, _discord_inspect, SetupSyncError
from .worklog_paths import discover_issue_worklogs, WorklogLayoutError


def _git(root, *args):
    return subprocess.run(['git', '--no-optional-locks', '-c', 'core.fsmonitor=false',
                           '-C', str(root), *args], capture_output=True, text=True,
                          check=False, timeout=15)


def _mcp(project, adapter):
    path = project/('.mcp.json' if adapter == 'claude' else '.codex/config.toml')
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError('Unsafe native configuration path')
    if not path.exists():
        return False
    value = json.loads(path.read_text()) if adapter == 'claude' else tomllib.loads(path.read_text())
    servers = value.get('mcpServers' if adapter == 'claude' else 'mcp_servers', {})
    expected = {'command': str(project/'.ai-evo/bin/ai-evo-skills'),
                'args': ['human-input', 'serve', '--workspace', str(project), '--adapter', adapter]}
    if adapter == 'claude':
        expected['type'] = 'stdio'
    return isinstance(servers, dict) and servers.get(NAME) == expected


def collect_status(start: Path, *, issue: int | None = None):
    from .cli import load_context
    report = {'schema_version': 1, 'scope': 'local-only', 'repository': None,
              'git': {}, 'checks': [], 'workflows': [], 'next_steps': []}

    def check(name, required, status, detail, action=None):
        report['checks'].append(dict(id=name, required=required, status=status, detail=detail))
        if status != 'ready' and action and action not in report['next_steps']:
            report['next_steps'].append(action if required else 'Optional: '+action)

    result = _git(start, 'rev-parse', '--show-toplevel')
    if result.returncode:
        check('repository', True, 'missing', 'Open an application Git worktree.', 'cd /path/to/application')
        return report
    project = Path(result.stdout.strip()).resolve()
    report['repository'] = str(project)
    branch = _git(project, 'symbolic-ref', '--quiet', '--short', 'HEAD')
    changes = _git(project, 'status', '--porcelain=v1', '-z', '--untracked-files=normal')
    if changes.returncode:
        check('git', True, 'invalid', 'Cannot inspect local changes.', 'git status')
    report['git'] = {'branch': branch.stdout.strip() if branch.returncode == 0 else '(detached HEAD)',
                     'dirty': bool(changes.stdout) if changes.returncode == 0 else None,
                     'operations': []}
    for marker in ('MERGE_HEAD', 'CHERRY_PICK_HEAD', 'REVERT_HEAD', 'rebase-merge', 'rebase-apply', 'BISECT_LOG'):
        location = _git(project, 'rev-parse', '--git-path', marker)
        if location.returncode == 0:
            path = Path(location.stdout.strip())
            if (path if path.is_absolute() else project/path).exists():
                report['git']['operations'].append(marker)
    if changes.stdout or report['git']['operations']:
        report['next_steps'].append('git status  # inspect changes / interrupted operations before resuming')
    engine = project/'.ai-evo'
    linked = (engine/'bin/ai-evo-skills').is_file()
    check('core', True, 'ready' if linked else 'missing',
          str(engine.resolve()) if linked else 'Core link missing or broken.', 'ai-evo-skills core wizard')
    environment = (engine/'.venv/bin/ai-evo-skills').is_file()
    check('core-environment', True, 'ready' if environment else 'missing',
          'Installed entrypoint present.' if environment else 'Core environment absent.',
          '.ai-evo/bin/ai-evo-skills core install')
    context = None
    if linked:
        context, errors = load_context()
        check('catalog', True, 'invalid' if errors else 'ready',
              '\n'.join(errors) if errors else f'{len(context.registry)} skills; namespace {context.config["namespace"]}.',
              '.ai-evo/bin/ai-evo-skills core wizard')
    else:
        check('catalog', True, 'unknown', 'Core is needed to validate project contracts.')
    work = project/'.ai-evo-work'
    check('work', True, 'ready' if work.is_dir() else 'missing',
          str(work.resolve()) if work.is_dir() else 'Developer work area absent.',
          '.ai-evo/bin/ai-evo-skills workspace setup')
    ignored = _git(project, 'check-ignore', '-q', '.ai-evo-work')
    tracked = _git(project, 'ls-files', '--', '.ai-evo-work')
    check('work-ignore', True, 'ready' if ignored.returncode == 0 and not tracked.stdout else 'missing',
          'Work area must be ignored and untracked.', '.ai-evo/bin/ai-evo-skills workspace setup')
    index = project/'.ai-evo-prj/skills/config/conversations.yaml'
    progression = None
    if index.exists():
        try:
            progression = load_progression(project)
            check('progression', True, 'ready', 'Project station mapping is valid.')
        except ConversationError as exc:
            check('progression', True, 'invalid', str(exc), '.ai-evo/bin/ai-evo-skills workspace setup')
    if context is not None:
        for target in context.config['targets']:
            adapter = target['adapter']
            if not target['enabled']:
                check('adapter-'+adapter, False, 'disabled', 'Not selected in project configuration.')
                continue
            expected = [s for s in context.registry.values() if not s.internal and s.kind != 'step']
            missing = [s.name for s in expected if not (project/target['path']/s.name).is_symlink()
                       or (project/target['path']/s.name).resolve() != s.path.parent.resolve()]
            check('publication-'+adapter, True, 'missing' if missing else 'ready',
                  f'{len(missing)} of {len(expected)} skill links need publication.',
                  '.ai-evo/bin/ai-evo-skills workspace publish')
            check('client-'+adapter, True, 'ready' if shutil.which(adapter) else 'missing',
                  'Executable found; authentication and client loading not checked.' if shutil.which(adapter)
                  else 'Client executable not found on PATH; install it for this selected adapter.')
            if index.exists() and adapter in {'codex', 'claude'}:
                try:
                    registered = _mcp(project, adapter)
                    check('human-input-'+adapter, True, 'ready' if registered else 'missing',
                          'Local MCP registration matches this workspace.' if registered else 'MCP registration missing or different.',
                          '.ai-evo/bin/ai-evo-skills workspace setup')
                except (OSError, ValueError, AttributeError) as exc:
                    check('human-input-'+adapter, True, 'invalid', str(exc), '.ai-evo/bin/ai-evo-skills workspace setup')
    try:
        requirements = load_requirements(project)
        required = any(r.id == 'discord-publisher' and r.required for r in requirements)
        check('setup-manifest', True, 'ready' if (project/'.ai-evo-prj/setup.yaml').is_file() else 'missing',
              'Required providers are read from project setup.yaml.', '.ai-evo/bin/ai-evo-skills core wizard')
    except SetupSyncError as exc:
        required = False
        check('setup-manifest', True, 'invalid', str(exc), '.ai-evo/bin/ai-evo-skills core wizard')
    discord = _discord_inspect(project)
    check('discord-publisher', required, discord.status, discord.message,
          '.ai-evo/bin/ai-evo-skills core wizard')
    from .discord_publisher import load_global_config
    from .connector_paths import discord_directory
    try:
        config = load_global_config(discord_directory(work)/'config.json')
        check('discord-channel', False, 'ready' if config and config['enabled'] else 'disabled' if config else 'missing',
              'Local channel configuration only; network permissions unverified.', '.ai-evo/bin/ai-evo-skills core wizard')
    except (OSError, ValueError) as exc:
        check('discord-channel', False, 'invalid', str(exc), '.ai-evo/bin/ai-evo-skills core wizard')
    directory = discord_directory(work)
    copies = [name for name in ('secrets.json.enc', 'config.json.enc') if (directory/name).is_file()]
    check('discord-encrypted-backups', False, 'unverified' if copies else 'missing',
          'Encrypted copies present; decryption and freshness not checked.' if copies else 'No encrypted Discord backups found.',
          '.ai-evo/bin/ai-evo-skills core wizard')
    from .conversation_service import ConversationConfig
    path = work/'conversations/config.json'
    try:
        if path.exists():
            ConversationConfig.load(path)
            check('conversations', False, 'ready', 'Local configuration valid; identities, running bridge and remote access not checked.')
        else:
            check('conversations', False, 'missing', 'Conversation configuration absent.', '.ai-evo/bin/ai-evo-skills core wizard')
    except (OSError, ValueError, ConversationError) as exc:
        check('conversations', False, 'invalid', str(exc), '.ai-evo/bin/ai-evo-skills core wizard')
    check('github-cli', False, 'ready' if shutil.which('gh') else 'missing',
          'Executable presence only; authentication not checked. Required by GitHub workflows.',
          'Install GitHub CLI if using GitHub workflows.')
    if work.is_dir():
        try:
            entries = [e for e in discover_issue_worklogs(work) if e.active and (issue is None or e.issue == issue)]
            for entry in entries:
                report['workflows'].append({'issue': entry.issue,
                    'status': workflow_status(work, entry.issue, 'en'),
                    'progress': station_progress(entry.path, entry.issue, 'en', project=project) if progression else 'Progression unavailable.',
                    'inspect': f'.ai-evo/bin/ai-evo-skills work conversations cli --issue {entry.issue} --text /status'})
            if issue and not entries:
                check('issue', False, 'unknown', f'No active local worklog for issue #{issue}.')
        except (OSError, ValueError, ConversationError) as exc:
            check('workflows', False, 'invalid', str(exc))
    return report


def render_status(report):
    lines = ['Repository: '+(report['repository'] or 'not found'),
             'Local inspection only: no remote freshness, login or process-liveness checks.']
    if report['git']:
        state = report['git']
        lines += [f"Git: {state['branch']}; local changes: {state['dirty']}"]
        if state['operations']:
            lines += ['Interrupted Git operations: '+', '.join(state['operations'])]
    for required, title in ((True, 'Required'), (False, 'Optional / workflow-specific')):
        lines += ['', title+':']
        for item in report['checks']:
            if item['required'] == required:
                lines += [f"  {item['status'].upper():10} {item['id']}: {item['detail']}"]
    lines += ['', 'Recorded workflows (shared work area; not necessarily this branch):']
    for item in report['workflows']:
        lines += [f"Issue #{item['issue']}", item['status'], item['progress'], '  Inspect: '+item['inspect']]
    if not report['workflows']:
        lines += ['  No active local issue records found. This does not prove there is no remote work.']
    lines += ['', 'Next steps:']
    lines += ['  '+action for action in report['next_steps']] or ['  No local setup action detected. Inspect the relevant issue before resuming.']
    return '\n'.join(lines)
