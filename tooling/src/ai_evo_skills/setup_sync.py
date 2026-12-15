"""Generic developer-local setup reconciliation."""
from __future__ import annotations

import json
import os
import re
import stat
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import yaml

from .discord_publisher import atomic_write_json, prepare_worklog_root, publisher_lock
from .connector_paths import (_ensure_private_directory, discord_directory, ensure_private_connector_ignores,
                              migrate_connector_directories)
from .integration_sessions import migrate_claude_sessions
from .worklog_paths import WorklogLayoutError, discover_issue_worklogs
from .conversation_models import ConversationError
from .conversation_progression import load_progression
from .yaml_loading import load_strict_yaml


SETUP_ID = re.compile(r"^[a-z][a-z0-9-]*$")
PROVIDERS = {"discord-publisher"}
DISCORD_GUIDE = ".ai-evo/docs/discord-publisher.md#discord-bot-token"
DISCORD_ENCRYPTED_GUIDE = ".ai-evo/docs/discord-publisher.md#encrypted-copies-for-git"


class SetupSyncError(RuntimeError):
    pass


@dataclass(frozen=True)
class SetupRequirement:
    id: str
    required: bool = False


@dataclass
class SetupResult:
    id: str
    status: str
    message: str
    guide: str | None = None
    actions: list[str] = field(default_factory=list)


@dataclass
class SetupReport:
    results: list[SetupResult]
    prerequisites: list[SetupResult] = field(default_factory=list)

    @property
    def exit_code(self) -> int:
        all_results = [*self.prerequisites, *self.results]
        if any(result.status == "invalid" for result in all_results):
            return 1
        if any(result.status == "missing" for result in all_results):
            return 2
        return 0


def _prerequisites(workspace: Path) -> list[SetupResult]:
    """Prepare safe local structure and report the remaining first-run actions."""
    results: list[SetupResult] = []
    engine = workspace / ".ai-evo"
    if not (engine.is_dir() and (engine / "bin/ai-evo-skills").is_file()):
        results.append(SetupResult("core", "missing", "Link a valid AI Evo core checkout as .ai-evo, then run core install",
                                   ".ai-evo/docs/first-skill.md#install-and-initialize"))
    else:
        results.append(SetupResult("core", "ready", "Core checkout is linked"))
    project = workspace / ".ai-evo-prj"
    config = workspace / ".ai-evo-skills.yaml"
    manifest = project / "setup.yaml"
    if not (project.is_dir() and config.is_file() and manifest.is_file()):
        results.append(SetupResult("project", "missing", "Run workspace init with a namespace and adapter, or repair its incomplete project files",
                                   ".ai-evo/docs/project-setup.md#initialization-details"))
    else:
        results.append(SetupResult("project", "ready", "Project catalog and configuration are present"))
    index = project / "skills/config/conversations.yaml"
    if os.path.lexists(index):
        progression = project / "skills/config/progression.yaml"
        if index.is_symlink() or not index.is_file():
            results.append(SetupResult("progression", "invalid", "Conversation index must be a regular project file",
                                       ".ai-evo/docs/conversation-channels.md#setup"))
        elif not os.path.lexists(progression):
            results.append(SetupResult("progression", "missing", "Define the project's station progression in skills/config/progression.yaml",
                                       ".ai-evo/docs/conversation-channels.md#catalog-skill-routing"))
        else:
            try:
                load_progression(workspace)
            except ConversationError as exc:
                results.append(SetupResult("progression", "invalid", str(exc),
                                           ".ai-evo/docs/conversation-channels.md#catalog-skill-routing"))
            else:
                results.append(SetupResult("progression", "ready", "Project station progression is valid"))
    work = workspace / ".ai-evo-work"
    if results[1].status != "ready":
        results.append(SetupResult("work", "missing", "Initialize the project before preparing developer work state",
                                   ".ai-evo/docs/project-setup.md#initialization-details"))
        return results
    if os.path.lexists(work) and not work.is_dir():
        results.append(SetupResult("work", "invalid", ".ai-evo-work must be a directory or a link to one",
                                   ".ai-evo/docs/project-setup.md#layout-and-shared-worktrees"))
        return results
    ignore = workspace / ".gitignore"
    if os.path.lexists(ignore) and (ignore.is_symlink() or not ignore.is_file()):
        results.append(SetupResult("work", "invalid", "Application .gitignore is not a regular file",
                                   ".ai-evo/docs/project-setup.md#layout-and-shared-worktrees"))
        return results
    if os.path.lexists(work):
        tracked = subprocess.run(("git", "ls-files", "--", ".ai-evo-work"), cwd=workspace,
                                 capture_output=True, text=True, check=False)
        if tracked.returncode == 0 and tracked.stdout.strip():
            results.append(SetupResult("work", "invalid", "Developer work files are tracked by the application repository; remove them from its Git index",
                                       ".ai-evo/docs/project-setup.md#layout-and-shared-worktrees"))
            return results
    actions: list[str] = []
    if not os.path.lexists(work):
        work.mkdir(mode=0o700)
        actions.append("created .ai-evo-work with mode 0700")
    content = ignore.read_text(encoding="utf-8") if ignore.exists() else ""
    if ".ai-evo-work" not in content.splitlines():
        with ignore.open("a", encoding="utf-8") as stream:
            stream.write(("\n" if content and not content.endswith("\n") else "") + ".ai-evo-work\n")
        actions.append("ignored .ai-evo-work in application .gitignore")
    results.append(SetupResult("work", "fixed" if actions else "ready",
                               "Developer work area is present and ignored", actions=actions))
    if index.is_file() and (workspace / ".ai-evo/bin/ai-evo-skills").is_file():
        try:
            settings = load_strict_yaml(index.read_text())
            if isinstance(settings, dict) and "wip_adoption" in settings.get("handoffs", {}):
                from .human_confirmation_setup import install
                targets = load_strict_yaml(config.read_text()).get("targets", [])
                adapters = sorted({target.get("adapter") for target in targets
                                   if target.get("enabled", True) and target.get("adapter") in {"codex", "claude"}})
                changed = install(workspace, adapters)
                results.append(SetupResult("human-input", "fixed" if changed else "ready",
                                           "Native human confirmation MCP settings are registered", actions=changed))
        except (ConversationError, OSError, ValueError, TypeError, yaml.YAMLError) as exc:
            results.append(SetupResult("human-input", "invalid", str(exc)))
    return results


def workspace_root(start: Path) -> Path:
    current = start.resolve()
    for candidate in (current, *current.parents):
        marker = candidate / ".ai-evo"
        if marker.is_dir() or marker.is_symlink():
            return candidate
        if os.path.lexists(candidate / ".git"):
            break
    raise SetupSyncError(
        "current path is not inside an AI Evo application worktree; "
        "run setup-sync from the project root or one of its ordinary subdirectories, not from inside .ai-evo"
    )


def load_requirements(workspace: Path) -> list[SetupRequirement]:
    path = workspace / ".ai-evo-prj" / "setup.yaml"
    if not os.path.lexists(path):
        return []
    try:
        metadata = path.lstat()
        if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISREG(metadata.st_mode):
            raise SetupSyncError(f"{path}: setup manifest must be a regular file")
        value = load_strict_yaml(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise SetupSyncError(f"{path}: cannot read setup manifest: {exc}") from exc
    if not isinstance(value, dict) or set(value) != {"version", "setups"} or value.get("version") != "1.0":
        raise SetupSyncError(f"{path}: expected version 1.0 and setups")
    items = value.get("setups")
    if not isinstance(items, list):
        raise SetupSyncError(f"{path}: setups must be a list")
    requirements: list[SetupRequirement] = []
    for index, item in enumerate(items):
        if (not isinstance(item, dict) or set(item) != {"id", "required"}
                or not isinstance(item.get("id"), str) or not SETUP_ID.fullmatch(item["id"])
                or type(item.get("required")) is not bool):
            raise SetupSyncError(f"{path}: setups[{index}] must contain id and boolean required")
        if item["id"] not in PROVIDERS:
            raise SetupSyncError(f"{path}: unknown setup provider {item['id']!r}")
        requirements.append(SetupRequirement(item["id"], item["required"]))
    ids = [item.id for item in requirements]
    if len(ids) != len(set(ids)):
        raise SetupSyncError(f"{path}: setup ids must be unique")
    return requirements


def _discord_detected(workspace: Path) -> bool:
    root = workspace / ".ai-evo-work"
    if not os.path.lexists(root):
        return False
    if any(os.path.lexists(discord_directory(root) / name) for name in (
        "secrets.json", "config.json", "secrets.json.enc", "config.json.enc"
    )):
        return True
    try:
        issues = discover_issue_worklogs(root)
    except WorklogLayoutError as exc:
        raise SetupSyncError(str(exc)) from exc
    for issue in issues:
        if os.path.lexists(issue.path / "discord" / "state.json"):
            return True
    return False


def requested_setups(workspace: Path, selected: set[str] | None = None) -> list[SetupRequirement]:
    selected = selected or set()
    declared = load_requirements(workspace)
    by_id = {item.id: item for item in declared}
    detected = _discord_detected(workspace)
    if detected or "discord-publisher" in selected:
        by_id.setdefault("discord-publisher", SetupRequirement("discord-publisher", False))
    return [item for item in by_id.values() if item.required or item.id in selected
            or item.id == "discord-publisher" and detected]


def _discord_inspect(workspace: Path) -> SetupResult:
    directory = discord_directory(workspace / ".ai-evo-work")
    parent = directory.parent
    if (parent.name == "connectors" and os.path.lexists(parent)
            and (parent.is_symlink() or not parent.is_dir())):
        return SetupResult("discord-publisher", "invalid", "Connector directory is not a real directory",
                           DISCORD_GUIDE)
    integration = parent.parent
    if (integration.name == "integrations" and os.path.lexists(integration)
            and (integration.is_symlink() or not integration.is_dir())):
        return SetupResult("discord-publisher", "invalid", "Integration directory is not a real directory",
                           DISCORD_GUIDE)
    path = directory / "secrets.json"
    if not os.path.lexists(path):
        if os.path.lexists(directory / "secrets.json.enc"):
            return SetupResult("discord-publisher", "missing", "Encrypted Discord files need config decrypt",
                               DISCORD_ENCRYPTED_GUIDE)
        return SetupResult("discord-publisher", "missing", "Discord bot token is not configured", DISCORD_GUIDE)
    if directory.is_symlink() or not directory.is_dir():
        return SetupResult("discord-publisher", "invalid", "Discord secrets directory is not a real directory", DISCORD_GUIDE)
    if path.is_symlink() or not path.is_file():
        return SetupResult("discord-publisher", "invalid", "Discord secrets file is not a regular file", DISCORD_GUIDE)
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return SetupResult("discord-publisher", "invalid", f"Discord secrets contain invalid JSON: {exc}", DISCORD_GUIDE)
    if not isinstance(value, dict) or set(value) != {"schema_version", "bot_token"} or value.get("schema_version") != 1:
        return SetupResult("discord-publisher", "invalid", "Discord secrets have an invalid schema", DISCORD_GUIDE)
    token = value.get("bot_token")
    if token is None or token == "":
        return SetupResult("discord-publisher", "missing", "Discord bot token is not configured", DISCORD_GUIDE)
    if not isinstance(token, str) or len(token) > 300 or "\n" in token or "\r" in token:
        return SetupResult("discord-publisher", "invalid", "Discord bot token is invalid", DISCORD_GUIDE)
    if (directory.stat().st_mode & 0o077 or path.stat().st_mode & 0o077
            or parent.name == "connectors" and parent.stat().st_mode & 0o077
            or integration.name == "integrations" and integration.stat().st_mode & 0o077):
        return SetupResult("discord-publisher", "repairable", "Discord secret permissions need repair", DISCORD_GUIDE)
    return SetupResult("discord-publisher", "ready", "Discord credentials are configured")


def _discord_sync(workspace: Path) -> SetupResult:
    root = prepare_worklog_root(workspace)
    ensure_private_connector_ignores(root)
    directory = discord_directory(root)
    actions: list[str] = []
    if os.path.lexists(root / "discord") or os.path.lexists(root / "connectors"):
        for moved in migrate_connector_directories(root):
            actions.append(f"moved connector files to {root / moved}")
        directory = discord_directory(root)
    if not os.path.lexists(directory):
        try:
            parent = directory.parent
            if parent.name == "connectors":
                _ensure_private_directory(parent.parent)
            _ensure_private_directory(parent)
            directory.mkdir(mode=0o700)
            actions.append(f"created {directory}")
        except FileExistsError:
            pass
    if directory.is_symlink() or not directory.is_dir():
        return SetupResult("discord-publisher", "invalid", "Discord secrets directory is not a real directory",
                           DISCORD_GUIDE, actions)
    parent = directory.parent
    if parent.name == "connectors":
        if parent.is_symlink() or not parent.is_dir():
            return SetupResult("discord-publisher", "invalid", "Connector directory is not a real directory",
                               DISCORD_GUIDE, actions)
        if parent.stat().st_mode & 0o777 != 0o700:
            parent.chmod(0o700)
            actions.append(f"set mode 0700 on {parent}")
        integration = parent.parent
        if integration.name == "integrations":
            if integration.is_symlink() or not integration.is_dir():
                return SetupResult("discord-publisher", "invalid", "Integration directory is not a real directory",
                                   DISCORD_GUIDE, actions)
            if integration.stat().st_mode & 0o777 != 0o700:
                integration.chmod(0o700)
                actions.append(f"set mode 0700 on {integration}")
    with publisher_lock(root):
        if directory.stat().st_mode & 0o777 != 0o700:
            directory.chmod(0o700)
            actions.append(f"set mode 0700 on {directory}")
        path = directory / "secrets.json"
        if not os.path.lexists(path):
            if os.path.lexists(directory / "secrets.json.enc"):
                return SetupResult("discord-publisher", "missing", "Encrypted Discord files need config decrypt",
                                   DISCORD_ENCRYPTED_GUIDE, actions)
            atomic_write_json(path, {"schema_version": 1, "bot_token": None})
            actions.append(f"created {path} with mode 0600")
        elif path.is_symlink() or not path.is_file():
            return SetupResult("discord-publisher", "invalid", "Discord secrets file is not a regular file",
                               DISCORD_GUIDE, actions)
        elif path.stat().st_mode & 0o777 != 0o600:
            path.chmod(0o600)
            actions.append(f"set mode 0600 on {path}")
    result = _discord_inspect(workspace)
    result.actions = actions
    if result.status == "ready" and actions:
        result.status = "fixed"
    return result


def _inspect(workspace: Path, setup_id: str) -> SetupResult:
    if setup_id == "discord-publisher":
        return _discord_inspect(workspace)
    raise SetupSyncError(f"unknown setup provider {setup_id!r}")


def _sync(workspace: Path, setup_id: str) -> SetupResult:
    if setup_id == "discord-publisher":
        return _discord_sync(workspace)
    raise SetupSyncError(f"unknown setup provider {setup_id!r}")


Decision = Callable[[SetupRequirement, SetupResult], str]


def synchronize(start: Path, *, skipped: set[str] | None = None,
                selected: set[str] | None = None,
                decide: Decision | None = None) -> SetupReport:
    workspace = workspace_root(start)
    selected = selected or set()
    skipped = skipped or set()
    unknown = sorted((skipped | selected) - PROVIDERS)
    if unknown:
        raise SetupSyncError("unknown setup provider: " + ", ".join(unknown))
    if overlap := selected & skipped:
        raise SetupSyncError("setup provider cannot be selected and skipped: " + ", ".join(sorted(overlap)))
    prerequisites = _prerequisites(workspace)
    if any(item.status in {"missing", "invalid"} for item in prerequisites):
        return SetupReport([], prerequisites)
    session_migrated = False
    worklog = workspace / ".ai-evo-work"
    if os.path.lexists(worklog / "claude-activity"):
        session_migrated = migrate_claude_sessions(worklog.resolve(strict=True))
    requirements = requested_setups(workspace, selected)
    requested_ids = {item.id for item in requirements}
    requirements.extend(SetupRequirement(setup_id, False) for setup_id in sorted(skipped - requested_ids))
    results: list[SetupResult] = ([SetupResult("claude-sessions", "fixed", "Claude sessions use integrations/sessions/claude",
                                                actions=["moved claude-activity to integrations/sessions/claude"])]
                                  if session_migrated else [])
    for requirement in requirements:
        if requirement.id in skipped and requirement.required:
            raise SetupSyncError(f"required setup {requirement.id!r} cannot be skipped")
        if requirement.id in skipped:
            results.append(SetupResult(requirement.id, "skipped", "skipped for this run"))
            continue
        current = _inspect(workspace, requirement.id)
        if current.status == "ready":
            if (requirement.id == "discord-publisher"
                    and (os.path.lexists(workspace / ".ai-evo-work" / "discord")
                         or os.path.lexists(workspace / ".ai-evo-work" / "connectors"))):
                results.append(_sync(workspace, requirement.id))
            else:
                results.append(current)
            continue
        if current.status == "repairable":
            results.append(_sync(workspace, requirement.id))
            continue
        decision = decide(requirement, current) if decide is not None and not requirement.required else "instructions"
        if decision == "skip":
            if requirement.required:
                raise SetupSyncError(f"required setup {requirement.id!r} cannot be skipped")
            results.append(SetupResult(requirement.id, "skipped", "skipped for this run"))
        elif decision == "instructions":
            results.append(_sync(workspace, requirement.id))
        elif decision == "stop":
            results.append(current)
        else:
            raise SetupSyncError(f"invalid setup decision {decision!r}")
    return SetupReport(results, prerequisites)


def render_report(report: SetupReport) -> str:
    if not report.results and not report.prerequisites:
        return "READY    no local setup is required\n"
    lines: list[str] = []
    for result in [*report.prerequisites, *report.results]:
        for action in result.actions:
            lines.append(f"FIXED    {action}")
        lines.append(f"{result.status.upper():<9}{result.id}: {result.message}")
        if result.guide and result.status in {"missing", "invalid"}:
            lines.append(f"GUIDE    {result.guide}")
    if report.exit_code == 0:
        lines.append("READY    local setup is sufficient; analysis may continue")
    elif report.exit_code == 2:
        lines.append("INCOMPLETE complete the indicated guide section and run setup-sync again")
    else:
        lines.append("ERROR    local setup is invalid")
    return "\n".join(lines) + "\n"
