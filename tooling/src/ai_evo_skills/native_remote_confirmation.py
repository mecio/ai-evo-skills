"""Native adapter transport for existing remote-effect requests, never model consent."""
import json
from pathlib import Path
import subprocess
from jsonschema import validate
from .conversation_identity import IdentityDirectory, read_issue_assignees
from .conversation_models import ConversationError
from .discord_publisher import ConfigurationError, resolve_worklog_root
from .remote_effects import RemoteEffectGate


OUTPUT_SCHEMA = json.loads(Path(__file__).with_name('native-remote-confirmation.schema.json').read_text())

def checked_result(value):
    validate(value, OUTPUT_SCHEMA)
    return value

def developer_for(workspace, gate):
    email = subprocess.run(['git', 'config', '--get', 'user.email'], cwd=workspace,
                           capture_output=True, text=True, timeout=10, check=False)
    if email.returncode or not email.stdout.strip():
        raise ConversationError('git user.email is required for the local developer mapping')
    directory = IdentityDirectory.load(gate.store.worklog_root / 'conversations/identities.json')
    metadata = read_issue_assignees(gate.store.issue_root, gate.issue)
    developer = directory.resolve('cli', email.stdout.strip(), metadata['repository'])
    if not directory.assignee(developer, metadata):
        raise ConversationError('local developer is not an Assignee of this issue')
    return developer.developer_id


def prepare(workspace, issue, reference):
    try:
        gate = RemoteEffectGate(workspace, resolve_worklog_root(workspace), issue)
    except ConfigurationError as exc:
        raise ConversationError(str(exc)) from exc
    developer = developer_for(workspace, gate)
    request = gate.pending()
    if request is None or request['request_id'] != reference:
        raise ConversationError('no matching unexpired pending remote confirmation')
    gate._check(request['attempt'], request['effect'], request['target'], request['resource_version'])
    return gate, request, developer


def question(request):
    return (f"Authorize remote effect: {request['effect']}?\n\n"
            f"Issue #{request['issue']}, {request['attempt']}\n"
            f"Target: {request['target']}\n"
            f"Content/resource digest: {request['resource_version']}\n"
            f"Reference: {request['request_id']}\nExpires: {request['expires_at']}\n\n"
            'Approval applies only to this version. The recipe remains suspended until resumed through its runtime.')


def resolve(workspace, gate, request, developer, *, accepted, adapter, session, actor):
    if adapter not in {'claude', 'codex'} or not session or not actor:
        raise ConversationError('invalid native confirmation origin')
    if developer_for(workspace, gate) != developer:
        raise ConversationError('local developer changed while awaiting confirmation')
    if accepted is not True:
        return checked_result({'status': 'declined', 'issue': gate.issue, 'request_id': request['request_id']})
    # The receipt retains trusted native session/OS provenance without changing the gate schema.
    provenance = f'{developer}@{adapter}:{session}:{actor}'
    gate.approve(request['request_id'], provenance, expected=request)
    return checked_result({'status': 'approved', 'issue': gate.issue, 'request_id': request['request_id']})
