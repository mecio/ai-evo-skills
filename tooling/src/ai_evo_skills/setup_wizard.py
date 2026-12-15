"""Interactive orchestration of existing core, workspace and integration setup commands.

The bootstrap uses only the standard library so this entrypoint works before core install.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import getpass
import os
from pathlib import Path
import subprocess
import sys


class WizardError(ValueError):
    pass


@dataclass(frozen=True)
class Choices:
    project: Path
    catalog: str
    namespace: str
    adapters: tuple[str, ...]
    catalog_directory: Path | None
    work_directory: Path | None
    existing: bool
    repair_core: bool
    github: bool
    discord: bool
    conversations: bool
    encrypt: bool
    publish: bool
    start_bridge: bool


class Wizard:
    def __init__(self, core: Path, *, prompt=input, secret=getpass.getpass, run=subprocess.run):
        self.core = core.resolve()
        self.prompt = prompt
        self.secret = secret
        self.run = run

    def ask(self, label, default=''):
        value = self.prompt(f'{label}' + (f' [{default}]' if default else '') + ': ').strip()
        return value or default

    def yes(self, label, default=False):
        while True:
            value = self.ask(label + ' (y/n)', 'y' if default else 'n').lower()
            if value in ('y', 'yes'): return True
            if value in ('n', 'no'): return False
            print('Choose y or n.')

    def select(self, label, options, default):
        print(label + ': ' + '; '.join(f'{key} = {description}' for key, description in options.items()))
        while True:
            value = self.ask(label, default).lower()
            if value in options: return value
            print('Choose one of: ' + ', '.join(options))

    def command(self, project, *args, allowed=(0,), interactive=True):
        result = self.run([str(self.core/'bin/ai-evo-skills'), *args], cwd=project,
                          stdin=None if interactive else subprocess.DEVNULL, check=False)
        if result.returncode not in allowed:
            raise WizardError('Command failed: ' + ' '.join(args) + f' (exit {result.returncode})')
        return result.returncode

    def collect(self, project_root=None):
        from .yaml_loading import load_strict_yaml
        print('Every run offers all choices. Skipping an option applies only to this run.\n'
              'Options: core environment, catalog, base workspace, GitHub authentication,\n'
              'Discord publisher, conversation identities, encryption, publication and bridge startup.')
        project = Path(project_root or self.ask('Application Git root')).expanduser().resolve()
        config_path = project/'.ai-evo-skills.yaml'
        existing = config_path.is_file()
        config = load_strict_yaml(config_path.read_text()) if existing else {}
        if not isinstance(config, dict): raise WizardError('Invalid existing project configuration')
        if existing:
            print(f'Existing workspace detected: namespace {config.get("namespace")}; configuration will be reused.')
        repair = self.yes('Repair/synchronize the installed core environment')
        catalog = self.select('Catalog', {'keep':'reuse linked catalog', 'acme':'bundled ACME example',
                                         'directory':'existing local catalog directory', 'empty':'empty scaffold'},
                              'keep' if existing else 'empty')
        catalog_dir = None
        if catalog == 'directory':
            catalog_dir = Path(self.ask('Existing catalog directory')).expanduser().resolve()
        if existing:
            namespace = config.get('namespace')
            targets = config.get('targets', [])
            if not isinstance(targets, list) or not all(isinstance(t, dict) for t in targets):
                raise WizardError('Invalid existing adapter targets')
            adapters = tuple(t.get('adapter') for t in targets if t.get('enabled', True))
            work_dir = None
        else:
            namespace = 'acme' if catalog == 'acme' else self.ask('Namespace (3-6 lowercase letters)', 'acme')
            adapter = 'both' if catalog == 'acme' else self.select('AI adapters', {'codex':'Codex', 'claude':'Claude', 'both':'Codex and Claude'}, 'both')
            adapters = ('codex', 'claude') if adapter == 'both' else (adapter,)
            if catalog_dir is None:
                current = project/'.ai-evo-prj'
                default = str(current.resolve()) if current.is_dir() else str(project.parent/(project.name+'-ai-evo-prj'))
                catalog_dir = Path(self.ask('Catalog directory', default)).expanduser().resolve()
            current = project/'.ai-evo-work'
            default = str(current.resolve()) if current.is_dir() else str(project.parent/(project.name+'-ai-evo-work'))
            work_dir = Path(self.ask('Developer work directory', default)).expanduser().resolve()
        github = self.yes('Configure/check GitHub CLI authentication (may use network)')
        discord = self.yes('Configure/check Discord publisher')
        conversations = self.yes('Configure/check conversation identities (may use network)')
        encrypt = self.yes('Create/check encrypted Discord settings backups')
        publish = self.yes('Validate and publish catalog skills', True)
        start_bridge = self.yes('Start Discord conversation bridge after successful setup (uses network)')
        if start_bridge: conversations = True
        if conversations or encrypt: discord = True
        if conversations or encrypt or start_bridge:
            print('Selected integrations require Discord publisher configuration; it is included.')
        return Choices(project, catalog, namespace, adapters, catalog_dir, work_dir, existing,
                       repair, github, discord, conversations, encrypt, publish, start_bridge)

    def validate_selection(self, choices):
        project = choices.project
        if not project.is_dir() or project == self.core: raise WizardError('Choose an existing application Git root separate from core')
        result = self.run(['git', '-C', str(project), 'rev-parse', '--show-toplevel'], capture_output=True, text=True, check=False)
        if result.returncode or Path(result.stdout.strip()).resolve() != project:
            raise WizardError('The application must be an existing Git worktree root')
        link = project/'.ai-evo'
        if os.path.lexists(link) and (not link.is_dir() or link.resolve() != self.core):
            raise WizardError('Existing .ai-evo points elsewhere; no link was replaced')
        current = project/'.ai-evo-prj'
        if choices.catalog == 'directory':
            source = choices.catalog_directory
            if source is None or not source.is_dir() or not (source/'skills/catalog').is_dir():
                raise WizardError('The selected catalog must contain skills/catalog')
            if os.path.lexists(current) and current.resolve() != source:
                raise WizardError('Catalog switching would replace an existing path; use a separate workspace')
        if choices.catalog == 'keep' and not current.is_dir():
            raise WizardError('There is no linked catalog to keep')
        if choices.catalog == 'empty' and current.is_dir() and any((current/'skills/catalog').glob('**/SKILL.md')):
            raise WizardError('An empty scaffold cannot replace an existing catalog')
        if choices.catalog == 'acme' and (choices.namespace != 'acme' or set(choices.adapters) != {'codex', 'claude'}):
            raise WizardError('The ACME installer requires namespace acme and both adapters; use a separate workspace')

    def configure_github(self, project):
        status = self.run(['gh', 'auth', 'status', '--hostname', 'github.com'], cwd=project, check=False)
        if status.returncode:
            result = self.run(['gh', 'auth', 'login', '--hostname', 'github.com'], cwd=project, check=False)
            if result.returncode: raise WizardError('GitHub authentication was not completed')
            status = self.run(['gh', 'auth', 'status', '--hostname', 'github.com'], cwd=project, check=False)
            if status.returncode: raise WizardError('GitHub authentication validation failed')

    def configure_discord(self, project):
        from .connector_paths import discord_directory
        from .discord_publisher import (load_secrets, load_global_config, validate_secrets_value,
                                        validate_global_config_value, atomic_write_json)
        from .discord_publisher import resolve_worklog_root
        self.command(project, 'workspace', 'setup', '--provider', 'discord-publisher', allowed=(0, 2), interactive=False)
        root = resolve_worklog_root(project)
        directory = discord_directory(root)
        if any((directory/name).exists() and not (directory/name.removesuffix('.enc')).exists()
               for name in ('secrets.json.enc', 'config.json.enc')):
            if not self.yes('Decrypt existing Discord configuration now', True):
                raise WizardError('Encrypted configuration retained; decrypt it before completing Discord setup')
            self.command(project, 'work', 'discord', 'config', 'decrypt')
            self.command(project, 'workspace', 'setup', '--provider', 'discord-publisher', allowed=(0, 2), interactive=False)
        secret_path = directory/'secrets.json'
        config_path = directory/'config.json'
        # Valid existing values are reused unless the developer explicitly requests replacement.
        from .conversation_store import _read_json
        previous_secrets = _read_json(secret_path)
        if previous_secrets == {'schema_version': 1, 'bot_token': None}:
            secrets = None
        else:
            secrets = load_secrets(root)
        if secrets is None or not self.yes('Keep existing Discord bot token', True):
            secrets = {'schema_version': 1, 'bot_token': self.secret('Discord bot token (hidden): ')}
        config = load_global_config(config_path)
        if config is None or not self.yes('Keep existing Discord publisher configuration', True):
            config = {**(config or {}), 'schema_version': 1,
                      'channel_id': self.ask('Discord destination channel ID', (config or {}).get('channel_id', '')),
                      'enabled': self.yes('Enable Discord publisher', True)}
        validate_secrets_value(secrets)
        validate_global_config_value(config)
        # Both drafts are validated before either is persisted. Never put tokens on argv or stdout.
        from .conversation_store import _read_json
        if _read_json(secret_path) != secrets: atomic_write_json(secret_path, secrets)
        if _read_json(config_path) != config: atomic_write_json(config_path, config)
        self.command(project, 'workspace', 'setup', '--provider', 'discord-publisher', interactive=False)
        self.command(project, 'work', 'discord', 'check', interactive=False)

    def configure_conversations(self, project):
        from .discord_publisher import resolve_worklog_root
        root = resolve_worklog_root(project)
        args = ['work', 'conversations', 'setup', '--no-start']
        if (root/'conversations/config.json').exists() and self.yes('Update existing conversation settings and identities'):
            args.append('--override')
        self.command(project, *args)

    def execute(self, choices):
        self.validate_selection(choices)
        project = choices.project
        if choices.repair_core: self.command(self.core, 'core', 'install')
        if not choices.existing:
            args = ['workspace', 'init', '--project-root', str(project), '--namespace', choices.namespace,
                    '--project-dir', str(choices.catalog_directory), '--work-dir', str(choices.work_directory)]
            for adapter in choices.adapters: args.extend(['--adapter', adapter])
            self.command(self.core, *args)
        elif not (project/'.ai-evo').is_dir():
            raise WizardError('Existing workspace has no core link; repair its layout before continuing')
        if choices.catalog == 'acme':
            result = self.run([str(self.core/'examples/acme/install'), '--project-root', str(project), '--defer-setup'], check=False)
            if result.returncode: raise WizardError('ACME installation failed; existing custom files were not replaced')
        self.command(project, 'catalog', 'validate', interactive=False)
        pending = []
        for label, selected, operation in (
                ('github', choices.github, self.configure_github),
                ('discord', choices.discord, self.configure_discord),
                ('conversations', choices.conversations, self.configure_conversations)):
            if not selected:
                print(f'SKIPPED {label}: offered again on the next wizard run')
                continue
            if label == 'conversations' and 'discord' in pending:
                print('INCOMPLETE conversations: finish Discord configuration first');pending.append(label);continue
            try:
                operation(project)
                print('READY '+label)
            except (OSError, ValueError) as exc:
                print('INCOMPLETE '+label+': '+str(exc));pending.append(label)
        if choices.encrypt:
            try:
                if 'discord' in pending: raise WizardError('Finish Discord configuration before encryption')
                from .discord_publisher import resolve_worklog_root
                from .connector_paths import discord_directory
                directory = discord_directory(resolve_worklog_root(project))
                args = ['work', 'discord', 'config', 'encrypt']
                if any(directory.glob('*.json.enc')):
                    if not self.yes('Replace existing encrypted Discord copies'):
                        print('KEPT existing encrypted copies; freshness was not verified')
                        args = []
                    else: args.append('--force')
                if args: self.command(project, *args)
            except (OSError, ValueError) as exc:
                print('INCOMPLETE encryption: '+str(exc));pending.append('encryption')
        # Reuse setup's checks of required providers, even when they were skipped in the menu.
        try:
            args = ['workspace', 'setup']
            if not choices.discord: args += ['--skip', 'discord-publisher']
            self.command(project, *args, interactive=False)
        except (OSError, ValueError) as exc:
            print('INCOMPLETE workspace: '+str(exc));pending.append('workspace')
        if choices.publish:
            self.command(project, 'workspace', 'publish', interactive=False)
        if choices.start_bridge and not pending:
            self.command(project, 'work', 'conversations', 'start', '--adapter', 'discord')
        print('Wizard incomplete: '+', '.join(pending) if pending else 'Wizard complete. Rerun core wizard to select any optional integration later.')
        return 2 if pending else 0


def bootstrap(core, *, prompt=input, run=subprocess.run):
    """Prepare the interpreter through the existing installer, never uv implicitly."""
    if (core/'.venv/bin/python').is_file() and (core/'.venv/bin/ai-evo-skills').is_file(): return
    answer = prompt('Core environment is missing. Run core install now (may download dependencies)? [y/N]: ').strip().lower()
    if answer not in ('y', 'yes'): raise WizardError('Core environment was not installed')
    result = run([str(core/'bin/ai-evo-skills'), 'core', 'install'], cwd=core, check=False)
    if result.returncode or not (core/'.venv/bin/python').is_file() or not (core/'.venv/bin/ai-evo-skills').is_file():
        raise WizardError('Core installation did not produce a usable environment')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project-root', type=Path, help='existing application Git root; prompted when omitted')
    args = parser.parse_args(argv)
    core = Path(__file__).resolve().parents[3]
    try:
        bootstrap(core)
        if Path(sys.prefix).resolve() != (core/'.venv').resolve():
            os.execv(str(core/'.venv/bin/python'), [str(core/'.venv/bin/python'), str(Path(__file__).resolve()), *sys.argv[1:]])
        wizard = Wizard(core)
        choices = wizard.collect(args.project_root)
        print(f'Configure {choices.project} with catalog {choices.catalog}; optional selections are not saved as skip preferences.')
        if not wizard.yes('Apply the selected setup steps', True): return 0
        return wizard.execute(choices)
    except (EOFError, KeyboardInterrupt):
        print('\nWizard interrupted. Existing configuration is retained; rerun to continue.', file=sys.stderr);return 130
    except (OSError, ValueError) as exc:
        print('error: '+str(exc), file=sys.stderr);return 1


if __name__ == '__main__':
    # Direct bootstrap execution must import the installed package only after re-exec.
    if __package__ in (None, ''):
        __package__ = 'ai_evo_skills'
    raise SystemExit(main())
