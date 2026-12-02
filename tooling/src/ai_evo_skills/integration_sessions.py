"""Private runtime state for third-party integration sessions."""
from __future__ import annotations

import fcntl
import os
import stat
from pathlib import Path

from .connector_paths import _ensure_private_directory, ensure_private_connector_ignores, integrations_directory
from .conversation_models import ConversationError


def claude_sessions_directory(root: Path) -> Path:
    return integrations_directory(root) / "sessions" / "claude"


def migrate_claude_sessions(root: Path) -> bool:
    """Move legacy Claude bindings while no hook holds the session lock."""
    legacy = root / "claude-activity"
    target = claude_sessions_directory(root)
    if not os.path.lexists(legacy):
        return False
    if os.path.lexists(target):
        raise ConversationError("both old and new Claude session directories exist")
    if legacy.is_symlink() or not legacy.is_dir():
        raise ConversationError("legacy Claude session directory is unsafe")
    for item in legacy.iterdir():
        if not stat.S_ISREG(item.lstat().st_mode):
            raise ConversationError(f"unsafe Claude session entry: {item}")
    lock_path = legacy / ".lock"
    descriptor = os.open(lock_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ConversationError("Claude activity hook is active; retry migration") from exc
        ensure_private_connector_ignores(root)
        parent = integrations_directory(root)
        _ensure_private_directory(parent)
        _ensure_private_directory(parent / "sessions")
        legacy.chmod(0o700)
        for item in legacy.iterdir():
            item.chmod(0o600)
        os.replace(legacy, target)
    finally:
        os.close(descriptor)
    return True
