"""Private provider-specific configuration locations in a worklog root."""
from __future__ import annotations

import os
import stat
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


def migrate_discord_directory(root: Path) -> bool:
    """Move a stopped legacy publisher's private files into its connector."""
    from .service_supervisor import ConversationLifecycle
    legacy = root / "discord"
    target = root / "connectors" / "discord"
    if not os.path.lexists(legacy):
        return False
    lifecycle = ConversationLifecycle(root)
    if lifecycle._live(lifecycle._record()):
        raise ConversationError("stop the Discord conversation bridge before migrating connectors")
    if os.path.lexists(target):
        raise ConversationError("both old and new Discord connector directories exist")
    if legacy.is_symlink() or not legacy.is_dir():
        raise ConversationError("legacy Discord configuration directory is unsafe")
    for item in legacy.iterdir():
        if not stat.S_ISREG(item.lstat().st_mode):
            raise ConversationError(f"unsafe legacy Discord connector entry: {item}")
    connectors = root / "connectors"
    if not os.path.lexists(connectors):
        connectors.mkdir(mode=0o700)
    if connectors.is_symlink() or not connectors.is_dir():
        raise ConversationError("connector directory is unsafe")
    connectors.chmod(0o700)
    ensure_private_connector_ignores(root)
    os.replace(legacy, target)
    target.chmod(0o700)
    for item in target.iterdir():
        if item.stat().st_mode & 0o077:
            item.chmod(0o600)
    return True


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
