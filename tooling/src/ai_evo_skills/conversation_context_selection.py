"""Durable, scoped context choices; selection never starts pending work."""
from datetime import datetime, timedelta, timezone
import re
import uuid

from .conversation_models import ConversationError
from .conversation_store import _read_json, _write_json

KEYS = ('context_id', 'trunk_ref', 'coordinator_root')


def _identity(value):
    return {key: value[key] for key in KEYS} if value is not None else None


def prepare(store, contexts, message, actor, *, requested_command=None):
    current = contexts.bound_issue(store.issue)
    choices = contexts.candidates()
    if len(choices) > 1000 or any(not isinstance(item, dict) or any(
            not isinstance(item.get(key), str) or not item[key] for key in KEYS) for item in choices):
        raise ConversationError('Invalid context choices.')
    request = {'schema_version': 1, 'issue': store.issue, 'id': uuid.uuid4().hex,
               'actor': actor, 'adapter': message.channel.adapter,
               'conversation': message.channel.conversation_id,
               'expires_at': (datetime.now(timezone.utc)+timedelta(minutes=30)).isoformat(),
               'binding': _identity(current), 'choices': [_identity(item) for item in choices],
               'requested_command': requested_command}
    with store.locked():
        _write_json(store.state_dir/'context-selection.json', request)
    return current, request


def select(store, contexts, message, actor, token, index):
    with store.locked():
        request = _read_json(store.state_dir/'context-selection.json')
        if (not request or request.get('schema_version') != 1 or request.get('issue') != store.issue
                or request.get('id') != token or request.get('actor') != actor
                or request.get('adapter') != message.channel.adapter
                or request.get('conversation') != message.channel.conversation_id):
            raise ConversationError('This context choice is no longer active for this conversation. Use /context.')
        try:
            expires = datetime.fromisoformat(request['expires_at'])
            choices = request['choices']
            if expires <= datetime.now(timezone.utc) or not 1 <= index <= len(choices):
                raise ValueError()
            choice = choices[index-1]
        except (KeyError, TypeError, ValueError):
            raise ConversationError('Context choice expired or invalid. Use /context.') from None
        if _identity(contexts.bound_issue(store.issue)) != request.get('binding'):
            raise ConversationError('The issue context changed. Use /context to refresh the choices.')
        fresh = contexts.candidates()
        if choice not in [_identity(item) for item in fresh]:
            raise ConversationError('The selected checkout changed or is unavailable. Use /context.')
        selected = contexts.choose_issue(store.issue, choice['context_id'], actor, message.channel.channel_key)
        # Consume after binding; a crash before this write leaves a changed-binding guard.
        _write_json(store.state_dir/'context-selection.json', {**request, 'id': None})
    return selected, request.get('requested_command')


def presentation(issue, current, request, language, adapter):
    italian = language == 'it'
    prefix = '!' if adapter == 'discord' else '/'
    title = (f'Scegli il contesto per la issue #{issue}.' if italian else f'Choose the context for issue #{issue}.')
    choices = request['choices']
    lines = [title]
    if request.get('requested_command'):
        lines.append(('Richiesta da proseguire: ' if italian else 'Request to continue: ')+request['requested_command'].replace('/', prefix, 1))
    if current:
        lines.append(('Contesto attuale: ' if italian else 'Current context: ')+current['context_id'])
    if not choices:
        lines.append('Nessuna checkout idonea disponibile. Verifica configurazione e worktree, poi usa '+prefix+'context.' if italian
                     else 'No eligible checkout available. Check configuration and worktrees, then use '+prefix+'context.')
    actions = []
    for index, choice in enumerate(choices, 1):
        lines.append(f"- {choice['context_id']} — {choice['trunk_ref']} — {choice['coordinator_root']}")
        if adapter == 'discord' and index <= 25:
            actions.append({'label': choice['context_id'][:80], 'command': f"!choose-context {request['id']} {index}"})
    lines.append(('Puoi anche scrivere ' if italian else 'You can also type ')+f'{prefix}context <id>.')
    return '\n'.join(lines), tuple(actions)


def continuation(selected, issue, command, language, adapter):
    prefix = '!' if adapter == 'discord' else '/'
    text = f"{'Contesto issue' if language == 'it' else 'Issue context'} #{issue}: {selected['context_id']} ({selected['trunk_ref']})."
    actions = ()
    if command:
        text += ('\nPer proseguire: ' if language == 'it' else '\nTo continue: ')+command.replace('/', prefix, 1)
        if adapter == 'discord' and (re.fullmatch(r'/run supervised-(?:local|branch-only|draft-prs)', command) or command == '/refine'):
            actions = ({'label': 'Continua' if language == 'it' else 'Continue', 'command': '!'+command[1:]},)
    return text, actions
