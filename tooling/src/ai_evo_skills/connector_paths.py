"""Private integration configuration locations in a worklog root."""
from __future__ import annotations

import os
import stat
from pathlib import Path

from .conversation_models import ConversationError


def integrations_directory(root: Path) -> Path:
    return root / "integrations"


def connectors_directory(root: Path) -> Path:
    return integrations_directory(root) / "connectors"


def discord_directory(root: Path) -> Path:
    """Use the canonical directory, accepting either unmigrated legacy layout."""
    current = connectors_directory(root) / "discord"
    previous = root / "connectors" / "discord"
    oldest = root / "discord"
    if os.path.lexists(current):
        return current
    if os.path.lexists(previous):
        return previous
    return oldest if os.path.lexists(oldest) else current


def github_config(root: Path) -> Path:
    return connectors_directory(root) / "github" / "config.json"


def discord_accounts(root: Path) -> Path:
    return connectors_directory(root) / "discord" / "accounts.json"


def _private_tree(path: Path) -> None:
    if path.is_symlink() or not path.is_dir():
        raise ConversationError(f"integration directory is unsafe: {path}")
    path.chmod(0o700)
    for item in path.iterdir():
        mode = item.lstat().st_mode
        if stat.S_ISDIR(mode):
            _private_tree(item)
        elif stat.S_ISREG(mode):
            item.chmod(0o600)
        else:
            raise ConversationError(f"unsafe integration entry: {item}")


def _ensure_private_directory(path: Path) -> None:
    if not os.path.lexists(path):
        path.mkdir(mode=0o700)
    if path.is_symlink() or not path.is_dir():
        raise ConversationError(f"integration directory is unsafe: {path}")
    path.chmod(0o700)


def migrate_connector_directories(root: Path) -> list[str]:
    """Move either legacy connector layout after checking stopped services."""
    from .discord_publisher import publisher_lock
    from .service_supervisor import ConversationLifecycle

    previous = root / "connectors"
    oldest = root / "discord"
    target = connectors_directory(root)
    if not os.path.lexists(previous) and not os.path.lexists(oldest):
        return []
    if os.path.lexists(previous) and os.path.lexists(target):
        raise ConversationError("both old and new connector directories exist")
    if os.path.lexists(oldest) and (os.path.lexists(previous / "discord") or os.path.lexists(target / "discord")):
        raise ConversationError("both old and new Discord connector directories exist")
    lifecycle = ConversationLifecycle(root)
    if lifecycle._live(lifecycle._record()):
        raise ConversationError("stop the Discord conversation bridge before migrating connectors")
    for source in (previous, oldest):
        if os.path.lexists(source):
            _private_tree(source)
    ensure_private_connector_ignores(root)
    _ensure_private_directory(integrations_directory(root))
    moved: list[str] = []
    if os.path.lexists(previous):
        discord = previous / "discord"
        if os.path.lexists(discord):
            with publisher_lock(root):
                os.replace(previous, target)
        else:
            os.replace(previous, target)
        moved.append("integrations/connectors")
    if os.path.lexists(oldest):
        if not os.path.lexists(target):
            _ensure_private_directory(target)
        with publisher_lock(root):
            os.replace(oldest, target / "discord")
        moved.append("integrations/connectors/discord")
    return moved


def ensure_private_connector_ignores(root: Path) -> None:
    """Keep provider plaintext and Claude session state out of a worklog Git repo."""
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
        "/integrations/connectors/github/config.json",
        "/integrations/connectors/discord/accounts.json",
        "/integrations/connectors/discord/config.json",
        "/integrations/connectors/discord/secrets.json",
        "/integrations/connectors/discord/.activity-control.lock",
        "/integrations/sessions/claude/",
    )
    missing = [entry for entry in entries if entry not in current.splitlines()]
    if missing:
        with path.open("a", encoding="utf-8") as stream:
            if current and not current.endswith("\n"):
                stream.write("\n")
            stream.write("\n".join(missing) + "\n")
