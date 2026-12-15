"""Origin-bound human questions shared by conversation and native MCP adapters."""
from datetime import datetime, timedelta, timezone
import uuid
from .conversation_models import ConversationError
from .conversation_wip_adoption import wip_adoption


def prepare_wip(project, coordinator, issue, actor, adapter, session):
    if adapter not in {'discord', 'cli', 'codex', 'claude'} or not actor or not session:
        raise ConversationError('invalid human confirmation origin')
    preview = wip_adoption(project, coordinator, issue)
    now = datetime.now(timezone.utc)
    return {'schema_version': 1, 'id': uuid.uuid4().hex, 'kind': 'wip-adoption',
            'issue': issue, 'actor': actor, 'adapter': adapter, 'session_id': session,
            'created_at': now.isoformat(), 'expires_at': (now + timedelta(minutes=30)).isoformat(),
            'preview': preview}


def question_text(request, language='en'):
    p = request['preview']
    semantic = p.get('human_request')
    lead = semantic['question'] if semantic else ('Confermi l’adozione di queste modifiche preesistenti?' if language == 'it'
            else 'Do you confirm adoption of these preexisting changes?')
    files = '\n'.join('- ' + item.replace('`', "'") for item in p['files'][:40])
    more = len(p['files']) - min(40, len(p['files']))
    tail = ('Rispondi Sì oppure No. Non verranno avviati commit, pubblicazione o resume.' if language == 'it'
            else 'Answer Yes or No. This will not start commits, publication or resume.')
    choices = '\n'.join('- ' + item['label'] + ': ' + item['description'] for item in semantic['options']) if semantic else ''
    return (f"{lead}\n\nIssue #{request['issue']}, attempt {p['attempt']}, {p['assignment_id']}"
            f"\nBranch: {p['branch']}\nWorktree: {p['worktree']}\n\n{files}"
            + (f'\n(+{more} files)' if more else '')
            + f"\n\nWIP SHA-256: {p['wip_sha256']}\n\n{choices}\n\n{tail}")


def resolve_wip(project, coordinator, request, *, actor, adapter, session, request_id, accepted, received_at=None):
    if (request.get('kind') != 'wip-adoption' or request.get('schema_version') != 1
            or request.get('actor') != actor or request.get('adapter') != adapter
            or request.get('session_id') != session or request.get('id') != request_id
            or type(accepted) is not bool):
        raise ConversationError('human confirmation belongs to another request, actor or adapter')
    now = datetime.now(timezone.utc)
    try:
        created = datetime.fromisoformat(request['created_at'])
        expires = datetime.fromisoformat(request['expires_at'])
        received = datetime.fromisoformat(received_at) if received_at else now
        if created.tzinfo is None or expires.tzinfo is None or received.tzinfo is None:
            raise ValueError('timestamp lacks timezone')
        if received < created or now > expires:
            raise ValueError('confirmation is stale')
    except (ValueError, KeyError, TypeError) as exc:
        raise ConversationError('human confirmation expired or predates the question') from exc
    if not accepted:
        return {'status': 'declined', 'issue': request['issue']}
    return wip_adoption(project, coordinator, request['issue'], request['preview']['request_sha256'], actor,
                        origin={'adapter': adapter, 'session_id': session, 'request_id': request_id})
