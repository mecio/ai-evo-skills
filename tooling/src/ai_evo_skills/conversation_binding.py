"""Resolve a managed external thread to one active local issue."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .conversation_models import ConversationError
from .discord_publisher import StateError, load_state
from .worklog_paths import discover_issue_worklogs


@dataclass(frozen=True)
class IssueBinding:
    issue: int
    issue_path: Path
    adapter: str
    conversation_id: str


def resolve_discord_thread(root: Path, parent_id: str, thread_id: str) -> IssueBinding:
    """Use publisher state as the sole initial authority for Discord bindings."""
    found: list[IssueBinding] = []
    for worklog in discover_issue_worklogs(root):
        if not worklog.active:
            continue
        try:
            state = load_state(worklog.path / "discord" / "state.json", worklog.issue)
        except StateError as exc:
            raise ConversationError(f"invalid Discord state for issue-{worklog.issue}") from exc
        thread = state.get("thread")
        if (isinstance(thread, dict) and thread.get("id") == thread_id
                and thread.get("channel_id") == parent_id
                and not thread.get("archived") and not thread.get("locked")):
            found.append(IssueBinding(worklog.issue, worklog.path, "discord", thread_id))
    if len(found) != 1:
        raise ConversationError("thread is not uniquely bound to an active issue")
    return found[0]
