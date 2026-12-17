"""Present a verified investigation correction in a native AI adapter."""
from __future__ import annotations

from pathlib import Path
from .conversation_models import ConversationError
from .conversation_plan_validation import investigation_resolution
from .conversation_store import IssueConversationStore
from .discord_publisher import resolve_worklog_root
from .native_remote_confirmation import developer_for
from .remote_effects import RemoteEffectGate


def prepare(workspace: Path, issue: int) -> dict:
    worklog = resolve_worklog_root(workspace)
    store = IssueConversationStore(worklog, issue)
    gate = RemoteEffectGate(workspace, worklog, issue)
    developer_for(workspace, gate)
    state = store.snapshot()
    if (state['owner_channel'] != 'cli' or state['active_work'] is not None
            or store.get_pending() is not None or store.cancel_request() is not None
            or store.human_confirmation() is not None or store.chat_clarification() is not None):
        raise ConversationError('the issue is not idle on the local adapter')
    preview = investigation_resolution(workspace, workspace, issue)
    if preview['status'] != 'ready':
        raise ConversationError(preview.get('reason', 'no verified correction is available'))
    return preview


def question(preview: dict) -> str:
    lines = [preview['summary'], '', f"Issue #{preview['issue']}, attempt {preview['attempt']}",
             f"Base: {preview['base_branch']} ({preview['base_oid']})", '', 'Exact plan corrections:']
    for change in preview['changes']:
        lines += [f"{change['field']}\nBefore: {change['old']}\nAfter: {change['new']}"]
    lines += ['', 'Apply this correction? The new plan digest will need separate approval. No recipe will start.']
    return '\n'.join(lines)


def resolve(workspace: Path, issue: int, preview: dict, accepted: bool) -> dict:
    if not accepted:
        return {'schema_version': 1, 'issue': issue, 'status': 'declined'}
    current = prepare(workspace, issue)
    if current['snapshot_id'] != preview['snapshot_id']:
        raise ConversationError('the plan or base changed while awaiting confirmation')
    return investigation_resolution(workspace, workspace, issue, preview['snapshot_id'])
