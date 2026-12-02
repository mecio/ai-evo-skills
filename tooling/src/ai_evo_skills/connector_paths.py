"""Private provider-specific configuration locations in a worklog root."""
from __future__ import annotations

import os
from pathlib import Path

from .conversation_models import ConversationError


def discord_directory(root: Path) -> Path:
    """Use the new layout, while accepting an unmigrated legacy worklog."""
    current = root / "connectors" / "discord"
    legacy = root / "discord"
    return current if os.path.lexists(current) or not os.path.lexists(legacy) else legacy


def github_config(root: Path) -> Path:
    return root / "connectors" / "github" / "config.json"


def discord_accounts(root: Path) -> Path:
    return root / "connectors" / "discord" / "accounts.json"


def ensure_private_connector_ignores(root: Path) -> None:
    """Keep provider plaintext out of an independently versioned worklog."""
    path = root / ".gitignore"
    if not os.path.lexists(root / ".git") and not os.path.lexists(path):
        return
    if os.path.lexists(path):
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 64 * 1024:
            raise ConversationError("worklog .gitignore is unsafe")
        current = path.read_text(encoding="utf-8")
    else:
        current = ""
    entries = (
        "/connectors/github/config.json",
        "/connectors/discord/accounts.json",
        "/connectors/discord/config.json",
        "/connectors/discord/secrets.json",
        "/connectors/discord/.activity-control.lock",
    )
    missing = [entry for entry in entries if entry not in current.splitlines()]
    if missing:
        with path.open("a", encoding="utf-8") as stream:
            if current and not current.endswith("\n"):
                stream.write("\n")
            stream.write("\n".join(missing) + "\n")
