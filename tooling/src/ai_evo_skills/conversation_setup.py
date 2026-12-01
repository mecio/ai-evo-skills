"""Interactive first-run setup for the private Discord conversation bridge."""
from __future__ import annotations

import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Callable

from .conversation_identity import IdentityDirectory, _record
from .conversation_models import ConversationError
from .conversation_service import ConversationConfig
from .conversation_store import _private_directory, _write_json
from .discord_publisher import PublisherError, load_global_config, load_secrets
from .service_supervisor import ConversationLifecycle


class ConversationSetupError(RuntimeError):
    pass


Prompt = Callable[[str], str]
Probe = Callable[[tuple[str, ...], Path], str | None]


def _probe(command: tuple[str, ...], project: Path) -> str | None:
    try:
        result = subprocess.run(command, cwd=project, capture_output=True, text=True,
                                check=False, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return None
    value = result.stdout.strip()
    return value if result.returncode == 0 and value and "\n" not in value else None


def _ask(prompt: Prompt, label: str, default: str | None = None) -> str:
    suffix = f" [{default}]" if default else ""
    try:
        value = prompt(f"{label}{suffix}: ").strip()
    except (EOFError, KeyboardInterrupt) as exc:
        raise ConversationSetupError("setup cancelled before writing configuration") from exc
    result = value or default
    if not result:
        raise ConversationSetupError(f"{label} is required; no configuration was written")
    return result


def _catalog_default(project: Path, pattern: str) -> str | None:
    directory = project / ".ai-evo-prj" / "skills" / "catalog" / "commands"
    matches = sorted(path.name for path in directory.glob(pattern)
                     if (path / "SKILL.md").is_file())
    return matches[0] if len(matches) == 1 else None


def _script_default(project: Path) -> str | None:
    directory = project / ".ai-evo-prj" / "scripts"
    matches = sorted(path.name for path in directory.glob("*-supervisor-github-issue-workflow")
                     if path.is_file())
    return f"scripts/{matches[0]}" if len(matches) == 1 else None


def _preflight(root: Path) -> None:
    if importlib.util.find_spec("discord") is None:
        raise ConversationSetupError("Discord package is missing; run uv sync --frozen --extra discord --project .ai-evo")
    try:
        load_secrets(root)
        config = load_global_config(root / "discord" / "config.json")
    except (OSError, ValueError, ConversationError, PublisherError) as exc:
        raise ConversationSetupError(f"Discord publisher configuration is not ready: {exc}") from exc
    if not config or not config.get("enabled"):
        raise ConversationSetupError("Discord publisher is disabled; run workspace setup first")


def guided_setup(project: Path, root: Path, *, prompt: Prompt = input,
                 probe: Probe = _probe, start: bool = True) -> dict:
    """Create missing private files, validate existing ones, then optionally start the bridge."""
    _preflight(root)
    directory = root / "conversations"
    _private_directory(directory)
    config_path = directory / "config.json"
    identities_path = directory / "identities.json"
    created: list[str] = []

    if os.path.lexists(config_path):
        ConversationConfig.load(config_path)
    else:
        chat = _ask(prompt, "Read-only chat command", _catalog_default(project, "*-cmd-discuss-github-issue"))
        supervisor = _ask(prompt, "Supervisor command", _catalog_default(project, "*-cmd-supervise-github-issue-workflow"))
        adapter = _ask(prompt, "AI adapter (codex or claude)", "codex").lower()
        control = _ask(prompt, "Supervisor control script", _script_default(project))
        config = ConversationConfig(chat, supervisor, adapter, control)
        for command in (chat, supervisor):
            if not (project / ".ai-evo-prj" / "skills" / "catalog" / "commands" / command / "SKILL.md").is_file():
                raise ConversationSetupError(f"catalog command is missing: {command}")
        if not (project / ".ai-evo-prj" / control).is_file():
            raise ConversationSetupError(f"supervisor control script is missing: {control}")
        config_value = {"schema_version": 1, "chat_command": config.chat_command,
                        "supervisor_command": config.supervisor_command, "ai_adapter": config.ai_adapter,
                        "supervisor_control_script": config.supervisor_control_script}

    existing = IdentityDirectory.load(identities_path) if os.path.lexists(identities_path) else None
    if existing is None or not existing.developers:
        github = _ask(prompt, "GitHub login", probe(("gh", "api", "user", "--jq", ".login"), project))
        repository = _ask(prompt, "GitHub repository (owner/name)", probe(
            ("gh", "repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner"), project))
        email = _ask(prompt, "Git email", probe(("git", "config", "--get", "user.email"), project))
        name = _ask(prompt, "Display name", probe(("git", "config", "--get", "user.name"), project) or github)
        print("In Discord, enable Developer Mode, right-click your account and select Copy User ID.")
        discord_id = _ask(prompt, "Discord user ID")
        if not re.fullmatch(r"[0-9]{15,22}", discord_id):
            raise ConversationSetupError("Discord user ID must be the numeric ID copied from Discord")
        record = {"developer_id": github.lower(), "display_name": name, "github_login": github,
                  "git_emails": [email], "git_names": [name],
                  "external_accounts": [{"adapter": "discord", "external_user_id": discord_id}],
                  "role": "developer", "enabled": True, "can_create_issue": False,
                  "repository_allowlist": [repository]}
        IdentityDirectory((_record(record),))
        identity_value = {"schema_version": 1, "identities": [record]}

    launch = False
    if start:
        choice = _ask(prompt, "Start Discord conversation bridge now? (Y/n)", "Y").lower()
        if choice not in {"y", "yes", "n", "no"}:
            raise ConversationSetupError("answer Y or n to the start question")
        launch = choice in {"y", "yes"}

    # Validate all inputs before changing an existing configuration.
    if not os.path.lexists(config_path):
        _write_json(config_path, config_value)
        created.append("config.json")
    if existing is None or not existing.developers:
        _write_json(identities_path, identity_value)
        created.append("identities.json")
    ConversationConfig.load(config_path)
    IdentityDirectory.load(identities_path)

    status = "configured"
    if launch:
        lifecycle = ConversationLifecycle(root)
        if lifecycle.status()["status"] == "running":
            status = "running"
        else:
            lifecycle.start((sys.executable, "-m", "ai_evo_skills.cli"), project)
            status = "running"
    return {"status": status, "created": created,
            "publisher_command": ".ai-evo/bin/ai-evo-skills work discord run --interval 5 --max-backoff 60",
            "conversation_command": ".ai-evo/bin/ai-evo-skills work conversations status --adapter discord"}
