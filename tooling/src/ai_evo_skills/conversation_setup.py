"""Interactive first-run setup for the private Discord conversation bridge."""
from __future__ import annotations

import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Callable

import yaml

from .conversation_identity import IdentityDirectory, _record
from .conversation_models import ConversationError
from .conversation_service import ConversationConfig
from .conversation_store import _private_directory, _write_json
from .discord_publisher import PublisherError, load_global_config, load_secrets
from .service_supervisor import ConversationLifecycle
from .yaml_loading import load_strict_yaml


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


def _catalog_commands(project: Path) -> tuple[str, str, str]:
    """Resolve the catalog-owned conversation roles without developer input."""
    catalog = project / ".ai-evo-prj" / "skills"
    index = catalog / "config" / "conversations.yaml"
    try:
        if index.is_symlink() or not index.is_file() or index.stat().st_size > 64 * 1024:
            raise ConversationSetupError(
                f"catalog conversation index is missing or unsafe: {index}; "
                "ask the catalog maintainer to provide skills/config/conversations.yaml")
        value = load_strict_yaml(index.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise ConversationSetupError(f"cannot read catalog conversation index: {index}: {exc}") from exc
    if (not isinstance(value, dict) or set(value) != {"schema_version", "commands", "supervisor_control_script"}
            or type(value["schema_version"]) is not int or value["schema_version"] != 1
            or not isinstance(value["commands"], dict)
            or set(value["commands"]) != {"issue_discussion", "issue_supervision"}):
        raise ConversationSetupError(f"invalid catalog conversation index: {index}")
    chat = value["commands"]["issue_discussion"]
    supervisor = value["commands"]["issue_supervision"]
    control = value["supervisor_control_script"]
    if (not all(isinstance(name, str) and re.fullmatch(r"[a-z][a-z0-9-]{2,127}", name)
                for name in (chat, supervisor)) or chat == supervisor
            or not isinstance(control, str)
            or not re.fullmatch(r"scripts/[A-Za-z0-9_.-]+", control)):
        raise ConversationSetupError(f"invalid conversation command or script reference in {index}")
    commands = catalog / "catalog" / "commands"
    for role, name in (("issue_discussion", chat), ("issue_supervision", supervisor)):
        skill = commands / name / "SKILL.md"
        if skill.is_symlink() or not skill.is_file():
            raise ConversationSetupError(f"catalog command for {role} is missing: {skill}")
    skill = commands / chat / "SKILL.md"
    try:
        body = skill.read_text(encoding="utf-8")
        blocks = re.findall(r"```yaml ai-evo-interface\n(.*?)\n```", body, re.S)
        interface = load_strict_yaml(blocks[0]) if len(blocks) == 1 else None
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise ConversationSetupError(f"cannot read discussion command policy: {skill}: {exc}") from exc
    policy = interface.get("execution-policy") if isinstance(interface, dict) else None
    if (not isinstance(policy, dict) or policy.get("workspace") != "read-only"
            or policy.get("network") != "disabled" or policy.get("capabilities")):
        raise ConversationSetupError(f"issue_discussion must be read-only, offline, and capability-free: {skill}")
    script = project / ".ai-evo-prj" / control
    if script.is_symlink() or not script.is_file() or not os.access(script, os.X_OK):
        raise ConversationSetupError(f"catalog supervisor control script is unavailable: {script}")
    return chat, supervisor, control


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
        chat, supervisor, control = _catalog_commands(project)
        adapter = _ask(prompt, "AI adapter (codex or claude)", "codex").lower()
        config = ConversationConfig(chat, supervisor, adapter, control)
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
