"""Interactive first-run setup for the private Discord conversation bridge."""
from __future__ import annotations

import importlib.util
import os
import re
import stat
import subprocess
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Callable

import yaml

from .conversation_identity import IdentityDirectory, _record
from .connector_paths import discord_directory
from .connector_identities import (connector_identities_present, identity_value as export_identity_value,
                                   migrate_connector_layout, write_connector_identities)
from .conversation_models import ConversationError
from .conversation_progression import load_progression
from .conversation_model_routing import (ADAPTERS, ModelRouting,
                                         ensure_default as ensure_model_routing_default, routing_path)
from .conversation_service import ConversationConfig
from .conversation_oracle import load_policy as load_next_step_oracle_policy
from .conversation_store import _private_directory, _read_json, _write_json
from .discord_publisher import PublisherError, load_global_config, load_secrets
from .service_supervisor import ConversationLifecycle
from .worklog_paths import WorklogLayoutError, discover_issue_worklogs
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


def _replace_primary(previous: list[str], value: str) -> list[str]:
    return [value, *(item for item in previous[1:] if item != value)] if previous else [value]


def _catalog_commands(project: Path) -> tuple[str, str, str]:
    """Resolve the catalog-owned conversation roles without developer input."""
    catalog = project / ".ai-evo-prj" / "skills"
    index = catalog / "config" / "conversations.yaml"
    try:
        load_progression(project)
    except ConversationError as exc:
        raise ConversationSetupError(str(exc)) from exc
    try:
        if index.is_symlink() or not index.is_file() or index.stat().st_size > 64 * 1024:
            raise ConversationSetupError(
                f"catalog conversation index is missing or unsafe: {index}; "
                "ask the catalog maintainer to provide skills/config/conversations.yaml")
        value = load_strict_yaml(index.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise ConversationSetupError(f"cannot read catalog conversation index: {index}: {exc}") from exc
    required = {"schema_version", "commands", "supervisor_control_script"}
    optional = {"context_probe_script", "context_probe_protocol", "handoffs"}
    if (not isinstance(value, dict) or not required <= set(value)
            or set(value) - required - optional
            or ("context_probe_script" in value) != ("context_probe_protocol" in value)
            or type(value["schema_version"]) is not int or value["schema_version"] != 1
            or not isinstance(value["commands"], dict)
            or not {"issue_discussion", "issue_supervision"} <= set(value["commands"])
            or set(value["commands"]) - {"issue_discussion", "issue_supervision", "project_discussion"}):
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
    handoffs = value.get("handoffs", {})
    if not isinstance(handoffs, dict) or set(handoffs) - {"implementation_plan", "plan_validation", "plan_revision", "plan_revision_choices", "plan_revision_preflight", "plan_revision_base", "plan_revision_apply", "issue_base_record", "remote_effect_questions", "sync_base", "recipe_journal_recovery", "issue_refinement", "wip_adoption", "ordinary_resume_recipe", "plan_content_preflight", "next_step_oracle", "investigation_resolution", "implementation_recovery", "implementation_recovery_recipe", "workflow_actions"}:
        raise ConversationSetupError(f"invalid catalog handoff mapping in {index}")
    for role, entry in handoffs.items():
        if role == 'next_step_oracle':
            try:
                load_next_step_oracle_policy(project)
            except ConversationError as exc:
                raise ConversationSetupError(str(exc)) from exc
            continue
        if role == 'remote_effect_questions':
            from .remote_effect_presentation import from_catalog
            try:
                from_catalog(project, None)
            except (ValueError, OSError) as exc:
                raise ConversationSetupError(f'invalid remote-effect questions: {exc}') from exc
            continue
        if role in {"investigation_resolution", "implementation_recovery", "workflow_actions", "sync_base", "recipe_journal_recovery", "wip_adoption", "plan_content_preflight", "plan_validation", "plan_revision_choices", "plan_revision_preflight", "plan_revision_base", "plan_revision_apply"} or (role == "implementation_plan" and
                                         isinstance(entry, dict) and entry.get("kind") == "local-script"):
            if (not isinstance(entry, dict) or set(entry) != {"kind", "path", "protocol"}
                    or entry.get("kind") != "local-script" or type(entry.get("protocol")) is not int
                    or entry["protocol"] != 1 or not isinstance(entry.get("path"), str)
                    or not re.fullmatch(r"scripts/[A-Za-z0-9_.-]+", entry["path"])):
                raise ConversationSetupError(f"invalid catalog handoff mapping for {role}")
            target = project / ".ai-evo-prj" / entry["path"]
            scripts = project / ".ai-evo-prj/scripts"
            if (scripts.is_symlink() or target.is_symlink() or not target.is_file()
                    or not stat.S_ISREG(target.stat().st_mode) or not os.access(target, os.X_OK)
                    or target.resolve().parent != scripts.resolve()):
                raise ConversationSetupError(f"catalog handoff for {role} is missing or unsafe")
            continue
        if not isinstance(entry, dict) or set(entry) != {"kind", "name"}:
            raise ConversationSetupError(f"invalid catalog handoff mapping for {role}")
        kind, name = entry["kind"], entry["name"]
        if (not isinstance(kind, str) or kind not in {"recipe", "cmd"}
                or not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9-]{2,127}", name)):
            raise ConversationSetupError(f"invalid catalog handoff mapping for {role}")
        collections = ("catalog/recipes", "custom/recipes") if kind == "recipe" else ("catalog/commands",)
        if not any((not (catalog / collection / name / "SKILL.md").is_symlink()
                    and (catalog / collection / name / "SKILL.md").is_file())
                   for collection in collections):
            raise ConversationSetupError(f"catalog handoff for {role} is missing: {name}")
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
    if "context_probe_script" in value:
        probe_script = value["context_probe_script"]
        if (type(value["context_probe_protocol"]) is not int or value["context_probe_protocol"] != 1
                or not isinstance(probe_script, str)
                or not re.fullmatch(r"scripts/[A-Za-z0-9_.-]+", probe_script)):
            raise ConversationSetupError(f"invalid catalog context probe reference in {index}")
        probe_path = project / ".ai-evo-prj" / probe_script
        if probe_path.is_symlink() or not probe_path.is_file() or not os.access(probe_path, os.X_OK):
            raise ConversationSetupError(f"catalog context probe is unavailable: {probe_path}")
    project_chat = value["commands"].get("project_discussion")
    if project_chat is not None:
        if not isinstance(project_chat, str) or not re.fullmatch(r"[a-z][a-z0-9-]{2,127}", project_chat):
            raise ConversationSetupError("invalid project_discussion command")
        skill = commands / project_chat / "SKILL.md"
        if skill.is_symlink() or not skill.is_file():
            raise ConversationSetupError("project_discussion command is missing")
        blocks = re.findall(r"```yaml ai-evo-interface\n(.*?)\n```", skill.read_text(), re.S)
        interface = load_strict_yaml(blocks[0]) if len(blocks) == 1 else {}
        policy = interface.get("execution-policy", {}) if isinstance(interface, dict) else {}
        if (not isinstance(policy, dict) or policy.get("workspace") != "read-only" or policy.get("network") != "disabled"
                or policy.get("capabilities")):
            raise ConversationSetupError("project_discussion must be read-only, offline, and capability-free")
    return chat, supervisor, control


def _preflight(project: Path, root: Path) -> None:
    if importlib.util.find_spec("discord") is None:
        command = ("uv", "sync", "--frozen", "--extra", "discord", "--project", str(project / ".ai-evo"))
        try:
            result = subprocess.run(command, cwd=project, check=False)
        except OSError as exc:
            raise ConversationSetupError(f"cannot install Discord support: {exc}; install uv and retry") from exc
        if result.returncode != 0 or importlib.util.find_spec("discord") is None:
            raise ConversationSetupError(
                "Discord support could not be installed in .ai-evo. "
                "Resolve the uv error above, then retry work conversations setup or start"
            )
    try:
        load_secrets(root)
        config = load_global_config(discord_directory(root) / "config.json")
    except (OSError, ValueError, ConversationError, PublisherError) as exc:
        raise ConversationSetupError(f"Discord publisher configuration is not ready: {exc}") from exc
    if not config or not config.get("enabled"):
        raise ConversationSetupError("Discord publisher is disabled; run workspace setup first")


def _repair_conversation_permissions(root: Path) -> None:
    """Make existing conversation files private before the bridge reads them."""
    def visit(path: Path, parent: int | None = None) -> None:
        try:
            descriptor = os.open(path.name if parent is not None else path,
                                 os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
        except OSError as exc:
            raise ConversationSetupError(f"cannot repair conversation permissions at {path}: {exc}") from exc
        try:
            try:
                if os.fstat(descriptor).st_mode & 0o077:
                    os.fchmod(descriptor, 0o700)
                with os.scandir(descriptor) as entries:
                    for entry in entries:
                        child = path / entry.name
                        mode = entry.stat(follow_symlinks=False).st_mode
                        if stat.S_ISDIR(mode):
                            visit(child, descriptor)
                        elif stat.S_ISREG(mode):
                            try:
                                file_descriptor = os.open(entry.name,
                                                          os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                                                          dir_fd=descriptor)
                                try:
                                    opened = os.fstat(file_descriptor)
                                    if not stat.S_ISREG(opened.st_mode):
                                        raise ConversationSetupError(f"unsafe conversation state file: {child}")
                                    if opened.st_mode & 0o077:
                                        os.fchmod(file_descriptor, 0o600)
                                finally:
                                    os.close(file_descriptor)
                            except OSError as exc:
                                raise ConversationSetupError(
                                    f"cannot repair conversation permissions at {child}: {exc}") from exc
                        else:
                            raise ConversationSetupError(f"unsafe conversation state path: {child}")
            except OSError as exc:
                raise ConversationSetupError(f"cannot repair conversation permissions at {path}: {exc}") from exc
        finally:
            os.close(descriptor)

    try:
        worklogs = discover_issue_worklogs(root)
    except WorklogLayoutError as exc:
        raise ConversationSetupError(f"cannot inspect conversation worklogs: {exc}") from exc
    paths = [root / "conversations", root / "issue-project", *(worklog.path / "conversations"
                                       for worklog in worklogs if worklog.active)]
    for path in paths:
        if not os.path.lexists(path):
            continue
        visit(path)


def _setup_project_conversation(root: Path, config_path: Path) -> None:
    """Provision project storage and reconcile a single Discord thread on every setup."""
    from .discord_client import DiscordRestClient
    from .project_conversation import ProjectConversationStore

    config = ConversationConfig.load(config_path)
    if config.project_chat_command is None:
        return
    store = ProjectConversationStore(root)
    with store.locked():
        legacy = root / "conversations" / "issue-project"
        if legacy.exists():
            if legacy.is_symlink() or store.state_dir.exists():
                raise ConversationSetupError("conflicting project conversation storage")
            legacy.rename(store.state_dir)
        _private_directory(store.state_dir)
        metadata_path = store.project_dir / "project-metadata.json"
        metadata = _read_json(metadata_path)
        publisher = load_global_config(discord_directory(root) / "config.json")
        if not publisher or not publisher["enabled"]:
            raise ConversationSetupError("Discord publisher must be enabled for project setup")
        parent = publisher["channel_id"]
        if metadata and (metadata.get("repository") != config.project_repository
                         or metadata.get("channel_id") != parent):
            raise ConversationSetupError("project conversation belongs to another repository or channel")
        client = DiscordRestClient(load_secrets(root)["bot_token"])
        thread_id = config.project_thread_id or (metadata or {}).get("thread_id")
        if thread_id:
            thread = client.get_thread(thread_id)
        else:
            found = client.find_threads(parent, "issue-project")
            if len(found) > 1:
                raise ConversationSetupError("multiple issue-project threads; configure project_thread_id")
            thread = found[0] if found else client.create_thread(
                parent, "issue-project", "Project discussion. Use !context to select a checkout and !help for help.")
        if thread["parent_id"] != parent or thread["locked"]:
            raise ConversationSetupError("project thread is locked or belongs to another channel")
        if thread["archived"]:
            thread = client.set_thread_state(thread["id"], archived=False, locked=False)
        _write_json(metadata_path, {"schema_version": 1, "scope": "project",
            "repository": config.project_repository, "channel_id": parent, "thread_id": thread["id"]})
        value = _read_json(config_path)
        value["project_thread_id"] = thread["id"]
        _write_json(config_path, value)
    # Start recovery from thread creation, so messages arriving before bridge startup
    # are not discarded by the usual first-connection baseline.
    if store.inbound_cursor("discord", thread["id"]) is None:
        store.advance_inbound_cursor("discord", thread["id"], thread["id"])


def guided_setup(project: Path, root: Path, *, prompt: Prompt = input,
                 probe: Probe = _probe, start: bool = True,
                 confirm_start: bool = True, override: bool = False) -> dict:
    """Create missing private files, validate existing ones, then optionally start the bridge."""
    _preflight(project, root)
    _repair_conversation_permissions(root)
    directory = root / "conversations"
    _private_directory(directory)
    config_path = directory / "config.json"
    identities_path = directory / "identities.json"
    created: list[str] = []
    updated: list[str] = []
    if override and ConversationLifecycle(root).status(repair_permissions=True)["status"] == "running":
        raise ConversationSetupError("stop the Discord conversation bridge before overriding its configuration")
    if (os.path.lexists(identities_path) or os.path.lexists(identities_path.with_name("identities.json.enc"))
            or os.path.lexists(root / "discord") or os.path.lexists(root / "connectors")):
        if ConversationLifecycle(root).status(repair_permissions=True)["status"] == "running":
            raise ConversationSetupError("stop the Discord conversation bridge before migrating connectors")
        try:
            updated.extend(migrate_connector_layout(root))
        except ConversationError as exc:
            raise ConversationSetupError(str(exc)) from exc

    current_config = ConversationConfig.load(config_path) if os.path.lexists(config_path) else None
    if current_config is None or override:
        chat, supervisor, control = _catalog_commands(project)
        adapter = _ask(prompt, "AI adapter (codex or claude)",
                       current_config.ai_adapter if current_config else "codex").lower()
        optional = ({key: value for key, value in asdict(current_config).items()
                     if key not in {"chat_command", "supervisor_command", "ai_adapter",
                                    "supervisor_control_script"} and value is not None}
                    if current_config else {})
        index = load_strict_yaml((project / ".ai-evo-prj/skills/config/conversations.yaml").read_text())
        project_chat = index["commands"].get("project_discussion")
        if project_chat:
            optional["project_chat_command"] = project_chat
            optional["project_repository"] = _ask(prompt, "Project repository (owner/name)",
                optional.get("project_repository") or optional.get("creation_repository"))
        else:
            for key in ("project_chat_command", "project_repository", "project_thread_id"):
                optional.pop(key, None)
        config = ConversationConfig(chat, supervisor, adapter, control, **optional)
        config_value = {"schema_version": 1, **{key: value for key, value in asdict(config).items()
                                                if value is not None}}

    existing = (IdentityDirectory.load(identities_path)
                if os.path.lexists(identities_path) or connector_identities_present(root) else None)
    change_identity = existing is None or not existing.developers
    if override and not change_identity:
        choice = _ask(prompt, "Update your Discord identity? (y/N)", "N").lower()
        if choice not in {"y", "yes", "n", "no"}:
            raise ConversationSetupError("answer y or N to the identity question")
        change_identity = choice in {"y", "yes"}
    if change_identity:
        identity_data = export_identity_value(existing) if existing else {"schema_version": 1, "identities": []}
        records = identity_data["identities"]
        suggested_login = probe(("gh", "api", "user", "--jq", ".login"), project)
        if not suggested_login and existing and len(existing.developers) == 1:
            suggested_login = existing.developers[0].github_login
        github = _ask(prompt, "GitHub login", suggested_login)
        current = next((item for item in records if item["github_login"].casefold() == github.casefold()), None)
        repository = _ask(prompt, "GitHub repository (owner/name)",
                          current["repository_allowlist"][0] if current else probe(
                              ("gh", "repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner"), project))
        email = _ask(prompt, "Git email", current["git_emails"][0] if current and current["git_emails"] else
                     probe(("git", "config", "--get", "user.email"), project))
        name = _ask(prompt, "Display name", current["display_name"] if current else
                    probe(("git", "config", "--get", "user.name"), project) or github)
        accounts = current["external_accounts"] if current else []
        previous_id = next((item["external_user_id"] for item in accounts if item["adapter"] == "discord"), None)
        print("In Discord, enable Developer Mode, right-click your account and select Copy User ID.")
        discord_id = _ask(prompt, "Discord user ID", previous_id)
        if not re.fullmatch(r"[0-9]{15,22}", discord_id):
            raise ConversationSetupError("Discord user ID must be the numeric ID copied from Discord")
        discord_accounts = [item for item in accounts if item["adapter"] == "discord"]
        record = {"developer_id": current["developer_id"] if current else github.lower(),
                  "display_name": name, "github_login": github,
                  "git_emails": _replace_primary(current["git_emails"] if current else [], email),
                  "git_names": _replace_primary(current["git_names"] if current else [], name),
                  "external_accounts": [*([item for item in accounts if item["adapter"] != "discord"]),
                                        {"adapter": "discord", "external_user_id": discord_id},
                                        *(item for item in discord_accounts[1:]
                                          if item["external_user_id"] != discord_id)],
                  "role": current["role"] if current else "developer",
                  "enabled": current["enabled"] if current else True,
                  "can_create_issue": current["can_create_issue"] if current else False,
                  "repository_allowlist": _replace_primary(
                      current["repository_allowlist"] if current else [], repository)}
        if current:
            records[records.index(current)] = record
        else:
            records.append(record)
        IdentityDirectory(tuple(_record(item) for item in records))

    launch = False
    if start:
        if confirm_start:
            choice = _ask(prompt, "Start Discord conversation bridge now? (Y/n)", "Y").lower()
            if choice not in {"y", "yes", "n", "no"}:
                raise ConversationSetupError("answer Y or n to the start question")
            launch = choice in {"y", "yes"}
        else:
            launch = True

    # Validate all inputs before changing an existing configuration.
    for model_adapter in ADAPTERS:
        if os.path.lexists(routing_path(root, model_adapter)):
            ModelRouting.load(root, model_adapter, repair_permissions=True)
    if current_config is None:
        _write_json(config_path, config_value)
        created.append("config.json")
    elif override and config_value != _read_json(config_path):
        _write_json(config_path, config_value)
        updated.append("config.json")
    if existing is None:
        write_connector_identities(root, identity_data)
        created.extend(["integrations/connectors/github/config.json",
                        "integrations/connectors/discord/accounts.json"])
    elif change_identity and identity_data != export_identity_value(existing):
        write_connector_identities(root, identity_data)
        updated.extend(["integrations/connectors/github/config.json",
                        "integrations/connectors/discord/accounts.json"])
    ConversationConfig.load(config_path)
    for model_adapter in ADAPTERS:
        if ensure_model_routing_default(root, model_adapter):
            created.append(f"integrations/connectors/{model_adapter}/model-routing.json")
    IdentityDirectory.load(identities_path)
    _setup_project_conversation(root, config_path)

    status = "configured"
    if launch:
        lifecycle = ConversationLifecycle(root)
        if lifecycle.status(repair_permissions=True)["status"] == "running":
            status = "running"
        else:
            lifecycle.start((sys.executable, "-m", "ai_evo_skills.cli"), project)
            status = "running"
    return {"status": status, "created": created, "updated": updated,
            "publisher_command": ".ai-evo/bin/ai-evo-skills work discord start --interval 5 --max-backoff 60",
            "conversation_command": ".ai-evo/bin/ai-evo-skills work conversations status --adapter discord"}
