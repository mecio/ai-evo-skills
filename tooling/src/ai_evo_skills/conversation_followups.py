"""Idempotent local note for work explicitly deferred outside the issue."""
from __future__ import annotations

import fcntl
import hashlib
import os
import stat
from pathlib import Path

from .conversation_models import ConversationError


def record_followup(path: Path, *, issue: int, actor: str, source_event: str, text: str) -> bool:
    if (not isinstance(text, str) or not text.strip() or len(text) > 2000 or "\x00" in text
            or not actor or not source_event or issue < 1):
        raise ConversationError("invalid follow-up request")
    if path.is_symlink() or path.parent.is_symlink() or not path.parent.is_dir():
        raise ConversationError("follow-up path must be a regular local file")
    if os.path.lexists(path):
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > 8 * 1024 * 1024:
            raise ConversationError("follow-up file must be regular and bounded")
    marker = hashlib.sha256(source_event.encode("utf-8")).hexdigest()[:24]
    line = " ".join(text.split())
    if len(line) > 500:
        line = line[:497] + "..."
    entry = f"- [ ] {line} (from issue #{issue}, requested by {actor}; ai-evo:{marker})\n"
    fd = os.open(path, os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        if os.fstat(fd).st_size > 8 * 1024 * 1024:
            raise ConversationError("follow-up file is too large")
        with os.fdopen(os.dup(fd), "r", encoding="utf-8") as reader:
            if f"ai-evo:{marker}" in reader.read():
                return False
        os.write(fd, entry.encode("utf-8"))
        os.fsync(fd)
        return True
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)
