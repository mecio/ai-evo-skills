from __future__ import annotations

import argparse
import getpass
import json
import math
import os
import re
import signal
import subprocess
import sys
import threading
import unicodedata
import uuid
from datetime import datetime, timezone
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
import yaml

from . import __version__
from .autopilot import (
    AutopilotDenied, complete_attempt, derive_child, migrate_goal, migrate_pending, phase_status, promote_pending, require_operation,
    set_enabled as set_autopilot_enabled, set_pending_decision, status as autopilot_status,
)
from .yaml_loading import load_strict_yaml
from .conversation_routing import ConversationRouting
from .catalog_description import render_description
from .recipe_output import load_contract, bind_contract
from .catalog_model_routing import (CatalogModelRoutingError, command_choice,
                                    load_catalog_model_routing, requires_current_mode)
from .process_tree import ProcessTreeError
from .execution import ExecutionError, ExecutionTimeout, validate_plan, run_delegated
from .output_contract import load_output_schema, execute_structured, strict_json
from .recipe_runtime import advance_recipe, validate_recipe_snapshot
from .naming import recipe_name_error
from .claude_policy import normalize_claude_arguments, require_claude_grants, ClaudePolicyError
from .activity import (
    ActivityConflict,
    append as append_activity,
    coordinates_from_plan,
    decode_context,
    make_context,
    note_event_id,
    observe_transition,
    validate_coordinates,
)
from .discord_client import DiscordClientError, DiscordRestClient
from .agent_environment import agent_subprocess_environment
from .agent_runner import CatalogAgentRunner
from .conversation_binding import IssueBinding
from .conversation_identity import IdentityDirectory
from .conversation_crypto import encrypt_identities, decrypt_identities
from .conversation_models import ChannelRef, ConversationError, InboundMessage
from .conversation_service import ConversationConfig, ConversationService
from .conversation_response_templates import discord_response_templates
from .conversation_progression import load_progression
from .conversation_context import ConversationContexts
from .conversation_setup import (ConversationSetupError, guided_setup as guided_conversation_setup,
                                 _repair_conversation_permissions)
from .conversation_language import translate
from .conversation_store import IssueConversationStore
from .remote_effects import RemoteEffectGate
from .service_supervisor import ConversationLifecycle
from .publisher_supervisor import PublisherLifecycle
from .work_git_sync import WorkGitError, WorkGitLifecycle, synchronize as synchronize_work_git, validate_repository as validate_work_git
from .discord_gateway import DiscordGatewayBridge
from .worklog_paths import locate_issue_worklog
from .discord_crypto import encrypt_discord_json, decrypt_discord_json
from .connector_paths import connectors_directory, discord_directory
from .connector_identities import migrate_connector_layout
from .discord_publisher import (
    DiscordPublisher,
    GitHubIssueDescriptionResolver,
    GitHubIssueTitleResolver,
    PublisherError,
    activity_control_lock,
    activity_delivery_status,
    activity_mute_status,
    can_delete_archived,
    load_secrets,
    load_global_config,
    publisher_lock,
    resolve_worklog_root,
    set_activity_mute,
    validate_local_workspace,
)
from .setup_sync import SetupSyncError, render_report as render_setup_report, synchronize as synchronize_setup

PROTOCOL_VERSION = "1.0"
NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
SHORT_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
INPUT_VAR_RE = re.compile(r"^\$\{\{ inputs\.([a-z][a-z0-9_]*) \}\}$")
STEP_VAR_RE = re.compile(r"^\$\{\{ steps\.([a-z][a-z0-9_]*)\.(output|output_sha256) \}\}$")
ITEM_VAR_RE = re.compile(r"^\$\{\{ item \}\}$")
SECTIONS = ["Purpose", "Interface", "Procedure", "Expected output", "Constraints", "Success criteria", "Examples"]
STEP_OUTPUT_REFERENCE_TYPE = "ai-evo-step-output"
FOREACH_ITEM_REFERENCE_TYPE = "ai-evo-foreach-item"


class EvoError(Exception):
    pass


@dataclass
class Skill:
    name: str
    kind: str
    path: Path
    inputs: dict[str, Any]
    execution_policy: dict[str, Any] | None = None
    recipe: dict[str, Any] | None = None
    output_schema: dict[str, Any] | None = None
    internal: bool = False
    recipe_coordinator: bool = False
    script_execution: dict[str, Any] | None = None
    input_contract: dict[str, Any] | None = None
    output_presentation: dict[str, Any] | None = None
    execution_definition: dict[str, Any] | None = None


@dataclass
class Context:
    repo: Path
    engine: Path
    project: Path
    skills: Path
    config: dict[str, Any]
    registry: dict[str, Skill]
    profiles: dict[str, dict[str, Any]]
    adapters: dict[str, dict[str, Any]]
    capabilities: dict[str, dict[str, Any]]
    skill_roles: dict[str, str] | None = None
    capability_roles: dict[str, str] | None = None
    script_roles: dict[str, str] | None = None
    model_routing: dict[str, Any] | None = None


def catalog_skill_role(context: Context, role: str) -> str:
    name = (context.skill_roles or {}).get(role)
    if not name:
        raise EvoError(f"project skill role is not configured: {role}")
    if name not in context.registry:
        raise EvoError(f"project skill role {role} refers to missing catalog skill: {name}")
    return name


def review_worktree_directory(context: Context, step: dict[str, Any], directory: str) -> str:
    """Use the verified target worktree for mapped read-only review commands."""
    roles = context.skill_roles or {}
    review_roles = ("review_issue", "verify_review", "verify_stacked_branch")
    if not (set(review_roles) & roles.keys()):
        return directory
    review_names = {catalog_skill_role(context, role) for role in review_roles}
    if step.get("uses") not in review_names:
        return directory
    requested = step.get("with", {}).get("working_directory")
    if not isinstance(requested, str) or not Path(requested).is_absolute():
        raise EvoError("review working_directory must be an absolute Git worktree root")
    target = Path(requested).resolve(strict=True)
    coordinator = Path(directory).resolve(strict=True)
    for path in (coordinator, target):
        root = subprocess.run(["git", "-C", str(path), "rev-parse", "--show-toplevel"],
                              capture_output=True, text=True, check=False)
        if root.returncode or Path(root.stdout.strip()).resolve() != path:
            raise EvoError("review working_directory is not a Git worktree root")
    commons = [subprocess.run(["git", "-C", str(path), "rev-parse", "--path-format=absolute",
                               "--git-common-dir"], capture_output=True, text=True, check=False)
               for path in (coordinator, target)]
    if (any(result.returncode for result in commons)
            or Path(commons[0].stdout.strip()).resolve() != Path(commons[1].stdout.strip()).resolve()):
        raise EvoError("review working_directory does not belong to the coordinator repository")
    return str(target)


def catalog_capability_role(context: Context, role: str) -> str:
    name = (context.capability_roles or {}).get(role)
    if not name:
        raise EvoError(f"project capability role is not configured: {role}")
    if name not in context.capabilities:
        raise EvoError(f"project capability role {role} refers to missing capability: {name}")
    return name


def catalog_script_role(context: Context, role: str) -> Path:
    script = (context.script_roles or {}).get(role)
    if not script:
        raise EvoError(f"project script role is not configured: {role}")
    path = context.project / "scripts" / script
    if not path.is_file() or not os.access(path, os.X_OK):
        raise EvoError(f"project script role {role} refers to missing executable: {path}")
    return path


def repo_root() -> Path:
    result = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=False
    )
    if result.returncode:
        raise EvoError("current directory is not inside a Git worktree")
    return Path(result.stdout.strip()).resolve()


def load_yaml(path: Path) -> Any:
    try:
        return load_strict_yaml(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise EvoError(f"{path}: cannot read YAML: {exc}") from exc


def schema_errors(instance: Any, schema_path: Path, label: Path) -> list[str]:
    try:
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
    except (OSError, json.JSONDecodeError, SchemaError) as exc:
        return [f"{schema_path}: invalid schema: {exc}"]
    errors = []
    for error in Draft202012Validator(schema).iter_errors(instance):
        location = ".".join(str(part) for part in error.absolute_path)
        errors.append(f"{label}{':' + location if location else ''}: {error.message}")
    return errors


def adapter_errors(data: Any, engine: Path, adapter_id: str) -> list[str]:
    """Keep adapter schema and identity checks consistent across CLI entry points."""
    path = engine / "adapters" / f"{adapter_id}.yaml"
    errors = schema_errors(data, engine / "schemas/adapter.schema.json", path)
    if not errors and data["id"] != adapter_id:
        errors.append(f"{path}: id must equal filename (expected {adapter_id!r}, found {data['id']!r})")
    return errors


def parse_frontmatter(path: Path) -> tuple[dict[str, Any], str]:
    text = path.read_text(encoding="utf-8")
    match = re.match(r"\A---\n(.*?)\n---\n(.*)\Z", text, re.S)
    if not match:
        raise EvoError(f"{path}: missing YAML frontmatter")
    data = load_strict_yaml(match.group(1))
    if not isinstance(data, dict):
        raise EvoError(f"{path}: frontmatter must be a mapping")
    if not all(isinstance(key, str) for key in data):
        raise EvoError(f"{path}: frontmatter keys must be strings")
    return data, match.group(2)


def parse_command_interface(body: str, path: Path) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any] | None]:
    blocks = re.findall(r"```yaml ai-evo-interface\n(.*?)\n```", body, re.S)
    if len(blocks) != 1:
        raise EvoError(f"{path}: command must contain exactly one yaml ai-evo-interface block")
    data = load_strict_yaml(blocks[0])
    if isinstance(data, dict) and "executor" in data:
        raise EvoError(f"{path}: commands always use the current AI; executor is only supported on recipe steps")
    if (not isinstance(data, dict) or "execution-policy" not in data or not {"inputs", "input-schema"} & set(data)
            or set(data) - {"inputs", "execution-policy", "output-schema", "input-schema", "script-execution", "output-template", "output-markdown", "execution"}):
        raise EvoError(f"{path}: interface requires inputs or input-schema and execution-policy; optional contracts include output-schema, output-template, output-markdown and execution (legacy: script-execution)")
    policy = data.get("execution-policy")
    if ("inputs" in data and not isinstance(data["inputs"], dict)) or not isinstance(policy, dict):
        raise EvoError(f"{path}: malformed command interface")
    if (
        not {"workspace", "network"} <= set(policy)
        or set(policy) - {"workspace", "network", "capabilities", "deny-capabilities"}
        or policy.get("workspace") not in ("read-only", "read-write")
        or policy.get("network") not in ("disabled", "enabled", "auto")
    ):
        raise EvoError(f"{path}: invalid execution-policy")
    for key in ("capabilities", "deny-capabilities"):
        names = policy.get(key, [])
        if (not isinstance(names, list)
                or any(not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9-]*(?:\.[a-z][a-z0-9-]*)+", name) for name in names)
                or len(set(names)) != len(names)):
            raise EvoError(f"{path}: {key} must be a list of unique capability names")
    schema = load_output_schema(path, data["output-schema"]) if "output-schema" in data else None
    from .input_contract import load_command_inputs
    inputs, _ = load_command_inputs(path, data)
    return inputs, policy, schema


def validate_inputs(inputs: Any, label: str) -> list[str]:
    errors = []
    if not isinstance(inputs, dict):
        return [f"{label}: inputs must be a mapping"]
    for name, spec in inputs.items():
        if not re.fullmatch(r"[a-z][a-z0-9_]*", str(name)):
            errors.append(f"{label}: invalid input name {name!r}")
        if not isinstance(spec, dict):
            errors.append(f"{label}.{name}: definition must be a mapping")
            continue
        if set(spec) - {"description", "required", "default"}:
            errors.append(f"{label}.{name}: unsupported keys")
        if not isinstance(spec.get("description"), str) or not spec.get("description"):
            errors.append(f"{label}.{name}: description is required")
        required, default = "required" in spec, "default" in spec
        if required and spec["required"] is not True:
            errors.append(f"{label}.{name}: required must be the boolean true")
        if required == default:
            errors.append(f"{label}.{name}: declare exactly one of required: true or a string default")
        if default and not isinstance(spec["default"], str):
            errors.append(f"{label}.{name}: default must be a string")
    return errors


def validate_references(directory: Path, artifact_kind: str) -> list[str]:
    references = directory / "references"
    if not os.path.lexists(references):
        return []
    if references.is_symlink() or not references.is_dir():
        return [f"{references}: {artifact_kind} references must be a real directory"]
    errors = []
    for item in sorted(references.rglob("*")):
        if item.is_symlink():
            errors.append(f"{item}: {artifact_kind} reference entries may not be symbolic links")
        elif not item.is_dir() and not item.is_file():
            errors.append(f"{item}: {artifact_kind} references may contain only files and directories")
    return errors


def parse_variable(value: Any) -> tuple[str, str] | None:
    if not isinstance(value, str):
        return None
    match = INPUT_VAR_RE.fullmatch(value)
    if match:
        return "inputs", match.group(1)
    match = STEP_VAR_RE.fullmatch(value)
    if match:
        return ("steps" if match.group(2) == "output" else "steps_sha256"), match.group(1)
    if ITEM_VAR_RE.fullmatch(value):
        return "item", "item"
    return None


def is_within(path: Path, root: Path) -> bool:
    resolved_path = path.resolve(strict=False)
    resolved_root = root.resolve(strict=False)
    return resolved_path == resolved_root or resolved_root in resolved_path.parents


def target_path_errors(repo: Path, skills: Path, targets: list[dict[str, Any]], config_path: Path) -> list[str]:
    """Check publication destinations before init, planning or synchronization writes."""
    errors: list[str] = []
    target_ids = [target["id"] for target in targets]
    configured_target_paths = [repo / target["path"] for target in targets]
    target_paths: list[Path] = []
    for path in configured_target_paths:
        try:
            # Check the existing prefix first: a cyclic alias is not a usable
            # directory, even on Python versions with permissive resolve().
            require_directory_path(path)
            target_paths.append(path.resolve(strict=False))
        except (EvoError, OSError, RuntimeError) as exc:
            errors.append(f"{config_path}: invalid publication target {path}: {exc}")
    if errors:
        return errors
    if len(target_ids) != len(set(target_ids)):
        errors.append(f"{config_path}: target ids must be unique")
    if len(target_paths) != len(set(target_paths)):
        errors.append(f"{config_path}: target paths must be unique after resolving filesystem aliases")
    # Keep lexical containment checks too: a previously published skill symlink
    # can resolve an otherwise nested target into a different directory tree.
    for index, path in enumerate(configured_target_paths):
        if repo not in target_paths[index].parents:
            errors.append(f"{path}: target directory resolves outside the Git worktree")
        for source in (skills / "catalog", skills / "custom"):
            pairs = ((path, source), (target_paths[index], source.resolve(strict=False)))
            if any(target == origin or target in origin.parents or origin in target.parents
                   for target, origin in pairs):
                errors.append(f"{config_path}: target path must not overlap skill sources: {path} and {source}")
        for other_index in range(index + 1, len(configured_target_paths)):
            other = configured_target_paths[other_index]
            resolved, resolved_other = target_paths[index], target_paths[other_index]
            if (path in other.parents or other in path.parents
                    or resolved in resolved_other.parents or resolved_other in resolved.parents):
                errors.append(f"{config_path}: target paths must not overlap: {path} and {other}")

    return errors


def load_context(require_config: bool = True, *, for_creation: bool = False) -> tuple[Context | None, list[str]]:
    errors: list[str] = []
    repo = repo_root()
    engine = repo / ".ai-evo"
    project = repo / ".ai-evo-prj"
    skills = project / "skills"
    config_path = repo / ".ai-evo-skills.yaml"
    if not config_path.exists():
        if require_config:
            errors.append(f"{config_path}: missing project configuration")
        return None, errors
    try:
        config = load_yaml(config_path)
    except EvoError as exc:
        return None, [str(exc)]
    errors += schema_errors(config, engine / "schemas/project-config.schema.json", config_path)
    if errors:
        return None, errors
    namespace = config["namespace"]
    for target in config["targets"]:
        configured_path = Path(target["path"])
        if configured_path.is_absolute() or ".." in configured_path.parts or configured_path == Path("."):
            errors.append(f"{config_path}: target path {target['path']!r} must be a project-relative child path")
    if errors:
        return None, errors
    registry: dict[str, Skill] = {}
    custom_commands = skills / "custom/commands"
    if not is_within(custom_commands, project):
        errors.append(f"{custom_commands}: custom commands directory resolves outside the project area")
    elif custom_commands.exists():
        if not custom_commands.is_dir():
            errors.append(f"{custom_commands}: expected a directory")
        elif any(custom_commands.iterdir()):
            errors.append(f"{custom_commands}: personal commands are not allowed; add commands to the shared catalog")
    catalog = skills / "catalog"
    glossary_path = catalog / "recipe-input-glossary.yaml"
    glossary_inputs: dict[str, Any] | None = None
    if os.path.lexists(glossary_path):
        if glossary_path.is_symlink() or not glossary_path.is_file():
            errors.append(f"{glossary_path}: expected a regular project file")
        else:
            try:
                glossary = load_yaml(glossary_path)
                glossary_errors = schema_errors(glossary, engine / "schemas/recipe-input-glossary.schema.json", glossary_path)
                errors += glossary_errors
                if not glossary_errors:
                    glossary_inputs = glossary["inputs"]
            except EvoError as exc:
                errors.append(str(exc))
    if catalog.exists() and catalog.is_dir() and not catalog.is_symlink():
        for collection in sorted(catalog.iterdir()):
            if collection.name not in {"commands", "recipes", "recipe-input-glossary.yaml"}:
                errors.append(
                    f"{collection}: unsupported catalog collection; commands belong in catalog/commands, "
                    "steps in catalog/recipes/_steps, and recipes in catalog/recipes or "
                    "catalog/recipes/_iterations"
                )
    recipes = skills / "catalog/recipes"
    if recipes.exists() and recipes.is_dir() and not recipes.is_symlink():
        for collection in sorted(recipes.iterdir()):
            if collection.name.startswith("_") and collection.name not in {"_iterations", "_steps"}:
                errors.append(
                    f"{collection}: unsupported internal recipe collection; use _steps or _iterations"
                )
    roots = [
        (skills / "catalog/commands", "command", False),
        (skills / "catalog/recipes", "recipe", False),
        (skills / "catalog/recipes/_steps", "step", True),
        (skills / "catalog/recipes/_iterations", "recipe", True),
        (skills / "custom/recipes", "recipe", False),
    ]
    for root, expected_kind, internal in roots:
        if not is_within(root, project):
            errors.append(f"{root}: canonical skill directory resolves outside the project area")
            continue
        if os.path.lexists(root) and root.is_symlink():
            errors.append(f"{root}: canonical skill directories must be real project directories")
            continue
        if not root.exists():
            continue
        if not root.is_dir():
            errors.append(f"{root}: canonical skill directories must be real project directories")
            continue
        for item in sorted(root.iterdir()):
            if root == skills / "catalog/recipes" and item.name in {"_iterations", "_steps"}:
                if item.is_symlink() or not item.is_dir():
                    errors.append(f"{item}: internal recipe collection must be a real project directory")
                continue
            if item.is_symlink():
                errors.append(f"{item}: skill directories may not be symbolic links")
            elif not item.is_dir():
                errors.append(f"{item}: skill collections may contain only skill directories")
            elif (item / "SKILL.md").is_symlink():
                errors.append(f"{item / 'SKILL.md'}: skill files may not be symbolic links")
            elif not (item / "SKILL.md").exists():
                errors.append(f"{item}: missing SKILL.md")
        for path in sorted(root.glob("*/SKILL.md")):
            if path.parent.is_symlink() or path.is_symlink():
                continue
            if for_creation:
                # Reserve names and validate storage without requiring draft content
                # to be executable. Publishing and planning still validate everything.
                name = path.parent.name
                if not NAME_RE.fullmatch(name) or len(name) > 64 or not name.startswith(namespace + "-"):
                    errors.append(f"{path.parent}: invalid namespaced skill name")
                if expected_kind == "recipe" and (diagnostic := recipe_name_error(name, namespace)):
                    errors.append(f"{path.parent}: {diagnostic}")
                if expected_kind == "step" and not name.startswith(namespace + "-step-"):
                    errors.append(f"{path.parent}: step name must use {namespace}-step-<name>")
                if name in registry:
                    errors.append(f"{path}: duplicate skill name {name}")
                registry[name] = Skill(name, expected_kind, path, {}, internal=internal)
                continue
            try:
                front, body = parse_frontmatter(path)
            except (EvoError, OSError, yaml.YAMLError) as exc:
                errors.append(str(exc))
                continue
            name = front.get("name")
            metadata = front.get("metadata") if isinstance(front.get("metadata"), dict) else {}
            kind = metadata.get("ai-evo-kind")
            if expected_kind == "recipe":
                candidates = dict.fromkeys((path.parent.name, name)) if isinstance(name, str) else (path.parent.name,)
                for candidate in candidates:
                    if diagnostic := recipe_name_error(candidate, namespace):
                        errors.append(f"{path}: {diagnostic}")
            if name != path.parent.name:
                errors.append(f"{path}: frontmatter name must equal directory name")
            if not isinstance(name, str) or not NAME_RE.fullmatch(name) or len(name) > 64:
                errors.append(f"{path}: invalid skill name")
                continue
            if not name.startswith(namespace + "-"):
                errors.append(f"{path}: skill name must start with {namespace}-")
            if expected_kind == "step" and not name.startswith(namespace + "-step-"):
                errors.append(f"{path}: step name must use {namespace}-step-<name>")
            if name in registry:
                errors.append(f"{path}: duplicate skill name {name}")
            allowed_frontmatter = {
                "name",
                "description",
                "license",
                "compatibility",
                "metadata",
                "allowed-tools",
                "model",
            }
            unknown_frontmatter = set(front) - allowed_frontmatter
            if unknown_frontmatter:
                errors.append(f"{path}: unsupported frontmatter fields: {', '.join(sorted(unknown_frontmatter))}")
            valid_metadata = isinstance(front.get("metadata"), dict) and all(
                isinstance(key, str)
                and (type(value) is bool if key in {"ai-evo-recipe-only", "ai-evo-recipe-coordinator"}
                     else isinstance(value, str))
                for key, value in metadata.items()
            )
            if not valid_metadata:
                errors.append(
                    f"{path}: metadata must map strings to strings, except ai-evo-recipe-only and ai-evo-recipe-coordinator which must be boolean"
                )
            if "ai-evo-recipe-coordinator" in metadata and expected_kind != "command":
                errors.append(f"{path}: ai-evo-recipe-coordinator is allowed only on commands")
            if kind != expected_kind:
                errors.append(f"{path}: ai-evo-kind must be {expected_kind}")
            if metadata.get("ai-evo-version") != PROTOCOL_VERSION:
                errors.append(f"{path}: ai-evo-version must be {PROTOCOL_VERSION!r}")
            if expected_kind in {"command", "step"}:
                expected_recipe_only = expected_kind == "step"
                if metadata.get("ai-evo-recipe-only") is not expected_recipe_only:
                    errors.append(
                        f"{path}: ai-evo-recipe-only must be the boolean "
                        f"{'true' if expected_recipe_only else 'false'} for {expected_kind}s"
                    )
            if not isinstance(front.get("description"), str) or not front["description"].strip():
                errors.append(f"{path}: description is required")
            elif len(front["description"]) > 1024:
                errors.append(f"{path}: description exceeds 1024 characters")
            if "license" in front and (
                not isinstance(front["license"], str) or not front["license"].strip()
            ):
                errors.append(f"{path}: license must be a non-empty string")
            if "compatibility" in front and (
                not isinstance(front["compatibility"], str)
                or not front["compatibility"].strip()
                or len(front["compatibility"]) > 500
            ):
                errors.append(f"{path}: compatibility must be a non-empty string of at most 500 characters")
            if "allowed-tools" in front and not isinstance(front["allowed-tools"], str):
                errors.append(f"{path}: allowed-tools must be a string")
            if "model" in front and (not isinstance(front["model"], str)
                                      or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}", front["model"])):
                errors.append(f"{path}: model must be a native model name or alias")
            found = re.findall(r"^## (.+)$", body, re.M)
            if found != SECTIONS:
                errors.append(f"{path}: required sections must appear once in the documented order")
            if len(re.findall(r"^# (.+)$", body, re.M)) != 1 or not body.lstrip("\n").startswith("# "):
                errors.append(f"{path}: exactly one non-empty H1 title must precede the required sections")
            for index, section in enumerate(SECTIONS):
                end = SECTIONS[index + 1] if index + 1 < len(SECTIONS) else None
                pattern = fr"^## {re.escape(section)}\n(.*?)(?=^## {re.escape(end)}\n|\Z)" if end else fr"^## {re.escape(section)}\n(.*)\Z"
                match = re.search(pattern, body, re.M | re.S)
                if match and not match.group(1).strip():
                    errors.append(f"{path}: section {section} must not be empty")
            if "TODO" in body or any(isinstance(value, str) and "TODO" in value for value in front.values()):
                errors.append(f"{path}: unresolved TODO placeholder")
            recipe = None
            execution_policy = None
            output_schema = None
            script_execution = None
            input_contract = None
            output_presentation = None
            execution_definition = None
            inputs: dict[str, Any] = {}
            if expected_kind in {"command", "step"}:
                extra = [
                    item.name for item in path.parent.iterdir()
                    if item.name not in {"SKILL.md", "references"}
                ]
                if extra:
                    errors.append(
                        f"{path.parent}: {expected_kind} directory may contain only SKILL.md and references/: "
                        f"{', '.join(extra)}"
                    )
                errors += validate_references(path.parent, expected_kind)
                try:
                    inputs, execution_policy, output_schema = parse_command_interface(body, path)
                    from .script_execution import load_execution
                    interface = load_strict_yaml(re.search(r"```yaml ai-evo-interface\n(.*?)\n```", body, re.S)[1])
                    from .input_contract import load_command_inputs
                    from .command_execution import resolve_execution
                    _, execution_definition = resolve_execution(path, interface)
                    inputs, input_contract = load_command_inputs(path, interface)
                    script_execution = load_execution(path, interface)
                    from .output_contract import load_command_presentation
                    output_presentation = load_command_presentation(path, interface)
                except (EvoError, ExecutionError, yaml.YAMLError) as exc:
                    errors.append(str(exc))
                errors += validate_inputs(inputs, f"{path}:inputs")
                if expected_kind == "command" and glossary_inputs is not None and isinstance(inputs, dict):
                    for input_name in sorted(set(inputs) - set(glossary_inputs)):
                        errors.append(f"{path}: input {input_name!r} is not defined in {glossary_path}")
            else:
                recipe_path = path.parent / "recipe.yaml"
                if not recipe_path.exists():
                    errors.append(f"{recipe_path}: missing")
                elif recipe_path.is_symlink():
                    errors.append(f"{recipe_path}: recipe files may not be symbolic links")
                else:
                    try:
                        recipe = load_yaml(recipe_path)
                        if isinstance(recipe, dict) and isinstance(recipe.get("name"), str):
                            if diagnostic := recipe_name_error(recipe["name"], namespace):
                                errors.append(f"{recipe_path}: {diagnostic}")
                        if isinstance(recipe, dict) and "executor" in recipe:
                            errors.append(f"{recipe_path}: recipes always use the current AI; executor is only supported on recipe steps")
                        recipe_validation = schema_errors(recipe, engine / "schemas/recipe.schema.json", recipe_path)
                        errors += recipe_validation
                        if not recipe_validation and isinstance(recipe, dict):
                            if "flow" in recipe:
                                from .recipe_runtime import validate_flow_coverage
                                validate_flow_coverage(recipe["flow"],
                                                       {step["id"] for step in recipe["steps"]})
                            from .input_contract import load_recipe_inputs
                            inputs, input_contract = load_recipe_inputs(recipe_path, recipe)
                            if glossary_inputs is not None:
                                for input_name in sorted(set(inputs) - set(glossary_inputs)):
                                    errors.append(f"{recipe_path}: input {input_name!r} is not defined in {glossary_path}")
                            if recipe.get("name") != name:
                                errors.append(f"{recipe_path}: name must equal SKILL name")
                        if recipe_validation:
                            recipe = None
                    except (EvoError, ExecutionError) as exc:
                        errors.append(str(exc))
                extra = [
                    item.name for item in path.parent.iterdir()
                    if item.name not in {"SKILL.md", "recipe.yaml", "references"}
                ]
                if extra:
                    errors.append(
                        f"{path.parent}: recipe directory may contain only SKILL.md, recipe.yaml and references/: "
                        f"{', '.join(extra)}"
                    )
                errors += validate_references(path.parent, "recipe")
            registry[name] = Skill(
                name, expected_kind, path, inputs, execution_policy, recipe, output_schema, internal,
                metadata.get("ai-evo-recipe-coordinator") is True and expected_kind == "command", script_execution, input_contract, output_presentation, execution_definition,
            )

    profiles: dict[str, dict[str, Any]] = {}
    profiles_root = skills / "config/effort-profiles"
    if not is_within(profiles_root, project) or (
        os.path.lexists(profiles_root) and (profiles_root.is_symlink() or not profiles_root.is_dir())
    ):
        errors.append(f"{profiles_root}: effort profiles must use a real project directory")
        profile_paths: list[Path] = []
    else:
        profile_paths = sorted(profiles_root.glob("*.yaml"))
    for path in profile_paths:
        if for_creation:
            continue
        try:
            data = load_yaml(path)
            validation = schema_errors(data, engine / "schemas/effort-profile.schema.json", path)
            errors += validation
            if isinstance(data, dict) and "TODO" in str(data.get("description", "")):
                errors.append(f"{path}: unresolved TODO placeholder")
            if isinstance(data, dict) and not validation:
                name = data.get("name")
                if name != path.stem:
                    errors.append(f"{path}: name must equal filename")
                if not isinstance(name, str) or not name.startswith(namespace + "-"):
                    errors.append(f"{path}: profile name must start with {namespace}-")
                elif name in profiles:
                    errors.append(f"{path}: duplicate profile {name}")
                else:
                    profiles[name] = data
        except EvoError as exc:
            errors.append(str(exc))
    if not for_creation and namespace + "-default" not in profiles:
        errors.append(f"missing default effort profile {namespace}-default")

    adapters: dict[str, dict[str, Any]] = {}
    configured_adapters = sorted({target["adapter"] for target in config["targets"]})
    for adapter_id in configured_adapters:
        path = engine / "adapters" / f"{adapter_id}.yaml"
        if not path.is_file():
            errors.append(f"{config_path}: unknown adapter {adapter_id}")
            continue
        try:
            data = load_yaml(path)
            validation = adapter_errors(data, engine, adapter_id)
            errors += validation
            if isinstance(data, dict) and isinstance(data.get("id"), str) and not validation:
                adapter_paths = [data["project-skill-path"], data["project-entrypoint"]["path"], data["project-entrypoint"]["template"]]
                if any(Path(value).is_absolute() or ".." in Path(value).parts or Path(value) == Path(".") for value in adapter_paths):
                    errors.append(f"{path}: adapter paths must be relative child paths and may not contain ..")
                    continue
                adapters[data["id"]] = data
        except EvoError as exc:
            errors.append(str(exc))
    capabilities: dict[str, dict[str, Any]] = {}
    skill_roles: dict[str, str] = {}
    capability_roles: dict[str, str] = {}
    script_roles: dict[str, str] = {}
    capability_path = skills / "config/execution-capabilities.yaml"
    if capability_path.exists():
        try:
            local = load_yaml(capability_path)
            validation = schema_errors(local, engine / "schemas/project-capabilities.schema.json", capability_path)
            errors += validation
            if not validation:
                skill_roles = local.get("skill_roles", {})
                capability_roles = local.get("capability_roles", {})
                script_roles = local.get("script_roles", {})
                for name, definition in local["capabilities"].items():
                    if not name.startswith(namespace + "."):
                        errors.append(f"{capability_path}: capability {name} must use the project namespace")
                        continue
                    capabilities[name] = definition
                    native = f".ai-evo-prj/scripts/{definition['script']} {definition['operation']}"
                    if "claude" in adapters:
                        mappings = adapters["claude"].setdefault("capability-translation", {})
                        if name in mappings:
                            errors.append(f"{capability_path}: cannot override adapter capability {name}")
                            continue
                        rule = f"Bash({native}{' *' if definition['arguments'] else ''})"
                        mappings[name] = {"enforcement": "native", "workspaces": definition["workspaces"],
                                          "requires-network": False, "allow-tools": [rule],
                                          "project-script": definition["script"],
                                          "instructions": [f"Use only {native} for capability {name}; no generic shell grant."]}
                    if "codex" in adapters:
                        mappings = adapters["codex"].setdefault("capability-translation", {})
                        if name in mappings:
                            errors.append(f"{capability_path}: cannot override adapter capability {name}")
                            continue
                        mappings[name] = {"enforcement": "broker", "workspaces": definition["workspaces"],
                                          "requires-network": False, "allow-tools": [],
                                          "project-script": definition["script"],
                                          "instructions": [f"Use .ai-evo/bin/ai-evo-capability {name} followed by "
                                                           f"the arguments for {native}."]}
        except EvoError as exc:
            errors.append(str(exc))
    for skill in registry.values():
        if skill.script_execution is not None:
            spec = skill.script_execution
            definition = capabilities.get(spec['capability'])
            if (not definition or (not definition.get('arguments') and (spec['arguments'] or 'stdin' in spec))
                    or skill.execution_policy['workspace'] not in definition['workspaces']):
                errors.append(f"{skill.path}: script execution requires a compatible project capability")
            elif not os.access(project / 'scripts' / definition['script'], os.X_OK):
                errors.append(f"{skill.path}: direct script is missing or not executable")
    if not (project / "entrypoint.md").is_file():
        errors.append(f"{project / 'entrypoint.md'}: missing project entrypoint")
    for target in config["targets"]:
        if not target["enabled"]:
            continue
        adapter = adapters.get(target["adapter"])
        if not adapter:
            errors.append(f"{config_path}: unknown adapter {target['adapter']}")
            continue
        entry = repo / adapter["project-entrypoint"]["path"]
        if not entry.is_file():
            errors.append(f"{entry}: required by enabled adapter {adapter['id']}")
        elif required_reference := adapter["project-entrypoint"].get("must-reference"):
            if required_reference not in entry.read_text(encoding="utf-8"):
                errors.append(f"{entry}: must reference {required_reference}")

    errors += target_path_errors(repo, skills, config["targets"], config_path)

    known_adapters = {path.stem for path in (engine / "adapters").glob("*.yaml")}
    for skill in registry.values():
        if skill.recipe is not None:
            for step in skill.recipe["steps"]:
                executor = step.get("executor", "current")
                if parse_variable(executor):
                    continue
                if executor != "current" and executor not in known_adapters:
                    errors.append(f"{skill.path.parent / 'recipe.yaml'}:steps.{step['id']}: unknown executor adapter {executor}")

    directives = project / "directives"
    for path in directives.iterdir() if directives.exists() else []:
        if path.name == "README.md":
            continue
        if not path.is_file() or not re.fullmatch(fr"{namespace}-[a-z0-9]+(?:-[a-z0-9]+)*\.md", path.name):
            errors.append(f"{path}: project directive must use {namespace}-<kebab-case>.md")

    try:
        model_routing = load_catalog_model_routing(project)
    except CatalogModelRoutingError as exc:
        errors.append(str(exc))
        model_routing = None
    if model_routing and model_routing["policy"]["selection"] == "enforced":
        command_names = {name for name, skill in registry.items() if skill.kind in {"command", "step"}}
        missing = command_names - set(model_routing["commands"])
        if missing:
            errors.append("catalog model routing is missing commands: " + ", ".join(sorted(missing)))
    context = Context(repo, engine, project, skills, config, registry, profiles, adapters, capabilities,
                      skill_roles, capability_roles, script_roles, model_routing)
    for role, name in skill_roles.items():
        if name not in registry:
            errors.append(f"{capability_path}: skill role {role} refers to missing catalog skill: {name}")
    for role, name in capability_roles.items():
        if name not in capabilities:
            errors.append(f"{capability_path}: capability role {role} refers to missing capability: {name}")
    for role, script in script_roles.items():
        path = project / "scripts" / script
        if not path.is_file() or not os.access(path, os.X_OK):
            errors.append(f"{capability_path}: script role {role} refers to missing executable: {path}")
    from .command_execution import validate_host_binding
    for skill in registry.values():
        try:
            validate_host_binding(context, skill)
        except ExecutionError as exc:
            errors.append(str(exc))
    errors += validate_recipes(context)
    errors += validate_recipe_executors(context)
    return context, errors


def validate_recipes(context: Context) -> list[str]:
    errors: list[str] = []
    graph: dict[str, list[str]] = {}
    iterative_calls: list[tuple[str, str, str]] = []
    for skill in context.registry.values():
        if skill.kind != "recipe" or not isinstance(skill.recipe, dict):
            continue
        recipe, seen, prior = skill.recipe, set(), set()
        graph[skill.name] = []
        weights = recipe.get("progress", {}).get("weights", {})
        unknown_weights = set(weights) - {step.get("id") for step in recipe.get("steps", [])
                                          if isinstance(step, dict)}
        for step_id in sorted(unknown_weights):
            errors.append(f"{skill.path.parent / 'recipe.yaml'}: progress weight names unknown step {step_id}")
        resolver = recipe.get("input-resolver")
        if isinstance(resolver, dict):
            used = resolver.get("uses")
            child = context.registry.get(used)
            if not child:
                errors.append(f"{skill.name}: input-resolver uses unknown command {used}")
            elif child.kind != "command":
                errors.append(f"{skill.name}: input-resolver {used} must be a command")
            else:
                supplied = resolver.get("with", {})
                for name in sorted(set(supplied) - set(child.inputs)):
                    errors.append(f"{skill.name}: input-resolver unknown command input {name}")
                for name, spec in child.inputs.items():
                    if spec.get("required") is True and name not in supplied:
                        errors.append(f"{skill.name}: input-resolver required command input {name} is not mapped")
                capabilities = child.execution_policy.get("capabilities", [])
                if len(capabilities) != 1:
                    errors.append(f"{skill.name}: input-resolver {used} must declare exactly one project capability")
                elif capabilities[0] not in context.capabilities:
                    errors.append(f"{skill.name}: input-resolver {used} must use a project-script capability")
                for name, value in supplied.items():
                    variable = parse_variable(value)
                    if variable and (variable[0] != "inputs" or variable[1] not in skill.inputs):
                        errors.append(f"{skill.name}: input-resolver.{name} must reference a recipe input")
        for step in recipe.get("steps", []):
            if not isinstance(step, dict):
                continue
            sid, used = step.get("id"), step.get("uses")
            if sid in seen:
                errors.append(f"{skill.path.parent / 'recipe.yaml'}: duplicate step id {sid}")
            seen.add(sid)
            child = context.registry.get(used)
            if not child:
                suggestion = recipe_name_error(used, context.config["namespace"])
                candidate = context.config["namespace"] + "-recipe-" + used.partition('-')[2].removeprefix('recipe-')
                renamed = context.registry.get(candidate)
                hint = f"; {suggestion}" if suggestion and renamed and renamed.kind == "recipe" else ""
                errors.append(f"{skill.path.parent / 'recipe.yaml'}: unknown skill {used}{hint}")
                continue
            if child.kind == "recipe":
                graph[skill.name].append(child.name)
            foreach = step.get("for_each")
            if foreach is not None:
                if child.kind != "recipe":
                    errors.append(f"{skill.name}.{sid}: for_each may only invoke a recipe")
                else:
                    iterative_calls.append((skill.name, sid, child.name))
                if "when" in step:
                    errors.append(f"{skill.name}.{sid}: for_each and when cannot be combined")
            supplied = step.get("with", {}) or {}
            unknown = set(supplied) - set(child.inputs)
            for name in sorted(unknown):
                errors.append(f"{skill.name}.{sid}: unknown child input {name}")
            for name, spec in child.inputs.items():
                if not isinstance(spec, dict):
                    # Structural validation already reports this definition;
                    # keep collecting recipe errors without dereferencing it.
                    continue
                if spec.get("required") is True and name not in supplied:
                    errors.append(f"{skill.name}.{sid}: required child input {name} is not mapped")
            references = dict(supplied)
            if "executor" in step:
                references["executor"] = step["executor"]
            if "when" in step:
                references["when.value"] = step["when"]["value"]
            if foreach is not None:
                references["for_each.items"] = foreach["items"]
            for key, value in references.items():
                variable = parse_variable(value)
                if isinstance(value, str) and "${{" in value and not variable:
                    errors.append(f"{skill.name}.{sid}.{key}: invalid variable expression; "
                                  "references must occupy the entire value (partial interpolation is unsupported)")
                elif variable and variable[0] == "inputs" and variable[1] not in skill.inputs:
                    errors.append(f"{skill.name}.{sid}.{key}: unknown recipe input {variable[1]}")
                elif variable and variable[0] == "steps" and variable[1] not in prior:
                    errors.append(f"{skill.name}.{sid}.{key}: step output must reference a previous step")
                elif variable and variable[0] == "item" and (foreach is None or key not in supplied):
                    errors.append(f"{skill.name}.{sid}.{key}: item is only available in for_each child inputs")
            prior.add(sid)
        output = recipe.get("outputs", {}).get("result", {}).get("value", "")
        variable = parse_variable(output)
        spec = recipe.get("outputs", {}).get("result", {})
        if "template" in spec:
            try:
                load_contract(skill.path.parent, spec, skill.inputs, prior)
            except Exception as exc:
                errors.append(f"{skill.name}: {exc}")
        elif not variable or variable[0] != "steps" or variable[1] not in prior:
            errors.append(f"{skill.name}: outputs.result.value must reference an existing step output")

    state: dict[str, int] = {}
    stack: list[str] = []
    def visit(node: str) -> None:
        state[node], stack[:] = 1, stack + [node]
        for child in graph.get(node, []):
            if state.get(child) == 1:
                start = stack.index(child)
                errors.append("recipe cycle: " + " -> ".join(stack[start:] + [child]))
            elif state.get(child, 0) == 0:
                visit(child)
        stack.pop()
        state[node] = 2
    for node in graph:
        if state.get(node, 0) == 0:
            visit(node)

    def contains_iteration(name: str, seen: set[str]) -> bool:
        if name in seen:
            return False
        seen.add(name)
        child = context.registry.get(name)
        if not child or not isinstance(child.recipe, dict):
            return False
        for step in child.recipe.get("steps", []):
            if "for_each" in step:
                return True
            used = context.registry.get(step.get("uses"))
            if used and used.kind == "recipe" and contains_iteration(used.name, seen):
                return True
        return False

    for recipe, sid, child in iterative_calls:
        if contains_iteration(child, set()):
            errors.append(f"{recipe}.{sid}: nested for_each is not supported")
    return errors


def validate_recipe_executors(context: Context) -> list[str]:
    """Every recipe is published to all enabled targets; check each call's override."""
    errors: list[str] = []
    enabled = {target["adapter"] for target in context.config["targets"] if target["enabled"]}
    if not enabled:
        return errors
    for recipe in context.registry.values():
        if recipe.kind != "recipe" or not isinstance(recipe.recipe, dict):
            continue
        for step in recipe.recipe["steps"]:
            child = context.registry.get(step.get("uses"))
            if child is None:
                continue
            executor = step.get("executor", "current")
            if parse_variable(executor):
                continue
            if executor != "current" and executor not in enabled:
                kind = child.kind if child.kind in {"command", "step"} else "nested recipe"
                errors.append(f"{recipe.name}:steps.{step['id']}: {kind} {child.name} requires disabled adapter {executor}")
    return errors


def resolve_step_executor(step: dict[str, Any], values: dict[str, Any], recipe_name: str,
                          known_adapters: set[str]) -> str:
    """Resolve an optional recipe-input executor and validate its planned value."""
    declared = step.get("executor", "current")
    variable = parse_variable(declared)
    executor = values[variable[1]] if variable and variable[0] == "inputs" else declared
    if not isinstance(executor, str) or not re.fullmatch(r"current|[a-z][a-z0-9-]*", executor):
        raise EvoError(f"{recipe_name}.{step['id']}: executor must resolve to current or an adapter ID")
    if executor != "current" and executor not in known_adapters:
        raise EvoError(f"{recipe_name}.{step['id']}: unknown executor adapter {executor}")
    return executor


def validated_context(*, for_creation: bool = False) -> Context:
    context, errors = load_context(for_creation=for_creation)
    if errors:
        raise EvoError("validation failed:\n" + "\n".join(f"- {error}" for error in errors))
    assert context is not None
    return context


def resolve_inputs(definitions: dict[str, Any], values: list[str]) -> dict[str, str]:
    supplied = explicit_inputs(definitions, values)
    for key, spec in definitions.items():
        if key not in supplied:
            if "default" in spec:
                supplied[key] = spec["default"]
            else:
                raise EvoError(f"missing required input {key}")
    return supplied


def explicit_inputs(definitions: dict[str, Any], values: list[str]) -> dict[str, str]:
    """Parse user input without applying defaults or required-input checks."""
    supplied: dict[str, str] = {}
    for token in values:
        if "=" not in token:
            raise EvoError(f"invalid input {token!r}; expected key=value")
        key, value = token.split("=", 1)
        if key in supplied:
            raise EvoError(f"duplicate input {key}")
        if key not in definitions:
            raise EvoError(f"unknown input {key}")
        supplied[key] = value
    return supplied


def profile_payload(context: Context, name: str | None, adapter_id: str) -> dict[str, Any]:
    selected = name or context.config["namespace"] + "-default"
    profile = context.profiles.get(selected)
    if not profile:
        raise EvoError(f"unknown effort profile {selected}")
    adapter = context.adapters.get(adapter_id)
    if not adapter:
        raise EvoError(f"unknown adapter {adapter_id}")
    if adapter_id not in {target["adapter"] for target in context.config["targets"] if target["enabled"]}:
        raise EvoError(f"adapter {adapter_id} is not enabled for this project")
    instructions = [
        f"Use {profile['reasoning']['level']} reasoning effort.",
        f"Subagents: {profile['resources']['subagents']}; network: {profile['resources']['network']}.",
        f"Concurrent work on the same worktree: {str(profile['execution']['concurrent-on-same-worktree']).lower()}.",
        f"Session reuse: {profile['execution']['reuse-session']}.",
        f"Output delivery: {profile['output']['delivery']}; verbose logs: {profile['output']['verbose-logs']}.",
        f"Tests: {profile['tests']['strategy']}; repeat passed tests: {str(profile['tests']['repeat-passed']).lower()}.",
        f"Repeat readable content: {str(profile['context']['repeat-readable-content']).lower()}; repository exploration: {profile['context']['repository-exploration']}.",
    ]
    delegated: list[str] = []
    translation = adapter["profile-translation"]["delegated-cli"]
    if translation:
        delegated += [translation["reasoning-option"], profile["reasoning"]["level"]]
        denied = []
        for resource in ("subagents", "network"):
            if profile["resources"][resource] == "disabled":
                denied.extend(translation["resource-tools"][resource])
        if denied:
            delegated += [translation["disallowed-tools-option"], ",".join(denied)]
    if adapter_id == "claude":
        try:
            delegated = normalize_claude_arguments(delegated)
        except ClaudePolicyError as exc:
            raise EvoError(str(exc)) from exc
    return {
        "version": PROTOCOL_VERSION,
        "profile": selected,
        "adapter": adapter_id,
        "application": "native-cli-and-instructions" if delegated else "instructions",
        "delegated_cli_arguments": delegated,
        "instructions": instructions,
        "reporting": profile["report"]["profile-application"],
    }


def command_application(
    context: Context, skill: Skill, profile_name: str | None, current_adapter: str,
    *, executor: str = "current", conversation_origin: bool = False,
    model_escalation_reason: str | None = None,
) -> dict[str, Any]:
    from .command_execution import validate_host_binding
    validate_host_binding(context, skill)
    hosted = bool(skill.execution_definition and skill.execution_definition.get('kind') == 'host')
    if skill.execution_definition is not None:
        scripted = skill.execution_definition['kind'] == 'script'
        if scripted != (skill.script_execution is not None):
            raise EvoError('execution kind does not match the catalog executor')
    adapter_id = current_adapter if executor == "current" else executor
    try:
        routed_choice = (None if skill.script_execution is not None else
                         command_choice(context.model_routing, skill.name, adapter_id,
                                        deep_reason=model_escalation_reason))
    except CatalogModelRoutingError as exc:
        raise EvoError(str(exc)) from exc
    payload = profile_payload(context, profile_name, adapter_id)
    adapter = context.adapters[adapter_id]
    arguments = list(payload["delegated_cli_arguments"])
    reuse = context.profiles[payload["profile"]]["execution"]["reuse-session"]
    arguments.extend(adapter.get("session-translation", {}).get(reuse, []))
    policy_instructions: list[str] = []
    policy = skill.execution_policy or {}
    if (adapter_id == "codex" and {"git.remote-write", "github.remote-write"}
            <= set(policy.get("capabilities", []))):
        catalog_skill_role(context, "submit_stack_prs")
    required_grants = {}
    denied_grants = []
    brokered: list[str] = []
    codex_remote_denied = False
    codex_local_denied = False
    for name in dict.fromkeys(policy.get("capabilities", []) + policy.get("deny-capabilities", [])):
        mapping = adapter.get("capability-translation", {}).get(name)
        if adapter_id == "codex" and name in policy.get("deny-capabilities", []) and name in {
                "git.remote-write", "github.remote-write"}:
            codex_remote_denied = True
            continue
        codex_broker = (adapter_id == "codex" and mapping and
                        (mapping.get("enforcement") == "broker" or
                         (name == "github.remote-write" and
                          skill.name == (context.skill_roles or {}).get("submit_stack_prs"))))
        if (codex_broker
                and policy.get("workspace") in mapping["workspaces"]):
            if name in policy.get("capabilities", []):
                if name in policy.get("deny-capabilities", []):
                    raise EvoError(f"capability {name} required by {skill.name} is explicitly denied")
                if "project-script" in mapping:
                    script = context.project / "scripts" / mapping["project-script"]
                    if not script.is_file() or not os.access(script, os.X_OK):
                        raise EvoError(f"capability {name} requires an executable project script: {script}")
                brokered.append(name)
                if name == "github.remote-write" and mapping.get("enforcement") != "broker":
                    policy_instructions.append(
                        "Use .ai-evo/bin/ai-evo-capability github.remote-write "
                        "pr-create|pr-update|pr-draft|pr-stack-link JSON for each guarded PR effect.")
                else:
                    policy_instructions.extend(mapping.get("instructions", []))
            else:
                if (name != catalog_capability_role(context, "git_prepare_branch") or
                        skill.name != catalog_skill_role(context, "recover_interrupted_implementation")):
                    raise EvoError(f"adapter codex cannot enforce denied local capability {name}")
                codex_local_denied = True
            continue
        # Codex's approval boundary is native for outbound GitHub writes only:
        # it cannot scope an arbitrary local script or a generic shell command.
        codex_approval = (adapter_id == "codex" and name == "github.remote-write" and mapping
                          and mapping.get("approval-policy") == "on-request"
                          and mapping.get("requires-network") is True)
        if (not mapping or mapping.get("enforcement") != "native"
                or policy.get("workspace") not in mapping["workspaces"]
                or (adapter_id != "claude" and not codex_approval)):
            raise EvoError(f"adapter {adapter_id} cannot enforce capability {name} for {skill.name} with workspace={policy.get('workspace')}")
        if name in policy.get("deny-capabilities", []):
            if adapter_id != "claude":
                raise EvoError(f"adapter {adapter_id} cannot enforce denied capability {name} for {skill.name}")
            denied_grants.extend(mapping["allow-tools"])
        if name in policy.get("capabilities", []):
            if name in policy.get("deny-capabilities", []):
                raise EvoError(f"capability {name} required by {skill.name} is explicitly denied")
            if mapping["requires-network"] and (policy.get("network") == "disabled" or context.profiles[payload["profile"]]["resources"]["network"] == "disabled"):
                raise EvoError(f"capability {name} required by {skill.name} is blocked by network=disabled")
            if "project-script" in mapping:
                script = context.project / "scripts" / mapping["project-script"]
                if not script.is_file() or not os.access(script, os.X_OK):
                    raise EvoError(f"capability {name} requires an executable project script: {script}")
            required_grants[name] = mapping["allow-tools"]
            policy_instructions.extend(mapping.get("instructions", []))
    if (adapter_id == "codex" and "github.remote-write" in policy.get("capabilities", [])
            and skill.name == (context.skill_roles or {}).get("submit_stack_prs")):
        # This command needs two read-only lookups before its gated PR effect.
        # Keep the Claude policy and command translation unchanged.
        brokered.extend(("github.repo-view", "github.pr-list"))
        policy_instructions.append(
            "Use .ai-evo/bin/ai-evo-capability github.repo-view and "
            ".ai-evo/bin/ai-evo-capability github.pr-list BRANCH for PR discovery.")
    if adapter_id == "codex" and codex_local_denied and not brokered:
        raise EvoError(f"adapter codex cannot enforce denied local capability for {skill.name}")
    if adapter_id == "codex" and brokered:
        arguments.extend(["-c", 'approval_policy="never"'])
    if adapter_id == "codex" and required_grants:
        arguments.extend(["--ask-for-approval", "on-request"])
    grant_baseline = False
    for dimension in ("workspace", "network"):
        value = policy.get(dimension)
        if (dimension, value) == ("workspace", "read-write"):
            translation = adapter["execution-policy-translation"].get("workspace-read-write")
            if not translation:
                continue
        elif (dimension, value) not in {("workspace", "read-only"), ("network", "disabled")} and not (
                adapter_id == "codex" and dimension == "network" and (brokered or codex_remote_denied)):
            continue
        key = ("network-disabled" if adapter_id == "codex" and dimension == "network"
               and (brokered or codex_remote_denied) else f"{dimension}-{value}")
        translation = adapter["execution-policy-translation"].get(key)
        if not translation or translation.get("enforcement") != "native":
            raise EvoError(f"adapter {adapter_id} cannot enforce {key} for {skill.name}")
        translated = list(translation["cli-arguments"])
        # Extend only the adapter's policy baselines. Invocation, session and
        # profile ceilings are composed below and must never be widened.
        if required_grants and adapter_id == "claude":
            if "--allowedTools" not in translated:
                raise EvoError(f"adapter {adapter_id} cannot enforce capabilities: workspace translation has no native allowlist")
            index = translated.index("--allowedTools") + 1
            translated[index] += "," + ",".join(rule for rules in required_grants.values() for rule in rules)
            grant_baseline = True
        arguments.extend(translated)
        policy_instructions.extend(translation.get("instructions", []))
    if required_grants and not grant_baseline and adapter_id == "claude":
        arguments.extend(["--allowedTools", ",".join(rule for rules in required_grants.values() for rule in rules)])
    if denied_grants:
        arguments.extend(["--disallowedTools", ",".join(denied_grants)])
    if (required_grants or denied_grants) and adapter_id == "claude":
        arguments.append("--strict-mcp-config")
    deny_option = adapter["profile-translation"]["delegated-cli"].get("disallowed-tools-option") if adapter["profile-translation"]["delegated-cli"] else None
    command = adapter["invocation"]["command"]
    if adapter_id == "claude":
        try:
            arguments = normalize_claude_arguments(command[1:], arguments)
            for name, rules in required_grants.items():
                require_claude_grants(arguments, rules, name)
            for name in policy.get("deny-capabilities", []):
                require_claude_grants(arguments, [], name)
        except ClaudePolicyError as exc:
            raise EvoError(str(exc)) from exc
        command = command[:1]
    elif deny_option:
        compact, denied, index = [], [], 0
        while index < len(arguments):
            if arguments[index] == deny_option and index + 1 < len(arguments):
                denied.extend(arguments[index + 1].split(",")); index += 2
            else:
                compact.append(arguments[index]); index += 1
        if denied:
            compact.extend([deny_option, ",".join(dict.fromkeys(denied))])
        arguments = compact
    # A few catalog commands conduct a multi-turn dialogue in the invoking
    # session. Keep those local unless the caller explicitly delegates them.
    # Their native skill frontmatter chooses the turn model in Claude Code.
    apply_model = routed_choice is not None and (
        conversation_origin or executor != "current"
        or not requires_current_mode(context.model_routing, skill.name))
    if apply_model:
        payload["instructions"][0] = f"Use {routed_choice['reasoning']} reasoning effort."
        if adapter_id == "claude":
            if "--effort" in arguments:
                arguments[arguments.index("--effort") + 1] = routed_choice["reasoning"]
            else:
                arguments.extend(["--effort", routed_choice["reasoning"]])
            delegated_arguments = payload["delegated_cli_arguments"]
            if "--effort" in delegated_arguments:
                delegated_arguments[delegated_arguments.index("--effort") + 1] = routed_choice["reasoning"]
        elif adapter_id == "codex":
            arguments.extend(["-c", f'model_reasoning_effort="{routed_choice["reasoning"]}"'])
        arguments.extend(["--model", routed_choice["model"]])
    restrictive_policy = policy.get("workspace") == "read-only" or policy.get("network") == "disabled"
    output_contract = None
    if skill.output_schema is not None:
        output_contract = {"format": "text" if skill.output_schema.get("x-ai-evo-output-format") == "text" else "json-" + skill.output_schema["type"], "schema": skill.output_schema}
        if skill.output_presentation:
            output_contract["presentation"] = skill.output_presentation
    script_snapshot = None
    if skill.script_execution is not None:
        from .script_execution import snapshot
        script_snapshot = snapshot(context, skill)
        output_contract['script_output'] = script_snapshot['output']
    delegated = executor != "current" or conversation_origin or apply_model or script_snapshot is not None or hosted
    return {
        **({"output_contract": output_contract} if output_contract else {}),
        **({"script_execution": script_snapshot} if script_snapshot else {}),
        **({"input_contract": skill.input_contract} if skill.input_contract else {}),
        **({"execution": skill.execution_definition} if skill.execution_definition else {}),
        "executor": adapter_id,
        "mode": "delegated" if delegated else "current",
        "command": command,
        "prompt_delivery": adapter["invocation"].get("prompt-delivery", "argument-after-options"),
        "working_directory": str(context.repo),
        "cli_arguments": arguments,
        "execution_policy": policy,
        **({"broker_capabilities": brokered} if brokered else {}),
        **({"broker_recipe_execute": True} if adapter_id == "codex" and skill.recipe_coordinator else {}),
        "session": {
            "reuse": reuse,
            "resume_permitted": reuse != "never",
            "resume_supported": bool(adapter["invocation"].get("resume-arguments")),
            "resume_allowed": reuse != "never" and bool(adapter["invocation"].get("resume-arguments")),
            "corrections_only": reuse == "correction-only",
            "resume_arguments": adapter["invocation"].get("resume-arguments"),
        },
        "policy_instructions": list(dict.fromkeys(policy_instructions)),
        "profile": payload,
    }


def broker_arguments_match(planned: list[str], standard: list[str],
                           deep: list[str] | None, *, enforced: bool) -> bool:
    if enforced:
        return planned == standard or (deep is not None and planned == deep)
    suffix = planned[len(standard):]
    return (planned[:len(standard)] == standard
            and (not suffix or (len(suffix) == 2 and suffix[0] == "--model"
                                and re.fullmatch(r"[A-Za-z0-9._-]{1,80}", suffix[1]) is not None)))


def cmd_validate(_: argparse.Namespace) -> None:
    context, errors = load_context()
    if errors:
        raise EvoError("validation failed:\n" + "\n".join(f"- {error}" for error in errors))
    try:
        routing = ConversationRouting.from_project(context.repo, optional=True)
        if routing is not None or os.path.lexists(context.skills / "config/progression.yaml"):
            load_progression(context.repo)
    except ConversationError as exc:
        raise EvoError(f"validation failed:\n- {exc}") from exc
    print(f"Valid: {len(context.registry)} skills, {len(context.profiles)} effort profiles, {len(context.config['targets'])} targets.")


def cmd_catalog_describe(args: argparse.Namespace) -> None:
    context = validated_context()
    skill = context.registry.get(args.name)
    expected_kind = "command" if args.kind == "cmd" else "recipe"
    if skill is None or skill.kind != expected_kind or skill.internal:
        raise EvoError(f"unknown {args.kind} {args.name}")
    frontmatter, _ = parse_frontmatter(skill.path)
    glossary_path = context.skills / "catalog/recipe-input-glossary.yaml"
    glossary = load_yaml(glossary_path)["inputs"] if glossary_path.is_file() else {}
    if skill.input_contract:
        from .input_contract import input_glossary
        glossary = input_glossary(skill.input_contract)
    print(render_description(skill.name, frontmatter["description"], skill.inputs,
                             glossary, format=args.format, prefix="!" if args.format == "discord" else ""))


def managed_link(path: Path, source_roots: list[Path]) -> bool:
    if not path.is_symlink():
        return False
    try:
        target = path.parent / os.readlink(path)
        try:
            # Strict resolution detects loops even on Python versions where
            # strict=False returns an unresolved path instead of raising.
            target = target.resolve(strict=True)
        except FileNotFoundError:
            # Deleted catalog entries still leave managed links to remove.
            target = target.resolve(strict=False)
    except (OSError, RuntimeError):
        # Ownership cannot be established: preserve the link as unmanaged.
        return False
    return any(target == root or root in target.parents for root in source_roots)


def cmd_sync(args: argparse.Namespace) -> None:
    context = validated_context()
    source_roots = [(context.skills / "catalog").resolve(), (context.skills / "custom").resolve()]
    actions: list[tuple[str, Path, Path | None]] = []
    physical_ignores: list[tuple[str, str]] = []
    for target in context.config["targets"]:
        desired = {
            name: skill
            for name, skill in context.registry.items()
            if target["enabled"] and skill.kind != "step" and not skill.internal
        }
        directory = context.repo / target["path"]
        resolved_directory = directory.resolve(strict=False)
        # Every configured target can change after init, with or without aliases.
        # Ignore only generated entries and escape Git's pattern metacharacters.
        for name in desired:
            relative = (resolved_directory / name).relative_to(context.repo).as_posix()
            escaped = ''.join('\\' + char if char in '\\*?[] ' else char for char in relative)
            physical_ignores.append(('/' + escaped, relative))
        for existing in directory.iterdir() if directory.exists() else []:
            if managed_link(existing, source_roots) and existing.name not in desired:
                actions.append(("remove", existing, None))
        for name, skill in desired.items():
            link = directory / name
            if link.lexists() if hasattr(link, "lexists") else os.path.lexists(link):
                if link.is_symlink() and managed_link(link, source_roots) and link.resolve(strict=False) == skill.path.parent.resolve():
                    continue
                if link.is_symlink() and managed_link(link, source_roots):
                    actions.append(("remove", link, None))
                else:
                    raise EvoError(f"{link}: collision with unmanaged file, directory or symlink")
            actions.append(("link", link, skill.path.parent))
    if physical_ignores and not args.dry_run:
        append_sync_ignores(
            context.repo, context.config.get("ignore-file", "git-exclude"), physical_ignores
        )
    for operation, path, target in actions:
        if args.dry_run:
            print(f"would {operation}: {path}" + (f" -> {target}" if target else ""))
            continue
        if operation == "remove":
            path.unlink(missing_ok=True)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            # Relative symlinks are interpreted from the physical parent directory.
            relative = os.path.relpath(target, path.parent.resolve())
            path.symlink_to(relative, target_is_directory=True)
            print(f"linked: {path} -> {relative}")
    if not actions:
        print("Already synchronized.")


def render(template: Path, replacements: dict[str, str]) -> str:
    text = template.read_text(encoding="utf-8")
    for key, value in replacements.items():
        text = text.replace(f"<{key}>", value)
    return text


def append_ignore(path: Path, patterns: list[str]) -> None:
    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    missing = [pattern for pattern in patterns if pattern not in existing.splitlines()]
    if missing:
        suffix = "\n" if existing and not existing.endswith("\n\n") else ""
        path.write_text(existing + suffix + "# AI Evo Skills\n" + "\n".join(missing) + "\n", encoding="utf-8")


def ignored_by_git(repo: Path, path: str) -> bool:
    """Return whether Git ignores path through any configured ignore source."""
    result = subprocess.run(
        ["git", "check-ignore", "-q", "--no-index", "--", path],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode == 0:
        return True
    if result.returncode == 1:
        return False
    detail = result.stderr.strip() or "git check-ignore failed"
    raise EvoError(detail)


def git_exclude_file(repo: Path) -> Path:
    result = subprocess.run(
        ["git", "rev-parse", "--git-path", "info/exclude"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode:
        raise EvoError(result.stderr.strip() or "could not locate Git exclude file")
    path = Path(result.stdout.strip())
    return path if path.is_absolute() else repo / path


def append_sync_ignores(repo: Path, destination: str, patterns: list[tuple[str, str]]) -> None:
    """Add only generated links which Git does not already ignore."""
    if destination == "none":
        return
    missing = [pattern for pattern, path in patterns if not ignored_by_git(repo, path)]
    if not missing:
        return
    if destination == "gitignore":
        path = repo / ".gitignore"
    else:
        path = git_exclude_file(repo)
        path.parent.mkdir(parents=True, exist_ok=True)
    append_ignore(path, missing)


def require_directory_path(path: Path) -> None:
    """Reject a path whose existing prefix cannot be used as a directory."""
    candidate = path
    while not os.path.lexists(candidate):
        candidate = candidate.parent
    if not candidate.is_dir():
        raise EvoError(f"{candidate}: expected a directory")


def ensure_short_name(name: str, namespace: str) -> None:
    if name.startswith(namespace + "-"):
        raise EvoError(f"pass the unprefixed name; namespace {namespace}- is added automatically")
    if not SHORT_RE.fullmatch(name):
        raise EvoError("name must use lowercase ASCII words separated by hyphens")


def cmd_create(args: argparse.Namespace) -> None:
    context = validated_context(for_creation=True)
    namespace, short = context.config["namespace"], args.name
    marker = {"command": "cmd", "step": "step", "recipe": "recipe"}.get(args.create_kind)
    if marker:
        if short.startswith(namespace + "-"):
            suggestion = short[len(namespace) + 1:]
            while suggestion.startswith(marker + "-"):
                suggestion = suggestion[len(marker) + 1:]
            suggestion = suggestion if suggestion and suggestion != marker else "<name>"
            raise EvoError(f"pass the unprefixed {args.create_kind} name {suggestion!r}; {namespace}-{marker}- is added automatically")
        if short == marker or short.startswith(marker + "-"):
            suggestion = short
            while suggestion.startswith(marker + "-"):
                suggestion = suggestion[len(marker) + 1:]
            suggestion = suggestion if suggestion and suggestion != marker else "<name>"
            raise EvoError(f"pass the unprefixed {args.create_kind} name {suggestion!r}; {namespace}-{marker}- is added automatically")
        foreign = re.fullmatch(fr"([a-z]{{3,6}})-{marker}-(.+)", short)
        if foreign:
            raise EvoError(f"{args.create_kind} namespace {foreign[1]!r} does not match project namespace {namespace!r}; "
                           f"pass the unprefixed name {foreign[2]!r}")
    ensure_short_name(short, namespace)
    name = f"{namespace}-{marker}-{short}" if marker else f"{namespace}-{short}"
    if len(name) > 64:
        raise EvoError("namespaced artifact name must not exceed 64 characters")
    if args.create_kind in {"command", "step", "recipe"} and name in context.registry:
        existing = context.registry[name]
        raise EvoError(f"skill name {name} is already used by {existing.path.parent}")
    replacements = {"namespace": namespace, "skill-name": short, "profile-name": short}
    if args.create_kind == "command":
        destination = context.skills / "catalog/commands" / name
        files = [(context.engine / "templates/skills/command.SKILL.tpl.md", destination / "SKILL.md"),
                 (context.engine / "templates/skills/command.input.schema.tpl.json", destination / "references/input.schema.json"),
                 (context.engine / "templates/skills/command.output.schema.tpl.json", destination / "references/output.schema.json"),
                 (context.engine / "templates/skills/command.output.tpl.json", destination / "references/output.tpl.json"),
                 (context.engine / "templates/skills/command.output.md.tpl", destination / "references/output.md.tpl"),
                 (context.engine / "templates/skills/command.execution.tpl.json", destination / "references/execution.json")]
    elif args.create_kind == "step":
        destination = context.skills / "catalog/recipes/_steps" / name
        files = [(context.engine / "templates/skills/step.SKILL.tpl.md", destination / "SKILL.md")]
    elif args.create_kind == "recipe":
        base = "catalog/recipes" if args.catalog else "custom/recipes"
        destination = context.skills / base / name
        files = [
            (context.engine / "templates/skills/recipe.SKILL.tpl.md", destination / "SKILL.md"),
            (context.engine / "templates/skills/recipe.tpl.yaml", destination / "recipe.yaml"),
            (context.engine / "templates/skills/recipe.input.schema.tpl.json", destination / "references/input.schema.json"),
        ]
    else:
        destination = context.skills / "config/effort-profiles"
        files = [(context.engine / "templates/skills/effort-profile.tpl.yaml", destination / f"{name}.yaml")]
    collisions = [str(dst) for _, dst in files if os.path.lexists(dst)]
    if collisions:
        raise EvoError("refusing to overwrite: " + ", ".join(collisions))
    rendered = [(destination_file, render(source, replacements)) for source, destination_file in files]
    for destination_file, _ in rendered:
        require_directory_path(destination_file.parent)
        if not is_within(destination_file.parent, context.project):
            raise EvoError(f"{destination_file.parent}: destination resolves outside the project area")

    created_files: list[Path] = []
    created_directories: list[Path] = []
    try:
        for destination_file, content in rendered:
            missing: list[Path] = []
            candidate = destination_file.parent
            while not os.path.lexists(candidate):
                missing.append(candidate)
                candidate = candidate.parent
            destination_file.parent.mkdir(parents=True, exist_ok=True)
            created_directories.extend(reversed(missing))
            created_files.append(destination_file)
            destination_file.write_text(content, encoding="utf-8")
    except Exception:
        for path in reversed(created_files):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        for directory in reversed(created_directories):
            try:
                directory.rmdir()
            except OSError:
                pass
        raise
    for destination_file, _ in rendered:
        print(f"created: {destination_file}")
    print("Complete every TODO before running validate or sync.")


def _init_prompt(label: str, default: str | None = None) -> str:
    if not sys.stdin.isatty():
        raise EvoError(f"{label}: supply the corresponding option in non-interactive mode")
    try:
        value = input(f"{label}{f' [{default}]' if default else ''}: ").strip()
    except (EOFError, KeyboardInterrupt) as exc:
        raise EvoError("workspace initialization cancelled") from exc
    result = value or default
    if not result:
        raise EvoError(f"{label} is required")
    return result


def _normalized_project_name(name: str) -> str:
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", ascii_name.lower())).strip("-") or "project"


def _core_checkout_root() -> Path:
    configured = os.environ.get("AI_EVO_CORE_ROOT")
    if configured:
        return Path(configured).resolve()
    executable = Path(sys.argv[0]).resolve()
    if executable.parent.name == "bin" and executable.parent.parent.name == ".venv":
        return executable.parents[2]
    return Path(__file__).resolve().parents[3]


def _bootstrap_init(args: argparse.Namespace, core: Path) -> None:
    target_text = args.project_root or _init_prompt("Application project Git root")
    try:
        target = Path(target_text).expanduser().resolve(strict=True)
    except OSError as exc:
        raise EvoError(f"application project root is unavailable: {target_text}: {exc}") from exc
    if not target.is_dir() or target == core:
        raise EvoError("application project root must be an existing directory separate from the core checkout")
    result = subprocess.run(("git", "-C", str(target), "rev-parse", "--show-toplevel"),
                            capture_output=True, text=True, check=False)
    if result.returncode or Path(result.stdout.strip()).resolve() != target:
        raise EvoError(f"{target}: expected the root of an existing application Git repository")

    core_link = target / ".ai-evo"
    if os.path.lexists(core_link):
        if not core_link.is_symlink() or not core_link.is_dir() or core_link.resolve() != core:
            raise EvoError(f"{core_link}: existing core link does not point to {core}; preserve it and resolve the conflict")

    normalized = _normalized_project_name(target.name)
    choices: list[tuple[Path, Path]] = []
    for label, option, suffix in (("Project catalog directory", args.project_dir, "prj"),
                                  ("Developer work directory", args.work_dir, "work")):
        link = target / f".ai-evo-{suffix}"
        if os.path.lexists(link):
            if not link.is_symlink() or not link.is_dir():
                raise EvoError(f"{link}: expected a valid directory symlink; move or reconcile the existing path first")
            destination = link.resolve(strict=True)
            if option and Path(option).expanduser().resolve(strict=False) != destination:
                raise EvoError(f"{link}: existing link differs from requested {label.lower()}")
        else:
            default = core.parent / f"{normalized}-ai-evo-{suffix}"
            selected = option or (str(default) if not sys.stdin.isatty() else _init_prompt(label, str(default)))
            destination = Path(selected).expanduser().resolve(strict=False)
            if option is None and destination == default and os.path.lexists(destination):
                raise EvoError(f"{destination}: default directory already exists without a target link; "
                               f"choose it explicitly with --{'project' if suffix == 'prj' else 'work'}-dir "
                               "only if it belongs to this project")
        if (destination == core or destination.is_relative_to(core)
                or destination == target or destination.is_relative_to(target)):
            raise EvoError(f"{destination}: {label.lower()} must be outside the core and application checkouts")
        if os.path.lexists(destination) and (destination.is_symlink() or not destination.is_dir()):
            raise EvoError(f"{destination}: expected a real directory or an unused path")
        choices.append((link, destination))
    project_dir, work_dir = (item[1] for item in choices)
    if (project_dir == work_dir or project_dir.is_relative_to(work_dir)
            or work_dir.is_relative_to(project_dir)):
        raise EvoError("project catalog and developer work directories must be separate")
    if not args.namespace:
        args.namespace = _init_prompt("Namespace (3-6 lowercase ASCII letters)")
    if not args.adapter:
        value = _init_prompt("AI adapters (codex, claude or both)", "codex")
        args.adapter = [item for item in re.split(r"[,\s]+", value) if item]

    created_links: list[Path] = []
    created_directories: list[Path] = []
    previous_cwd = Path.cwd()
    try:
        for _, destination in choices:
            missing: list[Path] = []
            candidate = destination
            while not os.path.lexists(candidate):
                missing.append(candidate)
                candidate = candidate.parent
            destination.mkdir(mode=0o700 if destination == work_dir else 0o777,
                              parents=True, exist_ok=True)
            created_directories.extend(reversed(missing))
        for link, destination in ((core_link, core), *choices):
            if not os.path.lexists(link):
                link.symlink_to(destination, target_is_directory=True)
                created_links.append(link)
        os.chdir(target)
        _cmd_init_project(args)
    except Exception:
        for link in reversed(created_links):
            link.unlink(missing_ok=True)
        for directory in reversed(created_directories):
            try:
                directory.rmdir()
            except OSError:
                pass
        raise
    finally:
        os.chdir(previous_cwd)
    print(f"Initialized application project: {target}")
    print(f"Core: {core_link} -> {core}")
    for link, destination in choices:
        print(f"{link} -> {destination}")
    print("Next: author project skills, then run workspace setup, catalog validate and workspace publish from the application checkout.")


def cmd_init(args: argparse.Namespace) -> None:
    core = _core_checkout_root()
    if args.project_root or Path.cwd().resolve() == core or repo_root() == core:
        _bootstrap_init(args, core)
        return
    if args.project_dir or args.work_dir:
        raise EvoError("--project-dir and --work-dir require --project-root or invocation from the core checkout")
    if not args.adapter:
        value = _init_prompt("AI adapters (codex, claude or both)", "codex")
        args.adapter = [item for item in re.split(r"[,\s]+", value) if item]
    _cmd_init_project(args)


def _cmd_init_project(args: argparse.Namespace) -> None:
    repo = repo_root()
    engine = repo / ".ai-evo"
    project = repo / ".ai-evo-prj"
    work = repo / ".ai-evo-work"
    skills = project / "skills"
    config_path = repo / ".ai-evo-skills.yaml"
    already_initialized = os.path.lexists(config_path)
    if already_initialized and not config_path.is_file():
        raise EvoError(f"{config_path}: existing configuration is not a file")
    namespace = args.namespace
    if not namespace:
        if not sys.stdin.isatty():
            raise EvoError("--namespace is required in non-interactive mode")
        namespace = input("Namespace (3-6 lowercase ASCII letters): ").strip()
    if not re.fullmatch(r"[a-z]{3,6}", namespace):
        raise EvoError("namespace must contain 3-6 lowercase ASCII letters")
    if len(args.adapter) != len(set(args.adapter)):
        raise EvoError("each adapter may be enabled only once")
    if not engine.is_dir():
        raise EvoError(
            f"{engine}: missing project engine link; run init from the application Git worktree, "
            "not from inside the AI Evo engine checkout"
        )
    targets = []
    entrypoint_paths: list[str] = []
    entries_to_create: list[tuple[Path, Path]] = []
    for adapter_id in args.adapter:
        path = engine / "adapters" / f"{adapter_id}.yaml"
        if not path.exists():
            raise EvoError(f"unknown adapter {adapter_id}")
        adapter = load_yaml(path)
        validation = adapter_errors(adapter, engine, adapter_id)
        if validation:
            raise EvoError("invalid adapter:\n" + "\n".join(validation))
        for key in ("project-skill-path",):
            candidate = Path(adapter[key])
            if candidate.is_absolute() or ".." in candidate.parts or candidate == Path("."):
                raise EvoError(f"{path}: {key} must be a project-relative child path")
        entry_path = Path(adapter["project-entrypoint"]["path"])
        template_path = Path(adapter["project-entrypoint"]["template"])
        if any(candidate.is_absolute() or ".." in candidate.parts or candidate == Path(".") for candidate in (entry_path, template_path)):
            raise EvoError(f"{path}: entrypoint paths must be relative child paths and may not contain ..")
        targets.append({"id": adapter_id, "adapter": adapter_id, "path": adapter["project-skill-path"], "enabled": True})
        entrypoint_paths.append(entry_path.as_posix())
        entry = repo / adapter["project-entrypoint"]["path"]
        if os.path.lexists(entry):
            if not entry.is_file():
                raise EvoError(f"{entry}: existing adapter entrypoint is not a file")
            required_reference = adapter["project-entrypoint"].get("must-reference")
            if required_reference and required_reference not in entry.read_text(encoding="utf-8"):
                raise EvoError(f"{entry}: existing file must reference {required_reference}")
        else:
            template = engine / adapter["project-entrypoint"]["template"]
            if not template.is_file():
                raise EvoError(f"{template}: missing adapter entrypoint template")
            entries_to_create.append((entry, template))
    target_errors = target_path_errors(repo, skills, targets, config_path)
    if target_errors:
        raise EvoError("invalid publication targets:\n" + "\n".join(target_errors))
    config = {
        "version": PROTOCOL_VERSION,
        "namespace": namespace,
        "ignore-file": "git-exclude",
        "targets": targets,
    }
    existing_config: Any = None
    if already_initialized:
        existing_config = load_yaml(config_path)
        if not isinstance(existing_config, dict):
            raise EvoError(f"{config_path}: existing initialization configuration must be a mapping")
        existing_namespace = existing_config.get("namespace")
        if existing_namespace != namespace:
            raise EvoError(
                f"{config_path}: already initialized with namespace {existing_namespace!r}; "
                f"requested {namespace!r}"
            )
        existing_targets = existing_config.get("targets")
        existing_adapters = (
            sorted(target.get("adapter") for target in existing_targets if isinstance(target, dict))
            if isinstance(existing_targets, list)
            and all(isinstance(target, dict) and isinstance(target.get("adapter"), str)
                    for target in existing_targets)
            else None
        )
        requested_adapters = sorted(args.adapter)
        if existing_adapters != requested_adapters:
            raise EvoError(
                f"{config_path}: already initialized with adapters {existing_adapters!r}; "
                f"requested {requested_adapters!r}"
            )
    profile = skills / "config/effort-profiles" / f"{namespace}-default.yaml"
    generated = [
        (project / "entrypoint.md", engine / "templates/project/entrypoint.tpl.md"),
        (project / "component-map.md", engine / "templates/project/component-map.tpl.md"),
        (project / "README.md", engine / "templates/project/README.tpl.md"),
        (project / "setup.yaml", engine / "templates/project/setup.tpl.yaml"),
        (project / "directives/README.md", engine / "templates/directives/README.tpl.md"),
    ]
    if not already_initialized:
        generated.append((skills / "catalog/recipe-input-glossary.yaml",
                          engine / "templates/project/recipe-input-glossary.tpl.yaml"))
    profile_template = engine / "templates/skills/effort-profile.tpl.yaml"
    missing_templates = [str(template) for _, template in generated if not template.is_file()]
    if not profile_template.is_file():
        missing_templates.append(str(profile_template))
    if missing_templates:
        raise EvoError("missing engine templates: " + ", ".join(missing_templates))

    default_profiles = list((skills / "config/effort-profiles").glob("*-default.yaml"))
    if os.path.lexists(profile):
        profile_data = load_yaml(profile)
        profile_errors = schema_errors(
            profile_data, engine / "schemas/effort-profile.schema.json", profile
        )
        if profile_errors or not isinstance(profile_data, dict) or profile_data.get("name") != profile.stem:
            details = profile_errors or [f"{profile}: name must equal filename"]
            raise EvoError("existing default profile is invalid:\n" + "\n".join(details))
        create_profile = False
    else:
        other_defaults = [path for path in default_profiles if path != profile]
        if other_defaults:
            raise EvoError(
                f"{project}: appears initialized for another namespace: "
                + ", ".join(path.name for path in other_defaults)
            )
        create_profile = True

    project_directories = [
        project,
        skills / "catalog/commands",
        skills / "catalog/recipes",
        skills / "catalog/recipes/_steps",
        skills / "catalog/recipes/_iterations",
        skills / "custom/recipes",
        profile.parent,
        *(destination.parent for destination, _ in generated),
    ]
    entry_directories = [entry.parent for entry, _ in entries_to_create]
    required_directories = [*project_directories, work, *entry_directories]
    for directory in project_directories:
        require_directory_path(directory)
        if directory != project and not is_within(directory, project):
            raise EvoError(f"{directory}: project directory resolves outside the project area")
    for directory in entry_directories:
        require_directory_path(directory)
        if not is_within(directory, repo):
            raise EvoError(f"{directory}: adapter entrypoint directory resolves outside the Git worktree")
    require_directory_path(work)
    for destination, _ in generated:
        if os.path.lexists(destination) and not destination.is_file():
            raise EvoError(f"{destination}: existing generated path is not a file")
    for ignore in (repo / ".gitignore", project / ".gitignore", work / ".gitignore"):
        if os.path.lexists(ignore) and not ignore.is_file():
            raise EvoError(f"{ignore}: ignore path is not a file")

    rendered_generated = [
        (destination, render(template, {"namespace": namespace}))
        for destination, template in generated
        if not destination.exists()
    ]
    rendered_entries = [
        (entry, template.read_text(encoding="utf-8")) for entry, template in entries_to_create
    ]
    profile_content = render(
        profile_template, {"namespace": namespace, "profile-name": "default"}
    ).replace(
        'description: "TODO: describe the resource and output policy."',
        "description: Default resource-conscious profile for this project.",
    )
    app_ignores = [".ai-evo", ".ai-evo-work"]
    if project.is_symlink():
        app_ignores.append(".ai-evo-prj")
    app_ignores.extend(f"!{path}" for path in entrypoint_paths)

    if already_initialized:
        def normalized_configuration(value: dict[str, Any]) -> dict[str, Any]:
            normalized = dict(value)
            if isinstance(normalized.get("targets"), list):
                normalized["targets"] = sorted(
                    normalized["targets"],
                    key=lambda target: target.get("id", "") if isinstance(target, dict) else "",
                )
            return normalized

        if normalized_configuration(existing_config) != normalized_configuration(config):
            raise EvoError(
                f"{config_path}: existing initialization configuration differs from the requested "
                "configuration; refusing to modify it"
            )
        incomplete = [
            str(path)
            for path in required_directories
            if not path.is_dir()
        ]
        incomplete.extend(str(destination) for destination, _ in generated if not destination.is_file())
        incomplete.extend(str(entry) for entry, _ in entries_to_create)
        if create_profile:
            incomplete.append(str(profile))
        if incomplete:
            raise EvoError(
                f"{config_path}: existing initialization is incomplete; refusing to modify: "
                + ", ".join(dict.fromkeys(incomplete))
            )
        print(f"Already initialized: {config_path} matches the requested configuration.")
        return

    created_files: list[Path] = []
    created_directories: list[Path] = []
    ignore_snapshots = {
        path: path.read_bytes() if path.exists() else None
        for path in (repo / ".gitignore", project / ".gitignore", work / ".gitignore")
    }
    messages: list[str] = []

    def ensure_directory(directory: Path) -> None:
        missing: list[Path] = []
        candidate = directory
        while not os.path.lexists(candidate):
            missing.append(candidate)
            candidate = candidate.parent
        directory.mkdir(mode=0o700 if directory == work else 0o777,
                        parents=True, exist_ok=True)
        created_directories.extend(reversed(missing))

    def write_new(path: Path, content: str) -> None:
        ensure_directory(path.parent)
        created_files.append(path)
        path.write_text(content, encoding="utf-8")
        messages.append(f"created: {path}")

    try:
        for directory in required_directories:
            ensure_directory(directory)
        for destination, content in rendered_generated:
            write_new(destination, content)
        for entry, content in rendered_entries:
            write_new(entry, content)
        write_new(config_path, yaml.safe_dump(config, sort_keys=False))
        if create_profile:
            write_new(profile, profile_content)
        append_ignore(repo / ".gitignore", app_ignores)
        append_ignore(
            project / ".gitignore", ["skills/custom/", f"{namespace}-current-developer.md"]
        )
        append_ignore(work / ".gitignore", [
            "/integrations/connectors/github/config.json",
            "/integrations/connectors/discord/accounts.json",
            "/integrations/connectors/discord/config.json",
            "/integrations/connectors/discord/secrets.json",
            "/integrations/sessions/claude/",
            "*.log", "*.pid", "*.lock", "runtime/",
        ])
    except Exception:
        for path, content in ignore_snapshots.items():
            try:
                if content is None:
                    path.unlink(missing_ok=True)
                else:
                    path.write_bytes(content)
            except OSError:
                pass
        for path in reversed(created_files):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        for directory in reversed(created_directories):
            try:
                directory.rmdir()
            except OSError:
                pass
        raise
    for message in messages:
        print(message)


def resolve_value(value: str, inputs: dict[str, Any], outputs: dict[str, Any]) -> Any:
    variable = parse_variable(value)
    if not variable:
        return value
    if variable[0] == "inputs":
        return inputs[variable[1]]
    value = outputs[variable[1]]
    if variable[0] == "steps_sha256":
        if value.get("type") == "ai-evo-compiled-output":
            return {**value, "digest": True}
        return {"type": "ai-evo-step-output-sha256", "step": value["step"]}
    return value


def step_output_reference(step_id: str) -> dict[str, str]:
    """Return the documented runtime placeholder for a prior step result."""
    return {"type": STEP_OUTPUT_REFERENCE_TYPE, "step": step_id}


def foreach_item_reference() -> dict[str, str]:
    """Return the runtime placeholder for the current for_each item."""
    return {"type": FOREACH_ITEM_REFERENCE_TYPE}


def cmd_profile_resolve(args: argparse.Namespace) -> None:
    context = validated_context()
    print(json.dumps(profile_payload(context, args.profile, args.adapter), indent=2))


def resolved_handoff(skill: Skill, recipe: bool) -> dict[str, Any]:
    return {
        "type": "ai-evo-resolved-command",
        "version": PROTOCOL_VERSION,
        "planning": {"command": "resolved", "recipe": "resolved" if recipe else "not-applicable"},
        "allow_planning": False,
        "recipe_coordinator": skill.recipe_coordinator and not recipe,
        "skill_content": skill.path.read_text(encoding="utf-8"),
    }


def read_only_broker_argv(command: list[str], options: list[str], argv: list[str],
                          scratch: Path) -> list[str]:
    """Keep the project read-only while allowing Codex to write broker requests."""
    prefix = [*command, *options]
    if argv[:len(prefix)] != prefix:
        raise EvoError("read-only broker command differs from its resolved plan")
    sandbox_index = options.index("--sandbox") if "--sandbox" in options else -1
    if sandbox_index < 0 or sandbox_index + 1 >= len(options) or options[sandbox_index + 1] != "read-only":
        raise EvoError("read-only broker requires the declared sandbox")
    broker_options = list(options)
    broker_options[sandbox_index + 1] = "workspace-write"
    return [*command, *broker_options, "-C", str(scratch),
            "--skip-git-repo-check", *argv[len(prefix):]]


def cmd_command_finalize(args: argparse.Namespace) -> None:
    from .output_contract import finalize_current, strict_json
    try:
        plan = strict_json(args.plan.read_text(encoding='utf-8'))
        result, status = finalize_current(plan, args.input.read_bytes(), args.artifacts_dir)
    except ValueError as exc:
        raise EvoError(str(exc)) from exc
    try:
        sys.stdout.buffer.write(result['wire'].encode('utf-8'))
        sys.stdout.buffer.flush()
    except OSError as exc:
        diagnostic = args.artifacts_dir / 'diagnostic.json'
        data = strict_json(diagnostic.read_text(encoding='utf-8'))
        data.update(exit_code=1, code='output-delivery-failed', message=str(exc))
        diagnostic.write_text(json.dumps(data) + '\n', encoding='utf-8')
        raise EvoError('output delivery failed; recover the saved result without executing again') from exc
    raise SystemExit(status)


def cmd_command_execute(args: argparse.Namespace) -> None:
    """Consume a trusted local plan without reading or planning the catalog again."""
    try:
        step = json.load(sys.stdin)
    except (ValueError, OSError) as exc:
        raise EvoError(f"invalid execution plan JSON: {exc}") from exc
    validate_plan(step)
    application = step["application"]
    if 'script_execution' in application:
        if args.resume_session or args.correction:
            raise EvoError('script commands do not support AI session resume or correction')
        from .script_execution import execute
        context = validated_context()
        artifacts = args.artifacts_dir
        if artifacts is None and sys.stderr.isatty():
            import tempfile
            artifacts = Path(tempfile.mkdtemp(prefix='ai-evo-command-'))
        status = execute(context, step, timeout=args.timeout, artifacts_dir=artifacts)
        if status == 3 and artifacts is not None and sys.stderr.isatty():
            from .catalog_confirmation import terminal_answer
            output = Path(artifacts) / 'output.json'
            if output.is_file() and terminal_answer(context.repo, json.loads(output.read_text())):
                status = execute(context, step, timeout=args.timeout, artifacts_dir=Path(str(artifacts)+'-answered'))
        raise SystemExit(status)
    host_definition = application.get('execution', {})
    if host_definition.get('kind') == 'host':
        if getattr(args, 'resume_session', None) or getattr(args, 'correction', False):
            raise EvoError('host commands use their existing recovery protocol, not AI session resume')
        context = validated_context()
        from .command_execution import validate_host_binding
        skill = context.registry.get(step.get('uses') or step.get('command'))
        if skill is None or skill.execution_definition != host_definition:
            raise EvoError('host execution differs from the current catalog; replan')
        validate_host_binding(context, skill, host_definition)
        if host_definition['handler'] == 'save_worklog_output':
            from .conversation_skill_runner import _record_worklog_transition
            from .output_contract import prepare_result, persist_result
            transition = {'status': 'ready', 'step': {**step, 'uses': skill.name}}
            try:
                raw = _record_worklog_transition(transition, args.timeout)
            except RuntimeError as exc:
                raise EvoError(str(exc)) from exc
            result = prepare_result(raw.encode('utf-8'), application['output_contract'], compiled=True)
            if args.artifacts_dir:
                directory = Path(args.artifacts_dir)
                directory.mkdir(parents=True, exist_ok=True)
                persist_result(directory, result)
                (directory / 'native.stdout').write_bytes(raw.encode('utf-8'))
                diagnostic = {'source': 'host-recorder', 'native_exit_code': 0, 'exit_code': 0, 'code': 'completed'}
                (directory / 'diagnostic.json').write_text(json.dumps(diagnostic) + '\n', encoding='utf-8')
            try:
                sys.stdout.write(result['wire'])
                sys.stdout.flush()
            except OSError as exc:
                if args.artifacts_dir:
                    diagnostic.update(exit_code=1, code='output-delivery-failed', message=str(exc))
                    (directory / 'diagnostic.json').write_text(json.dumps(diagnostic) + '\n', encoding='utf-8')
                raise EvoError('host recorder delivery failed; recover saved output without repeating the record') from exc
            return
    # A mapped supervisor is orchestrated by the host for every adapter, not by an AI shell.
    if step.get("handoff", {}).get("recipe_coordinator"):
        context = validated_context()
        if (step.get("uses") or step.get("command")) == (context.skill_roles or {}).get("supervisor_workflow"):
            if args.resume_session or args.correction:
                raise EvoError("supervisor resume uses its durable runtime journal, not an AI session")
            from .supervisor_runtime import execute_host
            artifacts = args.artifacts_dir
            if artifacts is None:
                import tempfile
                artifacts = Path(tempfile.mkdtemp(prefix="ai-evo-supervisor-"))
            result = execute_host(context, step, artifacts_dir=artifacts, timeout=args.timeout)
            try:
                sys.stdout.write(result['wire'])
                sys.stdout.flush()
            except OSError as exc:
                diagnostic = Path(artifacts) / 'diagnostic.json'
                data = json.loads(diagnostic.read_text(encoding='utf-8'))
                data.update(exit_code=1, code='output-delivery-failed', message=str(exc))
                diagnostic.write_text(json.dumps(data) + '\n', encoding='utf-8')
                raise EvoError('supervisor output delivery failed; recover its saved result without executing again') from exc
            raise SystemExit(3 if result['paused'] else 0)
    if args.conversation_origin and step.get("uses") == (validated_context().skill_roles or {}).get("save_worklog_output"):
        from .conversation_skill_runner import _record_worklog_transition
        sys.stdout.write(_record_worklog_transition({"status": "ready", "step": step}, args.timeout))
        sys.stdout.flush()
        return
    if args.conversation_origin and step.get("uses") == (validated_context().skill_roles or {}).get("issue_analysis_record"):
        from .conversation_skill_runner import _record_analysis_transition
        print(_record_analysis_transition({"status": "ready", "step": step}, args.timeout))
        return
    command, options = application["command"], application["cli_arguments"]
    directory, delivery = application["working_directory"], application["prompt_delivery"]
    if (step.get("uses") and step.get("with", {}).get("working_directory")
            and application.get("execution_policy", {}).get("workspace") == "read-only"):
        directory = review_worktree_directory(validated_context(), step, directory)
        application["working_directory"] = directory
    argv = [*command, *options]
    if args.resume_session:
        session = application.get("session", {})
        if not isinstance(session, dict) or session.get("reuse") not in ("correction-only", "always"):
            raise EvoError("the resolved profile forbids session reuse")
        if session["reuse"] == "correction-only" and not args.correction:
            raise EvoError("this profile permits resume only with --correction after a failed step")
        resume = session.get("resume_arguments")
        if not isinstance(resume, list) or not resume or not all(isinstance(value, str) for value in resume):
            raise EvoError("this adapter does not define native session resume arguments")
        if args.resume_session.startswith("-"):
            raise EvoError("invalid session id")
        argv.extend(value.replace("<session-id>", args.resume_session) for value in resume)
    elif args.correction:
        raise EvoError("--correction requires --resume-session")
    coordinator = step["handoff"].get("recipe_coordinator", False)
    instructions = ([
        "Coordinate the recipe selected by the supervisor decision using recipe plan, runtime recipe advance, runtime recipe recover and runtime command execute.",
        "Do not invoke command plan. Use only resolved plans and delegated steps accepted by the recipe runtime.",
        "Keep AI_EVO_EXECUTION_HANDOFF=resolved and AI_EVO_EXECUTION_SCOPE=recipe-coordinator in this process; delegated children do not inherit the coordinator scope.",
    ] if coordinator else [
        "Execute this already planned command directly; do not invoke command plan or recipe plan.",
        "The resolved plan supplies authoritative inputs, working directory, policy, profile and CLI arguments.",
        "Skip planning and delegation instructions in skill_content; perform its task and return its result.",
        "Do not remove AI_EVO_EXECUTION_HANDOFF or attempt to bypass the no-replanning guard.",
    ])
    if coordinator and application["executor"] == "codex":
        instructions[0] = ("Coordinate the supervisor report, assignment and decision. "
                           "After recording an execute-recipe decision, call the host capability "
                           "ai-evo.recipe-execute and use its verified result.")
        instructions[1] = "Do not invoke recipe plan, advance or command execute in the Codex sandbox."
    envelope = {
        "type": "ai-evo-execution-handoff",
        "version": PROTOCOL_VERSION,
        "instructions": instructions,
        "correction": args.correction,
        "plan": step,
    }
    if application.get("broker_capabilities"):
        envelope["instructions"].append(
            "Use .ai-evo/bin/ai-evo-capability CAPABILITY followed by its arguments for each declared "
            "project, Git or GitHub operation. Direct Git metadata writes and direct network commands "
            "are unavailable in this worker."
        )
        if application["execution_policy"]["workspace"] == "read-only":
            envelope["instructions"].append(
                "The Codex startup directory is a private broker scratch directory. Change to the resolved "
                "plan working_directory before inspecting the project or invoking a capability. The project "
                "checkout remains read-only; use the scratch directory only for broker requests."
            )
        envelope["instructions"].extend(application["policy_instructions"])
    if application.get("broker_recipe_execute"):
        envelope["instructions"].append(
            "After the selected supervisor decision is recorded, invoke "
            ".ai-evo/bin/ai-evo-capability ai-evo.recipe-execute with no arguments. "
            "The host validates the recorded decision and executes the recipe outside this sandbox. "
            "Do not invoke runtime recipe plan, advance or command execute in this process."
        )
    if coordinator:
        envelope["execution_scope"] = "recipe-coordinator"
    response_language = application.get("conversation_presentation", {}).get("response_language", step["with"].get("response_language"))
    if response_language in {"en", "it"}:
        name = "English" if response_language == "en" else "Italian"
        envelope["instructions"].append(
            f"Write user-facing response prose in {name}. Preserve structured keys, identifiers, and quoted source text.")
    output_adapter = application.get("conversation_presentation", {}).get("output_adapter", step["with"].get("output_adapter"))
    if output_adapter == "discord":
        schema = application.get("output_contract", {}).get("schema", {})
        properties = schema.get("properties", {}) if isinstance(schema, dict) else {}
        envelope["instructions"].extend(discord_response_templates(properties))
        if "clarification_request" in properties:
            envelope["instructions"].append(
                "The user receives this result in a Discord issue thread. When asking the developer to choose "
                "between 2 to 4 defined paths, return status=clarification-required and clarification_request "
                "with question and options: [{id, label, description}, ...]. The bridge renders those options "
                "as buttons and adds a Discuss button. This includes confirmation plus a defined alternative, "
                "such as Confirm and Change assignment. Explain consequences and any details still needed in "
                "the descriptions; ask for "
                "those details after the click. Keep response to brief context, without repeating the choices. "
                "A selected_option in developer_message selects only a discussion path; it does not authorize "
                "work. For an open question without defined paths, omit clarification_request. When the answer "
                "gives a supported next step, include next_actions: use run_menu when telling the developer to "
                "start or resume the issue workflow, or status/plan_info when those views are relevant. The "
                "run_menu button opens the implementation-mode menu; it does not start work by itself.")
        elif "decision_request" in properties:
            envelope["instructions"].append(
                "The user receives this result in a Discord issue thread. For a discrete decision supported by the "
                "supervisor output contract, return status=handoff-required and a decision_request object with "
                "question and options: [{id, label, description}, ...] (2 to 4 distinct options). The bridge renders "
                "the options as Discord buttons. Keep the question under 1000 characters, each label under 80 and "
                "each description under 300; explain the consequence and any details still needed in the description. "
                "Use this even when selecting a path requires a later free-text answer; ask for those details after "
                "the selection. For a truly open question without defined choices, use the normal input request. "
                "A recorded selected_option is already the developer's decision: apply it within the authorized "
                "scope instead of asking the same question again. Do not direct the user to a local terminal for "
                "that decision. Keep terminal commands only when the workflow has no supported Discord action, "
                "and explain the actual blocker.")
            if "next_actions" in properties:
                envelope["instructions"].append(
                    "For a handoff with a supported next step rather than a developer decision, use the "
                    "next_actions array from the output schema. Choose only the listed command identifiers, "
                    "for example plan_info and revise_plan when plan settings are missing. The bridge renders "
                    "these as buttons; they navigate to existing commands and do not approve a plan or start "
                    "implementation. Do not combine next_actions with decision_request, and never infer an "
                    "action from a free-text suggestion.")
    elif output_adapter == "cli":
        envelope["instructions"].append(
            "The user receives this result in an interactive CLI session. Use CLI syntax for follow-up actions.")
    if args.conversation_origin:
        envelope["instructions"].append(
            "Format user-facing questions in response/reason as readable Markdown inside the existing JSON string fields. "
            "When a structured clarification_request or decision_request is supported, put the question and "
            "actual choices there, keeping response/reason for context and evidence. Otherwise, when developer "
            "input or a decision is needed, start with a short bold question, then a blank line and a bullet "
            "list of the actual available choices, one per line. Explain the consequence of each choice. "
            "Follow with a separate short context paragraph; keep paths in backticks and execution details separate. "
            "State exactly how to reply only when the supported input contract is known; use literal accepted values "
            "and do not invent numeric shortcuts, inputs, defaults, approvals or automatic resume guarantees. "
            "For open questions without defined choices, use a bold question without inventing options. "
            "For multiple questions, list them separately. Use the schema's input-required/clarification-required "
            "or handoff-required classification as appropriate. Do not bury a requested decision in a long status paragraph. "
            "Preserve the output schema and all execution and authorization constraints.")
    prompt = json.dumps(envelope, ensure_ascii=False)
    if delivery == "argument-before-options":
        argv = [*command, prompt, *argv[len(command):]]
    elif delivery == "argument-after-options":
        argv.append(prompt)
    runner = execute_structured if "output_contract" in application else run_delegated
    if args.artifacts_dir and runner is run_delegated:
        raise EvoError("--artifacts-dir requires a command with output-schema")
    extra = {"contract": application["output_contract"], "artifacts_dir": args.artifacts_dir} if runner is execute_structured else {}
    environment = (agent_subprocess_environment(application["executor"], os.environ)
                   if args.conversation_origin else dict(os.environ))
    environment.pop("AI_EVO_EXECUTION_SCOPE", None)
    environment["AI_EVO_EXECUTION_HANDOFF"] = "resolved"
    if coordinator:
        environment["AI_EVO_EXECUTION_SCOPE"] = "recipe-coordinator"
    brokered = application.get("broker_capabilities", [])
    if brokered:
        from .codex_capability_broker import CodexCapabilityBroker, READS
        if application["executor"] != "codex" or not isinstance(brokered, list):
            raise EvoError("capability broker requires Codex")
        context = validated_context()
        skill_name = step.get("uses") or step.get("command")
        skill = context.registry.get(skill_name)
        if skill is None or skill.path.resolve() != Path(step["skill_path"]).resolve():
            raise EvoError("capability broker skill differs from the catalog")
        profile_name = application["profile"]["profile"]
        expected = command_application(context, skill, profile_name, "codex",
                                       executor="codex" if step.get("uses") else "current",
                                       conversation_origin=bool(step.get("command")))
        planned_arguments = application["cli_arguments"]
        expected_arguments = expected["cli_arguments"]
        enforced_models = bool(context.model_routing and
                               context.model_routing["policy"]["selection"] == "enforced")
        deep_arguments = None
        if enforced_models:
            if skill_name in context.model_routing.get("escalations", {}).get("deep", {}).get("commands", []):
                deep_expected = command_application(
                    context, skill, profile_name, "codex",
                    executor="codex" if step.get("uses") else "current",
                    conversation_origin=bool(step.get("command")),
                    model_escalation_reason="planned deep step")
                deep_arguments = deep_expected["cli_arguments"]
        arguments_valid = broker_arguments_match(planned_arguments, expected_arguments,
                                                 deep_arguments, enforced=enforced_models)
        if (skill.execution_policy != application["execution_policy"]
                or expected.get("broker_capabilities") != brokered
                or expected.get("broker_recipe_execute") != application.get("broker_recipe_execute")
                or application["command"] != expected["command"]
                or application["working_directory"] != expected["working_directory"]
                or not arguments_valid):
            raise EvoError("capability broker plan differs from the declared catalog policy")
        github_read = context.engine / "bin" / "ai-evo-github-read"
        allowed = {}
        remote_skill = None
        if "git.remote-write" in brokered or "github.remote-write" in brokered:
            remote_skill = {role: catalog_skill_role(context, role) for role in
                            ("push_stacked_branch", "push_stacked_stack", "submit_stack_prs")}
        for name in brokered:
            if name in READS:
                allowed[name] = (github_read, READS[name], name in {"github.issue-view", "github.pr-list"})
            elif name == "git.remote-write" and remote_skill and skill_name in remote_skill.values():
                operation = ("push-branch" if skill_name == remote_skill["push_stacked_branch"]
                             else "push-stack-branch")
                allowed[name] = (catalog_script_role(context, "gated_github_effect"), operation, True)
            elif name == "github.remote-write" and remote_skill and skill_name == remote_skill["submit_stack_prs"]:
                allowed[name] = (catalog_script_role(context, "gated_github_effect"), "pr-effect", True)
            elif name in context.capabilities:
                definition = context.capabilities[name]
                allowed[name] = (context.project / "scripts" / definition["script"],
                                 definition["operation"], definition["arguments"])
            else:
                raise EvoError(f"Codex broker cannot execute {name}")
        roots = [Path(directory).resolve(strict=True)]
        extra_worktree = None
        if skill_name in {(context.skill_roles or {}).get("implement_issue"),
                          (context.skill_roles or {}).get("push_stacked_branch")}:
            try:
                assignment = json.loads(step["with"]["workspace_assignment"])
                issue = int(step["with"]["issue"])
                extra_worktree = Path(assignment["working_directory"]).resolve(strict=True)
                expected_parent = roots[0] / ".sub-worktrees" / "issues" / f"issue-{issue}"
                if (extra_worktree != expected_parent / f"attempt-{int(assignment['workflow_attempt']):02d}"
                        or assignment["issue"] != issue or assignment["workspace_mode"] != "isolated"):
                    raise ValueError("workspace assignment does not match the issue")
            except (KeyError, ValueError, TypeError) as exc:
                raise EvoError("invalid Codex workspace assignment") from exc
        elif skill_name in {(context.skill_roles or {}).get("push_stacked_stack"),
                            (context.skill_roles or {}).get("submit_stack_prs")}:
            match = re.fullmatch(r"issue-([1-9][0-9]*)/attempt-([0-9]+)/[0-9]+-[a-z-]+-attempt-[0-9]+",
                                 step["with"].get("worklog_session_name", ""))
            if not match or match.group(1) != step["with"].get("issue"):
                raise EvoError("invalid Codex publication worktree coordinates")
            expected_parent = roots[0] / ".sub-worktrees" / "issues" / f"issue-{match.group(1)}"
            extra_worktree = (expected_parent / f"attempt-{int(match.group(2)):02d}").resolve(strict=True)
            if Path(step["with"].get("working_directory", "")).resolve() != extra_worktree:
                raise EvoError("Codex publication worktree differs from the assigned issue")
        elif skill_name == (context.skill_roles or {}).get("recover_interrupted_implementation"):
            match = re.fullmatch(r"issue-([1-9][0-9]*)/attempt-([0-9]+)/04-implement-attempt-[0-9]+",
                                 step["with"].get("worklog_session_name", ""))
            if not match or match.group(1) != step["with"].get("issue"):
                raise EvoError("invalid Codex recovery worktree coordinates")
            extra_worktree = (roots[0] / ".sub-worktrees" / "issues" / f"issue-{match.group(1)}"
                              / f"attempt-{int(match.group(2)):02d}").resolve(strict=True)
        if extra_worktree is not None:
            commons = [subprocess.run(["git", "-C", str(root), "rev-parse", "--path-format=absolute",
                                       "--git-common-dir"], capture_output=True, text=True, check=False)
                       for root in (roots[0], extra_worktree)]
            if (any(result.returncode for result in commons)
                    or Path(commons[0].stdout.strip()).resolve() != Path(commons[1].stdout.strip()).resolve()):
                raise EvoError("Codex worktree does not belong to the coordinator repository")
            roots.append(extra_worktree)
            argv.extend(["--add-dir", str(extra_worktree)])
        capability_roots = {}
        if extra_worktree is not None:
            for name in ((context.capability_roles or {}).get("git_prepare_branch"),
                         (context.capability_roles or {}).get("git_commit"),
                         (context.capability_roles or {}).get("git_remote_branch_inspect"),
                         "git.remote-write",
                         "github.remote-write"):
                if name in allowed:
                    capability_roots[name] = {extra_worktree}
        for name in allowed:
            definition = context.capabilities.get(name)
            if definition and definition.get("assigned_worktree_only"):
                capability_roots[name] = {extra_worktree or roots[0]}
            if definition and definition.get("coordinator_only"):
                capability_roots[name] = {roots[0]}
        capability_timeouts = {name: context.capabilities[name]["timeout_seconds"]
                               for name in allowed if name in context.capabilities
                               and "timeout_seconds" in context.capabilities[name]}
        capability_issue_options = {name: context.capabilities[name]["issue_option"]
                                    for name in allowed if name in context.capabilities
                                    and "issue_option" in context.capabilities[name]}
        recipe_counter = 0
        if application.get("broker_recipe_execute") and not args.artifacts_dir:
            raise EvoError("Codex recipe coordinator requires private execution artifacts")
        def execute_recipe(name: str, inputs: dict[str, str]) -> str:
            nonlocal recipe_counter
            from .conversation_skill_runner import execute_resolved_recipe
            recipe_counter += 1
            path = Path(args.artifacts_dir) / f"host-recipe-{recipe_counter:03d}"
            path.mkdir(mode=0o700, parents=True, exist_ok=False)
            step_timeout = min(args.timeout, max(900, args.timeout / 8))
            return execute_resolved_recipe(name, "codex", inputs, path, step_timeout)
        recipe_executor = execute_recipe if application.get("broker_recipe_execute") else None
        with CodexCapabilityBroker(allowed=allowed, roots=roots,
                                   capability_roots=capability_roots,
                                   capability_timeouts=capability_timeouts,
                                   capability_issue_options=capability_issue_options,
                                   recipe_executor=recipe_executor,
                                   bound_issue=step["with"].get("issue"),
                                   bound_profile=step["with"].get("profile"),
                                   bound_owner=step["with"].get("owner"),
                                   capability_roles=context.capability_roles) as broker:
            environment["AI_EVO_CAPABILITY_DIRECTORY"] = str(broker.directory)
            environment["AI_EVO_CAPABILITY_TIMEOUT_SECONDS"] = str(args.timeout + 30)
            if application["execution_policy"]["workspace"] == "read-only":
                # Codex's read-only sandbox also blocks broker request files and Unix sockets.
                # Make only the private scratch directory the writable workspace; the assigned
                # project checkout stays outside it and therefore remains read-only.
                if extra_worktree is not None or delivery != "stdin":
                    raise EvoError("read-only broker requires an isolated Codex scratch workspace")
                argv = read_only_broker_argv(command, options, argv, broker.directory)
            status = runner(argv, cwd=directory, env=environment,
                            prompt=prompt if delivery == "stdin" else None,
                            timeout=args.timeout, **extra)
    else:
        status = runner(argv, cwd=directory, env=environment,
                        prompt=prompt if delivery == "stdin" else None,
                        timeout=args.timeout, **extra)
    raise SystemExit(status)



def cmd_command_plan(args: argparse.Namespace) -> None:
    if (args.activity_issue is None) != (args.activity_session is None):
        raise EvoError('--activity-issue and --activity-session must be supplied together')
    context = validated_context()
    skill = context.registry.get(args.name)
    if not skill or skill.kind != "command":
        raise EvoError(f"unknown command {args.name}")
    values = args.input
    if args.inputs_json_stdin:
        if values:
            raise EvoError("--inputs-json-stdin cannot be combined with --input")
        try:
            raw = sys.stdin.read(512 * 1024 + 1)
            if len(raw) > 512 * 1024:
                raise EvoError("command inputs JSON is too large")
            supplied = strict_json(raw)
        except (OSError, ValueError) as exc:
            raise EvoError("invalid command inputs JSON on stdin") from exc
        if (not isinstance(supplied, dict)
                or any(not isinstance(key, str) or not isinstance(value, str)
                       for key, value in supplied.items())):
            raise EvoError("command inputs JSON must be an object of strings")
        values = [f"{key}={value}" for key, value in supplied.items()]
    payload = {
        "version": PROTOCOL_VERSION,
        "command": skill.name,
        "skill_path": str(skill.path),
        "with": resolve_inputs(skill.inputs, values),
        "application": command_application(context, skill, args.profile, args.adapter,
                                            conversation_origin=args.conversation_origin,
                                            model_escalation_reason=args.deep_reason),
        "handoff": resolved_handoff(skill, recipe=False),
    }
    if skill.input_contract:
        from .input_contract import normalize_inputs
        normalize_inputs(skill.input_contract, payload['with'])
    if skill.script_execution is not None:
        from .script_execution import normalize_inputs
        normalize_inputs(skill.script_execution, payload['with'])
    if args.activity_issue is not None:
        try:
            issue, session = validate_coordinates(args.activity_issue, args.activity_session)
            payload['activity'] = make_context(issue, session, None, None, skill.name)
        except ValueError as exc:
            raise EvoError(str(exc)) from exc
    print(json.dumps(payload, indent=2))


def cmd_conversation_cli(args: argparse.Namespace) -> None:
    """Enter the same issue conversation service used by external adapters."""
    project = repo_root()
    root = resolve_worklog_root(project)
    worklog = locate_issue_worklog(root, args.issue) if args.issue is not None else None
    if args.issue is not None and (worklog is None or not worklog.active):
        raise EvoError(f"issue-{args.issue} has no active worklog")
    git_email = subprocess.run(["git", "config", "--get", "user.email"], cwd=project,
                               capture_output=True, text=True, check=False)
    if git_email.returncode or not git_email.stdout.strip():
        raise EvoError("git user.email is required to resolve the local developer mapping")
    directory = root / "conversations"
    config = ConversationConfig.load(directory / "config.json")
    service = ConversationService(root, directory / "identities.json", config,
                                  CatalogAgentRunner(project), ConversationContexts(project, root))
    if args.issue is None:
        from .project_conversation import ProjectBinding
        binding = ProjectBinding("cli", "issue-project")
    else:
        binding = IssueBinding(args.issue, worklog.path, "cli", f"issue-{args.issue}")
    channel = ChannelRef("cli", binding.conversation_id)

    def deliver(value: str) -> None:
        message = InboundMessage(channel, uuid.uuid4().hex, git_email.stdout.strip(), value,
                                 datetime.now(timezone.utc).isoformat())
        for response in service.handle(binding, message):
            print(response.text, flush=True)

    if args.text is not None:
        deliver(args.text)
        return
    if args.issue is None:
        while True:
            try:
                value = input("issue-project> ").strip()
            except (EOFError, KeyboardInterrupt):
                return
            if value in {"/exit", "/quit"}:
                return
            if value:
                deliver(value)
    stop_polling = threading.Event()
    store = IssueConversationStore(root, args.issue)

    def watch_handoffs() -> None:
        seen_challenge = None
        seen_events: set[str] = {event["request_id"] for event in store.snapshot()["handoff_events"]}
        while not stop_polling.wait(1):
            try:
                service.advance_handoff(args.issue)
                state = store.snapshot()
                challenge = state["challenge"]
                if (challenge and state["owner_channel"] == "cli"
                        and challenge["request_id"] != seen_challenge):
                    print("\n" + translate(
                        f"Cambio di canale richiesto per issue-{args.issue}. "
                        "Rispondi /oppose entro 10 secondi per annullarlo.", store.language(channel)), flush=True)
                    seen_challenge = challenge["request_id"]
                for event in state["handoff_events"]:
                    if event["requester_channel"] == "cli" and event["request_id"] not in seen_events:
                        print("\n" + translate(
                            f"Cambio di canale {event['status']} per issue-{args.issue}.",
                            store.language(channel)), flush=True)
                        seen_events.add(event["request_id"])
            except (ConversationError, OSError):
                continue

    selected_language = store.language(channel)
    print(translate(f"Language: {selected_language}. Use /language en|it to change it.",
                    selected_language))
    watcher = threading.Thread(target=watch_handoffs, daemon=True)
    watcher.start()
    try:
        while True:
            try:
                value = input(f"issue-{args.issue}> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                return
            if value in {"/exit", "/quit"}:
                return
            if value:
                deliver(value)
    finally:
        stop_polling.set()
        watcher.join(timeout=2)


def cmd_conversation_discord_run(args: argparse.Namespace) -> None:
    if getattr(args, "adapter", "discord") == "test":
        from .test_conversation_adapter import run
        run(resolve_worklog_root(repo_root()))
        return
    project = repo_root()
    root = resolve_worklog_root(project)
    directory = root / "conversations"
    config = ConversationConfig.load(directory / "config.json")
    IdentityDirectory.load(directory / "identities.json")
    secret = load_secrets(root)
    discord_config = load_global_config(discord_directory(root) / "config.json")
    if discord_config is None or not discord_config["enabled"]:
        raise EvoError("Discord is not enabled for this worklog")
    client = DiscordRestClient(secret["bot_token"])
    parent_id = discord_config["channel_id"]
    guild_id = client.get_channel_guild(parent_id)
    runner = CatalogAgentRunner(project)
    service = ConversationService(root, directory / "identities.json", config, runner,
                                  ConversationContexts(project, root))
    previous_term = signal.getsignal(signal.SIGTERM)

    def terminate_bridge(_signum: int, _frame: Any) -> None:
        runner.stop_all()
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, terminate_bridge)
    try:
        with ConversationLifecycle(root).running():
            DiscordGatewayBridge(root, parent_id, guild_id, client, service).run(secret["bot_token"])
    finally:
        runner.stop_all()
        signal.signal(signal.SIGTERM, previous_term)


def cmd_conversation_test_emit(_: argparse.Namespace) -> None:
    from .test_conversation_adapter import TestConversationSink, decode
    value = json.load(sys.stdin)
    message = decode(value)
    sink = TestConversationSink(resolve_worklog_root(repo_root()))
    print(json.dumps({"status": "queued", "message_id": sink.enqueue(message)}))


def cmd_conversation_lifecycle(args: argparse.Namespace) -> None:
    project = repo_root()
    root = resolve_worklog_root(project)
    if getattr(args, "adapter", "discord") == "discord" and args.conversation_command in {"status", "restart"}:
        try:
            _repair_conversation_permissions(root)
        except ConversationSetupError as exc:
            raise EvoError(str(exc)) from exc
    if getattr(args, "adapter", "discord") == "test":
        from .test_conversation_adapter import TestConversationSink
        TestConversationSink(root)
        lifecycle = ConversationLifecycle(root, adapter="test")
        action = args.conversation_command
        if action in {"stop", "restart"}:
            value = lifecycle.stop()
        if action in {"start", "restart"}:
            value = lifecycle.start((sys.executable, "-m", "ai_evo_skills.cli"), project)
        elif action == "status":
            value = lifecycle.status()
        print(json.dumps(value, sort_keys=True))
        return
    lifecycle = ConversationLifecycle(root)
    if args.conversation_command in {"start", "restart"}:
        stopped = lifecycle.stop(refuse_active=True) if args.conversation_command == "restart" else None
        if stopped is not None and stopped["status"] != "stopped":
            print(json.dumps(stopped, ensure_ascii=False, sort_keys=True))
            return

        def start_prompt(question: str) -> str:
            if not sys.stdin.isatty():
                raise ConversationSetupError(
                    "first conversation start needs an interactive terminal to complete setup")
            return input(question)

        try:
            guided_conversation_setup(project, root, prompt=start_prompt, confirm_start=False)
        except ConversationSetupError as exc:
            raise EvoError(str(exc)) from exc
        value = lifecycle.status()
    elif args.conversation_command == "status":
        value = lifecycle.status()
    elif args.conversation_command == "stop":
        value = lifecycle.stop()
    else:
        raise EvoError("unknown conversation lifecycle command")
    print(json.dumps(value, ensure_ascii=False, sort_keys=True))


def cmd_conversation_context_verify(args: argparse.Namespace) -> None:
    project = Path(args.repository_root).resolve(strict=True)
    root = resolve_worklog_root(project)
    context = ConversationContexts(project, root)
    if (args.issue is None) == (args.draft_id is None):
        raise EvoError("pass exactly one of --issue or --draft-id")
    if args.issue is not None:
        value = context.verify_issue(args.issue, args.worklog_session_name,
                                     args.expected_coordinator_root,
                                     args.expected_context_id, args.expected_trunk_ref)
    else:
        value = context.verify_draft(args.draft_id, args.worklog_session_name,
                                     args.expected_coordinator_root,
                                     args.expected_context_id, args.expected_trunk_ref)
    print(json.dumps(value, ensure_ascii=False, sort_keys=True))


def cmd_conversation_recover(args: argparse.Namespace) -> None:
    project = repo_root()
    root = resolve_worklog_root(project)
    directory = root / "conversations"
    config = ConversationConfig.load(directory / "config.json")
    service = ConversationService(root, directory / "identities.json", config,
                                  CatalogAgentRunner(project), ConversationContexts(project, root))
    print(json.dumps(service.recover_issue(args.issue,
                                          process_tree_verified_dead=args.process_tree_verified_dead),
                     ensure_ascii=False, sort_keys=True))


def cmd_conversation_effect(args: argparse.Namespace) -> None:
    project = repo_root()
    root = resolve_worklog_root(project)
    gate = RemoteEffectGate(project, root, args.issue)
    if args.effect_command == "request":
        value = gate.request(args.attempt, args.effect, args.target, args.resource_version,
                             require_explicit=args.require_explicit_approval)
    elif args.effect_command == "authorize":
        value = gate.authorize(args.request_id, args.attempt, args.effect,
                               args.target, args.resource_version)
    elif args.effect_command == "complete":
        value = gate.complete(args.request_id, args.attempt, args.effect,
                              args.target, args.resource_version)
    elif args.effect_command == "status":
        value = gate.status() or {"status": "none", "issue": args.issue}
    else:
        raise EvoError("unknown remote effect action")
    print(json.dumps(value, ensure_ascii=False, sort_keys=True))


def cmd_conversation_identity_crypto(args: argparse.Namespace) -> None:
    root = resolve_worklog_root(repo_root())
    migrate_connector_layout(root)
    path = root / "conversations" / "identities.json"
    if args.identity_action == "decrypt":
        canonical = connectors_directory(root) / "identities.json.enc"
        path = canonical if os.path.lexists(canonical) else path.with_name("identities.json.enc")
    password = getpass.getpass("Identity encryption password: ")
    if args.identity_action == "encrypt":
        result = encrypt_identities(path, password, force=args.force)
    else:
        result = decrypt_identities(path, password, force=args.force)
    print(json.dumps({"path": str(result)}, ensure_ascii=False))


def cmd_conversation_setup(args: argparse.Namespace) -> None:
    if not sys.stdin.isatty():
        raise EvoError("conversation setup needs an interactive terminal")
    project = repo_root()
    root = resolve_worklog_root(project)
    try:
        result = guided_conversation_setup(project, root, start=not args.no_start, override=args.override)
    except ConversationSetupError as exc:
        raise EvoError(str(exc)) from exc
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))


def cmd_recipe_advance(args: argparse.Namespace) -> None:
    if (args.activity_issue is None) != (args.activity_session is None):
        raise EvoError('--activity-issue and --activity-session must be supplied together')
    try:
        request = json.load(sys.stdin)
    except (ValueError, OSError) as exc:
        raise EvoError(f"invalid recipe runtime JSON: {exc}") from exc
    try:
        coordinates = (validate_coordinates(args.activity_issue, args.activity_session)
                       if args.activity_issue is not None else coordinates_from_plan(request['plan']))
    except ValueError as exc:
        raise EvoError(str(exc)) from exc
    transition = advance_recipe(request, activity_coordinates=coordinates)
    if coordinates is not None:
        try:
            observe_transition(Path.cwd(), coordinates[0], coordinates[1], request, transition)
        except (OSError, ValueError, KeyError) as exc:
            print(f'activity logging failed: {exc}', file=sys.stderr)
        try:
            from .recipe_progress import save_recipe_progress
            save_recipe_progress(Path.cwd(), coordinates[0], coordinates[1], request, transition)
        except (OSError, ValueError, KeyError) as exc:
            print(f'recipe progress recording failed: {exc}', file=sys.stderr)
    print(json.dumps(transition, ensure_ascii=False, indent=2))
    if transition["status"] == "failed":
        raise SystemExit(1)


def cmd_resolution_candidate(args: argparse.Namespace) -> None:
    from .outcome_resolution_cache import propose, verify, review_bundle
    worklog = resolve_worklog_root(Path.cwd())
    try:
        if args.resolution_command == 'propose':
            path = Path(args.proposal)
            if path.is_symlink() or not path.is_file() or path.stat().st_size > 64 * 1024:
                raise ValueError('proposal must be a regular JSON file up to 64 KiB')
            proposal = strict_json(path.read_text(encoding='utf-8'))
            result = propose(worklog, args.issue, args.attempt, Path(args.source), proposal)
        elif args.resolution_command == 'verify':
            result = verify(worklog, args.issue, args.attempt, args.candidate_id, Path(args.after), args.action_evidence)
        else:
            result = review_bundle(worklog, args.issue, args.attempt, args.candidate_id)
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        raise EvoError(str(exc)) from exc
    print(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2))


def cmd_activity_note(args: argparse.Namespace) -> None:
    if args.context:
        supplied = [args.issue, args.session, args.recipe, args.command]
        if any(value is not None for value in supplied):
            raise EvoError('--context cannot be combined with --issue, --session, --recipe or --command')
        if bool(args.note_id) == bool(args.event_id):
            raise EvoError('--context requires exactly one of --note-id or --event-id')
        try:
            context = decode_context(args.context)
            event_id = args.event_id or note_event_id(context, args.note_id)
        except ValueError as exc:
            raise EvoError(str(exc)) from exc
        if not args.message.strip() or len(args.message) > 500:
            raise EvoError('activity must contain 1-500 characters')
        if not event_id or len(event_id) > 300:
            raise EvoError('invalid event id')
        try:
            event = append_activity(
                Path.cwd(), context['issue'], context['session'], context['recipe'] or '',
                context['command'], args.message, args.status, event_id,
                pull_request_url=getattr(args, 'pull_request_url', None),
            )
        except (ActivityConflict, OSError, ValueError, KeyError) as exc:
            print(f'activity note failed: {exc}', file=sys.stderr)
            print(json.dumps({
                'type': 'ai-evo-activity-note-result', 'version': '1.0',
                'recorded': False, 'conflict': isinstance(exc, ActivityConflict),
                'event_id': event_id, 'error': str(exc),
            }, ensure_ascii=False, indent=2))
            return
        print(json.dumps({
            'type': 'ai-evo-activity-note-result', 'version': '1.0',
            'recorded': True, 'conflict': False, 'event_id': event_id, 'event': event,
        }, ensure_ascii=False, indent=2))
        return
    if args.note_id:
        raise EvoError('--note-id requires --context')
    missing = [name for name in ('issue', 'session', 'recipe', 'event_id')
               if getattr(args, name) is None]
    if missing:
        raise EvoError('legacy activity note requires ' + ', '.join('--' + name.replace('_', '-') for name in missing))
    event = append_activity(Path.cwd(), args.issue, args.session, args.recipe,
                            args.command or '', args.message, args.status, args.event_id,
                            pull_request_url=getattr(args, 'pull_request_url', None))
    print(json.dumps(event, ensure_ascii=False, indent=2))


def cmd_activity_bind_claude(args: argparse.Namespace) -> None:
    from .claude_activity_hook import bind
    session_id = os.environ.get("CLAUDE_CODE_SESSION_ID")
    if not session_id:
        raise EvoError("Claude session ID unavailable: run this command from Claude's Bash tool")
    try:
        bind(Path.cwd(), session_id, args.context)
    except (OSError, ValueError, KeyError) as exc:
        raise EvoError(f"cannot bind Claude activity: {exc}") from exc
    print("Claude activity bound to the selected issue context")


def cmd_human_input(args: argparse.Namespace) -> None:
    from .human_confirmation_mcp import serve
    from .human_confirmation_setup import install
    if args.human_input_command == "creation-authorization":
        from .catalog_confirmation import creation_authorization
        value = json.load(sys.stdin)
        if not isinstance(value, dict) or set(value) != {'draft', 'repository'}:
            raise EvoError('creation authorization requires draft and repository')
        print(json.dumps(creation_authorization(Path.cwd(), value['draft'], value['repository'],
                                               os.environ.get('AI_EVO_CONVERSATION_DRAFT_ID', ''))))
    elif args.human_input_command == "request":
        from .catalog_confirmation import request
        value = json.load(sys.stdin)
        context = validated_context()
        skill = context.registry.get(value.get('command')) if isinstance(value, dict) else None
        if (skill is None or skill.kind != 'command' or not skill.execution_definition
                or skill.execution_definition.get('kind') not in {'script', 'ai', 'host'}):
            raise EvoError('human request must identify a validated catalog command')
        print(json.dumps(request(Path.cwd(), value), ensure_ascii=False))
    elif args.human_input_command == "serve":
        serve(Path(args.workspace), args.adapter)
    else:
        print(json.dumps({"updated": install(Path.cwd())}))


def cmd_activity_install_claude_hooks(_: argparse.Namespace) -> None:
    from .claude_activity_hook import install
    try:
        changed = install(Path.cwd())
    except (OSError, ValueError) as exc:
        raise EvoError(f"cannot install Claude activity hooks: {exc}") from exc
    print("Claude activity hooks installed" if changed else "Claude activity hooks already installed")


def cmd_activity_claude_hook(_: argparse.Namespace) -> None:
    from .claude_activity_hook import handle
    try:
        handle(json.load(sys.stdin))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"Claude activity hook: {exc}", file=sys.stderr)


def _discord_publisher(root: Path, project: Path) -> DiscordPublisher:
    secrets = load_secrets(root)
    return DiscordPublisher(root, DiscordRestClient(secrets["bot_token"]),
                            title_resolver=GitHubIssueTitleResolver(project),
                            description_resolver=GitHubIssueDescriptionResolver(project))


def cmd_setup_sync(args: argparse.Namespace) -> None:
    def decide(requirement, result) -> str:
        print(f"{result.status.upper():<9}{requirement.id}: {result.message}", file=sys.stderr)
        options = "[i]nstructions, [s]kip for this run, [q]uit" if not requirement.required else "[i]nstructions, [q]uit"
        while True:
            choice = input(f"Choose {options}: ").strip().lower()
            if choice in {"i", "instructions"}:
                return "instructions"
            if not requirement.required and choice in {"s", "skip"}:
                return "skip"
            if choice in {"q", "quit"}:
                return "stop"
    report = synchronize_setup(Path.cwd(), skipped=set(args.skip), selected=set(args.provider),
                               decide=decide if sys.stdin.isatty() else None)
    print(render_setup_report(report), end="")
    if report.exit_code:
        raise SystemExit(report.exit_code)


def cmd_discord_publisher_once(args: argparse.Namespace) -> None:
    root = resolve_worklog_root(Path.cwd())
    with publisher_lock(root):
        with activity_control_lock(root):
            report = _discord_publisher(root, Path.cwd()).process_once(only_issue=args.issue)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["errors"]:
        raise SystemExit(1)


def cmd_discord_publisher_run(args: argparse.Namespace) -> None:
    root = resolve_worklog_root(Path.cwd())
    stopped = threading.Event()

    def stop(_signum, _frame) -> None:
        stopped.set()

    previous = {number: signal.signal(number, stop) for number in (signal.SIGINT, signal.SIGTERM)}
    try:
        with PublisherLifecycle(root).running(), publisher_lock(root):
            publisher = _discord_publisher(root, Path.cwd())
            delay = args.interval
            while not stopped.is_set():
                with activity_control_lock(root):
                    report = publisher.process_once()
                if report["actions"] or report["sent"] or report["reconciled"] or report["activity_skipped"]:
                    print(json.dumps(report, ensure_ascii=False), flush=True)
                if report["errors"]:
                    print(json.dumps({"discord_publisher_errors": report["errors"]}, ensure_ascii=False),
                          file=sys.stderr, flush=True)
                    delay = min(args.max_backoff, max(args.interval, delay * 2))
                else:
                    delay = args.interval
                stopped.wait(delay)
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)


def cmd_discord_publisher_lifecycle(args: argparse.Namespace) -> None:
    project = repo_root()
    root = resolve_worklog_root(project)
    lifecycle = PublisherLifecycle(root)
    action = args.discord_publisher_command
    if action == "status":
        value = lifecycle.status()
    elif action == "stop":
        value = lifecycle.stop()
    elif action in {"start", "restart"}:
        if action == "restart":
            lifecycle.stop()
        # Fail before detaching when the local configuration is incomplete.
        load_secrets(root)
        config = load_global_config(discord_directory(root) / "config.json")
        if config is None:
            raise EvoError("Discord publisher configuration is missing")
        value = lifecycle.start((sys.executable, "-m", "ai_evo_skills.cli"), project,
                                args.interval, args.max_backoff)
    else:
        raise EvoError("unknown Discord publisher lifecycle command")
    print(json.dumps(value, ensure_ascii=False, sort_keys=True))


def cmd_discord_publisher_check(args: argparse.Namespace) -> None:
    root = resolve_worklog_root(Path.cwd())
    report = validate_local_workspace(root)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if report["errors"]:
        raise SystemExit(1)


def cmd_work_git_once(_: argparse.Namespace) -> None:
    root = resolve_worklog_root(Path.cwd())
    print(json.dumps(synchronize_work_git(root), sort_keys=True))


def cmd_work_git_run(args: argparse.Namespace) -> None:
    root = resolve_worklog_root(Path.cwd())
    stopped = threading.Event()

    def stop(_signum, _frame) -> None:
        stopped.set()

    previous = {number: signal.signal(number, stop) for number in (signal.SIGINT, signal.SIGTERM)}
    try:
        with WorkGitLifecycle(root).running():
            delay = args.interval
            while not stopped.is_set():
                try:
                    print(json.dumps(synchronize_work_git(root), sort_keys=True), flush=True)
                    delay = args.interval
                except (WorkGitError, OSError) as exc:
                    print(f"work Git sync: {exc}", file=sys.stderr, flush=True)
                    delay = min(args.max_backoff, max(args.interval, delay * 2))
                stopped.wait(delay)
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)


def cmd_work_git_lifecycle(args: argparse.Namespace) -> None:
    project = repo_root()
    root = resolve_worklog_root(project)
    lifecycle = WorkGitLifecycle(root)
    action = args.work_git_command
    if action == "status":
        value = lifecycle.status()
    elif action == "stop":
        value = lifecycle.stop()
    else:
        validate_work_git(root)
        if action == "restart":
            lifecycle.stop()
        value = lifecycle.start((sys.executable, "-m", "ai_evo_skills.cli"), project,
                                args.interval, args.max_backoff)
    print(json.dumps(value, sort_keys=True))


def cmd_discord_publisher_activity(args: argparse.Namespace) -> None:
    root = resolve_worklog_root(Path.cwd())
    if args.activity_command == "status":
        report = activity_mute_status(root)
    else:
        report = set_activity_mute(root, args.activity_command == "mute")
    print(json.dumps(report, ensure_ascii=False, indent=2))


def cmd_autopilot(args: argparse.Namespace) -> None:
    try:
        if args.autopilot_command == "status":
            report = autopilot_status(Path.cwd(), args.issue)
        elif args.autopilot_command in {"enable", "disable"}:
            report = set_autopilot_enabled(Path.cwd(), args.issue,
                                           args.autopilot_command == "enable", args.source,
                                           getattr(args, "goal", None))
        elif args.autopilot_command == "decide-pending":
            report = set_pending_decision(Path.cwd(), args.session, args.answer, args.goal)
        elif args.autopilot_command == "promote-pending":
            report = promote_pending(Path.cwd(), args.session, args.issue)
        elif args.autopilot_command == "migrate-pending":
            report = migrate_pending(Path.cwd())
        elif args.autopilot_command == "migrate-goal":
            report = migrate_goal(Path.cwd(), args.issue, args.goal)
        elif args.autopilot_command == "complete":
            report = complete_attempt(Path.cwd(), args.issue)
        elif args.autopilot_command == "phase":
            report = phase_status(Path.cwd(), args.issue, args.attempt)
        elif args.autopilot_command == "derive-child":
            report = derive_child(Path.cwd(), args.parent, args.parent_attempt, args.child,
                                  args.child_attempt, args.item_id, args.github_id,
                                  args.link_request_id, args.link_resource_version,
                                  args.relation_digest)
        else:
            try:
                scope = json.loads(args.scope_json) if args.scope_json is not None else None
            except json.JSONDecodeError as exc:
                raise AutopilotDenied("invalid_scope") from exc
            report = require_operation(Path.cwd(), args.issue, args.attempt,
                                       args.operation, args.target_issue, scope)
    except AutopilotDenied as exc:
        print(json.dumps({"schema_version": 1, "allowed": False, "reason": exc.reason}, indent=2))
        raise SystemExit(1) from exc
    except (ValueError, json.JSONDecodeError) as exc:
        raise EvoError(f"autopilot: {exc}") from exc
    if args.autopilot_command == "check":
        report = {"schema_version": 1, "allowed": True, "issue": args.issue,
                  "attempt": report["attempt"], "operation": args.operation}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.autopilot_command == "phase" and not report["ready"]:
        raise SystemExit(1)


def cmd_activity_delivery(args: argparse.Namespace) -> None:
    report = activity_delivery_status(resolve_worklog_root(Path.cwd()), args.issue,
                                      args.event_id, args.session)
    print(json.dumps(report, ensure_ascii=False, indent=2))


def cmd_discord_publisher_config(args: argparse.Namespace) -> None:
    root = resolve_worklog_root(Path.cwd())
    if args.password is not None:
        password = args.password
    elif args.password_stdin:
        password = sys.stdin.readline().rstrip("\r\n")
    elif sys.stdin.isatty():
        password = getpass.getpass("Discord configuration password: ")
    else:
        raise EvoError("provide --password or --password-stdin in a non-interactive session")
    if args.config_command == "encrypt":
        with activity_control_lock(root):
            report = encrypt_discord_json(root, password, force=args.force)
    else:
        with publisher_lock(root):
            with activity_control_lock(root):
                report = decrypt_discord_json(root, password, force=args.force)
    print(json.dumps(report, ensure_ascii=False, indent=2))


def cmd_discord_publisher_can_delete(args: argparse.Namespace) -> None:
    root = resolve_worklog_root(Path.cwd())
    allowed, reason = can_delete_archived(root, args.issue)
    print(json.dumps({"schema_version": 1, "issue": args.issue, "allowed": allowed, "reason": reason},
                     ensure_ascii=False, indent=2))
    if not allowed:
        raise SystemExit(1)


def cmd_recipe_recover(args: argparse.Namespace) -> None:
    from .recovery import recover_prefix, evidence_template
    from .output_contract import strict_json
    paths = [Path(args.source_state), Path(args.plan)]
    try:
        source, target = [strict_json(path.read_text(encoding="utf-8")) for path in paths]
        if args.inspect:
            print(json.dumps(evidence_template(source, target), ensure_ascii=True, indent=2))
            return
        if not args.evidence or not args.output_dir:
            raise EvoError("recipe recover requires --evidence and --output-dir unless --inspect is used")
        evidence = strict_json(Path(args.evidence).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise EvoError(f"invalid recovery input: {exc}") from exc
    state, report = recover_prefix(source, target, evidence, session_parameter=args.session_parameter)
    destination = Path(args.output_dir).resolve()
    if destination == paths[0].resolve().parent or destination.is_relative_to(paths[0].resolve().parent):
        raise EvoError("recovery destination must be outside the source runtime directory")
    destination.mkdir(parents=True, exist_ok=False)
    report["source_state"] = str(paths[0].resolve())
    for name, value in (("source-state.json", source), ("evidence.json", evidence),
                        ("recovery.json", report), ("state.json", state)):
        with (destination / name).open("x", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=True, indent=2)
            stream.write("\n")
    print(json.dumps(report, ensure_ascii=True, indent=2))


def resolve_recipe_inputs(context: Context, root: Skill, explicit: dict[str, str], *, adapter: str) -> dict[str, str]:
    """Run a deterministic recipe resolver before defaults and required-input checks."""
    assert root.recipe is not None
    from .input_contract import normalize_inputs
    if root.input_contract:
        normalize_inputs(root.input_contract, explicit, partial=True)
    resolver = root.recipe.get("input-resolver")
    resolved: dict[str, str] = {}
    if isinstance(resolver, dict):
        command = context.registry[resolver["uses"]]
        capability_name = command.execution_policy["capabilities"][0]
        capability = context.capabilities[capability_name]
        arguments = [str(context.project / "scripts" / capability["script"]), capability["operation"]]
        for name, reference in resolver["with"].items():
            source = parse_variable(reference)
            if source is None:
                arguments.extend(["--" + name.replace("_", "-"), reference])
            elif source[1] in explicit:
                arguments.extend(["--" + name.replace("_", "-"), explicit[source[1]]])
        stdin = None
        if command.script_execution:
            from .script_execution import invocation as script_invocation, snapshot
            mapped = {}
            for name, reference in resolver['with'].items():
                source = parse_variable(reference)
                if source is None:
                    mapped[name] = reference
                elif source[1] in explicit:
                    mapped[name] = explicit[source[1]]
            mapped = resolve_inputs(command.inputs, [f'{key}={value}' for key, value in mapped.items()])
            arguments, stdin = script_invocation(snapshot(context, command), mapped,
                context_values={'adapter': adapter, 'note_context': mapped.get('note_context', '')})
        try:
            invocation = subprocess.run(arguments, input=stdin, cwd=context.repo, text=True, capture_output=True, check=False)
        except OSError as exc:
            raise EvoError(f"input resolver {command.name} cannot start: {exc}") from exc
        if invocation.returncode:
            message = invocation.stderr.strip() or invocation.stdout.strip() or f"exit status {invocation.returncode}"
            raise EvoError(f"input resolver {command.name} failed: {message}")
        try:
            if command.script_execution:
                from .output_contract import decode_contract
                report = decode_contract(invocation.stdout.encode('utf-8'), {
                    'schema': command.output_schema, 'script_output': command.script_execution['output']})
            else:
                report = strict_json(invocation.stdout)
        except (ValueError, ExecutionError) as exc:
            raise EvoError(f"input resolver {command.name} returned invalid JSON: {exc}") from exc
        if not isinstance(report, dict):
            raise EvoError(f"input resolver {command.name} returned a non-object JSON value")
        recommendation = report.get("recommended_recipe")
        if recommendation != root.name:
            required = [name for name, spec in root.inputs.items() if spec.get("required") is True]
            manual_override = (
                report.get("status") == "manual-assessment-required"
                and all(name in explicit for name in required)
            )
            if not manual_override:
                reason = report.get("reason")
                suffix = f": {reason}" if isinstance(reason, str) and reason else ""
                raise EvoError(f"input resolver {command.name} recommends {recommendation!r}, not {root.name!r}{suffix}")
        candidate = report.get("resolved_inputs")
        missing = report.get("missing_inputs")
        if not isinstance(candidate, dict) or not all(isinstance(key, str) and isinstance(value, str) for key, value in candidate.items()):
            raise EvoError(f"input resolver {command.name} returned invalid resolved_inputs")
        if not isinstance(missing, list) or not all(isinstance(name, str) for name in missing):
            raise EvoError(f"input resolver {command.name} returned invalid missing_inputs")
        unknown = sorted((set(candidate) | set(missing)) - set(root.inputs))
        if unknown:
            raise EvoError(f"input resolver {command.name} returned unknown recipe inputs: {', '.join(unknown)}")
        unresolved = [name for name in missing if name not in explicit]
        if unresolved:
            raise EvoError("missing required input " + ", ".join(unresolved))
        if root.input_contract:
            normalize_inputs(root.input_contract, candidate, partial=True)
        resolved = candidate
    supplied = {**resolved, **explicit}
    for key, spec in root.inputs.items():
        if key not in supplied:
            if "default" in spec:
                supplied[key] = spec["default"]
            else:
                raise EvoError(f"missing required input {key}")
    if root.input_contract:
        normalize_inputs(root.input_contract, supplied)
    return supplied


@dataclass(frozen=True)
class RecipeEntry:
    """Validated entry to the selected project's ordinary recipe planner.

    CLI, native AI sessions and conversation runners all reach this object
    through ``runtime recipe plan``. Adapter transport and human gates remain
    outside it; input resolution and schema validation stay project-owned.
    """

    context: Context
    skill: Skill
    adapter: str
    inputs: dict[str, str]

    @classmethod
    def prepare(cls, context: Context, name: str, adapter: str,
                input_tokens: list[str]) -> RecipeEntry:
        if diagnostic := recipe_name_error(name, context.config["namespace"]):
            raise EvoError(diagnostic)
        skill = context.registry.get(name)
        if not skill or skill.kind != "recipe" or skill.internal:
            raise EvoError(f"unknown recipe {name}")
        if adapter not in {target["adapter"] for target in context.config["targets"] if target["enabled"]}:
            raise EvoError(f"adapter {adapter} is not enabled for this project")
        inputs = resolve_recipe_inputs(context, skill, explicit_inputs(skill.inputs, input_tokens),
                                       adapter=adapter)
        return cls(context, skill, adapter, inputs)


def cmd_recipe_plan(args: argparse.Namespace) -> None:
    # A supervisor may run on the core AI while coordinating catalog work on
    # another AI. The bridge injects this only into the supervisor subprocess.
    catalog_adapter = os.environ.get("AI_EVO_CATALOG_ADAPTER")
    if catalog_adapter is not None:
        if catalog_adapter not in {"codex", "claude"}:
            raise EvoError("invalid conversation catalog adapter")
        args.adapter = catalog_adapter
    entry = RecipeEntry.prepare(validated_context(), args.name, args.adapter, args.input)
    context, root, initial = entry.context, entry.skill, entry.inputs
    plan: list[dict[str, Any]] = []
    progress_weights: dict[str, int] = {}
    deep_steps: dict[str, str] = {}
    for item in args.deep_step:
        step_id, separator, reason = item.partition("=")
        if (not separator or not re.fullmatch(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*", step_id)
                or not reason.strip() or step_id in deep_steps):
            raise EvoError("--deep-step requires a unique STEP_ID=reason")
        deep_steps[step_id] = reason

    def expand(
        skill: Skill, supplied: dict[str, Any], prefix: str,
        inherited: list[dict[str, Any]], coordinator: str, delegated_scope: bool,
        target: list[dict[str, Any]], template_mode: bool = False,
        parent_weight: int = 1,
        input_checks: list[dict[str, Any]] | None = None,
    ) -> Any:
        values = {key: supplied.get(key, spec.get("default")) for key, spec in skill.inputs.items()}
        checks = list(input_checks or [])
        if skill.input_contract:
            checks.append({**skill.input_contract, 'with': values})
            if all(isinstance(value, str) for value in values.values()) and not inherited:
                from .input_contract import normalize_inputs
                normalize_inputs(skill.input_contract, values)
        outputs: dict[str, Any] = {}
        assert skill.recipe is not None
        for step in skill.recipe["steps"]:
            weight = parent_weight * skill.recipe.get("progress", {}).get("weights", {}).get(step["id"], 1)
            declared_executor = resolve_step_executor(
                step, values, skill.name,
                {target["adapter"] for target in context.config["targets"] if target["enabled"]},
            )
            child = context.registry[step["uses"]]
            child_values = {}
            for key, value in (step.get("with") or {}).items():
                variable = parse_variable(value)
                child_values[key] = (foreach_item_reference() if variable and variable[0] == "item"
                                     else resolve_value(value, values, outputs))
            for key, spec in child.inputs.items():
                if key not in child_values and "default" in spec:
                    child_values[key] = spec["default"]
            full_id = f"{prefix}.{step['id']}" if prefix else step["id"]
            guards = list(inherited)
            if "when" in step:
                guards.append({"value": resolve_value(step["when"]["value"], values, outputs),
                               "equals": step["when"]["equals"]})
                if "normalize" in step["when"]:
                    guards[-1]["normalize"] = step["when"]["normalize"]
            if "for_each" in step:
                if template_mode:
                    raise EvoError(f"{skill.name}.{step['id']}: nested for_each is not supported")
                declared = declared_executor
                child_coordinator = coordinator if declared == "current" else declared
                templates: list[dict[str, Any]] = []
                child_result = expand(
                    child, child_values, full_id, guards, child_coordinator,
                    delegated_scope or declared != "current", templates, True, weight, checks,
                )
                target.append({
                    "id": full_id,
                    "for_each": {"items": resolve_value(step["for_each"]["items"], values, outputs)},
                    "steps": templates,
                    "result": child_result,
                })
                outputs[step["id"]] = step_output_reference(full_id)
                continue
            if child.kind == "recipe":
                declared = declared_executor
                child_coordinator = coordinator if declared == "current" else declared
                outputs[step["id"]] = expand(
                    child, child_values, full_id, guards, child_coordinator,
                    delegated_scope or declared != "current", target, template_mode, weight, checks,
                )
            else:
                executor = declared_executor
                # A nested recipe's current AI may differ from the root coordinator.
                # Its commands then need delegated execution, even without restrictions.
                if executor == "current" and (delegated_scope or coordinator != args.adapter):
                    executor = coordinator
                target.append({"id": full_id, "uses": child.name, "skill_path": str(child.path), "with": child_values, "application": command_application(context, child, args.profile, args.adapter, executor=executor, conversation_origin=args.conversation_origin, model_escalation_reason=deep_steps.pop(full_id, None)), "handoff": resolved_handoff(child, recipe=True)})
                if checks:
                    target[-1]['input_checks'] = checks
                progress_weights[full_id] = weight
                if guards:
                    target[-1]["when"] = {"all": guards}
                outputs[step["id"]] = step_output_reference(full_id)
        spec = skill.recipe["outputs"]["result"]
        if "template" in spec:
            contract = load_contract(skill.path.parent, spec, values, outputs)
            return bind_contract(contract, lambda ref: resolve_value(ref, values, outputs))
        return resolve_value(spec["value"], values, outputs)

    result = expand(root, initial, "", [], args.adapter, False, plan)
    if deep_steps:
        raise EvoError("--deep-step names unknown command steps: " + ", ".join(sorted(deep_steps)))
    payload = {
        "version": PROTOCOL_VERSION,
        "recipe": root.name,
        "profile": profile_payload(context, args.profile, args.adapter),
        "execution": {"mode": "sequential", "failure": "fail-fast", "steps": plan},
        "result": result,
    }
    if "flow" in root.recipe:
        payload["flow"] = root.recipe["flow"]
    if any(weight != 1 for weight in progress_weights.values()):
        payload["progress"] = {"weights": progress_weights}
    if any("when" in step or any("when" in child for child in step.get("steps", [])) for step in plan):
        payload["execution"]["conditions"] = "exact-equals-v1"
    if any("for_each" in step for step in plan):
        payload["execution"]["iterations"] = "json-array-sequential-v1"
    validate_recipe_snapshot(payload)
    print(json.dumps(payload, indent=2))


def positive_timeout(value: str) -> float:
    try:
        timeout = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("timeout must be a positive finite number of seconds") from exc
    if not math.isfinite(timeout) or timeout <= 0:
        raise argparse.ArgumentTypeError("timeout must be a positive finite number of seconds")
    return timeout


def cmd_core_launcher_only(_: argparse.Namespace) -> None:
    raise EvoError("core install, core update and core wizard must be invoked through .ai-evo/bin/ai-evo-skills")


def cmd_repository_status(args: argparse.Namespace) -> None:
    from .repository_status import collect_status, render_status
    report = collect_status(Path.cwd())
    print(json.dumps(report, ensure_ascii=False, indent=2) if args.format == "json" else render_status(report))


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(
        prog="ai-evo-skills",
        description="Manage the AI Evo core, project catalog, workspace publication and developer work state.",
    )
    root.add_argument("--version", action="version", version=f"%(prog)s {__version__}",
                      help="show the installed AI Evo Skills version and exit")
    areas = root.add_subparsers(dest="area", required=True)

    status = areas.add_parser(
        "status", aliases=["info"], help="show local installation and configuration readiness",
        description="Read-only workspace configuration: installation, required setup and optional integrations. No work history, network or repairs.",
    )
    status.add_argument("--format", choices=("text", "json"), default="text")
    status.set_defaults(func=cmd_repository_status)

    core = areas.add_parser(
        "core", help="install or update the reusable .ai-evo core",
        description="Install the core environment or update its Git checkout and environment.",
    )
    core_sub = core.add_subparsers(dest="core_command", required=True)
    core_sub.add_parser(
        "install", help="synchronize the core virtual environment from uv.lock",
        description="Install or repair the AI Evo core Python environment from uv.lock. No arguments required.",
    ).set_defaults(func=cmd_core_launcher_only)
    core_sub.add_parser(
        "update", help="fast-forward the core checkout and synchronize its environment",
        description="Update the AI Evo core with git pull --ff-only, then synchronize its Python environment. No arguments required.",
    ).set_defaults(func=cmd_core_launcher_only)

    wizard = core_sub.add_parser(
        "wizard", help="guide installation, catalog choice and optional integrations",
        description="Interactive setup; rerun to configure previously skipped options.",
    )
    wizard.add_argument("--project-root", type=Path, help="existing application Git root")
    wizard.set_defaults(func=cmd_core_launcher_only)

    catalog = areas.add_parser(
        "catalog", help="validate or author shared project knowledge in .ai-evo-prj",
        description="Validate and author commands, steps, recipes and effort profiles in .ai-evo-prj.",
    )
    catalog_sub = catalog.add_subparsers(dest="catalog_command", required=True)
    validate = catalog_sub.add_parser(
        "validate", help="validate the project catalog and publication configuration",
        description="Check the project catalog, adapters, profiles and publication targets for errors without writing files. No arguments required.",
    )
    validate.set_defaults(func=cmd_validate)
    describe = catalog_sub.add_parser(
        "describe", help="render a recipe or command interface as Markdown, plain text, or Discord text",
        description="Read the validated project catalog and render one recipe or command without executing it.",
    )
    describe.add_argument("kind", choices=("recipe", "cmd"), help="kind of catalog skill to describe")
    describe.add_argument("name", help="exact namespaced skill name")
    describe.add_argument("--format", choices=("markdown", "text", "discord"), default="markdown",
                          help="output format (default: markdown)")
    describe.set_defaults(func=cmd_catalog_describe)
    create = catalog_sub.add_parser(
        "create", help="create a catalog artifact from the canonical template",
        description="Create a new command, recipe-only step, recipe or effort profile from a core template.",
    )
    create_sub = create.add_subparsers(dest="create_kind", required=True)
    kind_help = {
        "command": "create a directly invocable shared command",
        "step": "create an internal recipe-only step",
        "effort-profile": "create a shared reasoning and resource profile",
    }
    for kind in ("command", "step", "effort-profile"):
        item = create_sub.add_parser(kind, help=kind_help[kind], description=kind_help[kind].capitalize() + ".")
        prefix = {
            "command": "<namespace>-cmd-",
            "step": "<namespace>-step-",
        }.get(kind, "<namespace>-")
        item.add_argument("name", help=f"required: short name for the new artifact; {prefix} is added automatically")
        item.set_defaults(func=cmd_create)
    recipe = create_sub.add_parser(
        "recipe", help="create a personal or shared recipe",
        description="Create a recipe; personal recipes are the default unless --catalog is supplied.",
    )
    recipe.add_argument("name", help="required: short recipe name; <namespace>-recipe- is added automatically")
    recipe.add_argument("--catalog", action="store_true",
                        help="optional: create a shared catalog recipe instead of a personal recipe")
    recipe.set_defaults(func=cmd_create)
    profile = catalog_sub.add_parser(
        "profile", help="inspect resolved effort-profile settings",
        description="Resolve effective effort-profile settings for an enabled adapter.",
    )
    profile_sub = profile.add_subparsers(dest="profile_command", required=True)
    resolve = profile_sub.add_parser(
        "resolve", help="print the effective profile as JSON",
        description="Resolve the selected or default effort profile for an adapter and print JSON.",
    )
    resolve.add_argument("--adapter", required=True, help="required: enabled AI adapter ID, e.g. codex or claude")
    resolve.add_argument("--ai-effort-profile", dest="profile",
                         help="optional: profile name; uses the project default when omitted")
    resolve.set_defaults(func=cmd_profile_resolve)

    workspace = areas.add_parser(
        "workspace", help="initialize, configure or publish the current application checkout",
        description=(
            "Initialize, configure or publish the current application checkout, including its "
            "project catalog and developer-local providers."
        ),
    )
    workspace_sub = workspace.add_subparsers(dest="workspace_command", required=True)
    init = workspace_sub.add_parser(
        "init", help="prepare this application checkout to use AI Evo Skills",
        description=(
            "From the core checkout, choose an application Git root and create the three area links, "
            "project catalog, developer work directory, ignore rules, configuration and AI entrypoints. "
            "From an already linked application checkout, initialize it in place. A namespace is required: "
            "pass --namespace or enter it at the terminal prompt. "
            "An identical initialization succeeds without changes; conflicting or incomplete "
            "existing state causes an error."
        ),
        epilog="Example: ai-evo-skills workspace init --project-root /path/to/app --namespace acme --adapter codex",
    )
    init.add_argument("--project-root", help="application Git root to initialize from the core checkout; prompted interactively from the core")
    init.add_argument("--project-dir", help="physical project catalog directory; defaults beside the core to <project>-ai-evo-prj")
    init.add_argument("--work-dir", help="physical developer work directory; defaults beside the core to <project>-ai-evo-work")
    init.add_argument("--namespace",
                      help="required namespace: pass it here or enter it at the terminal prompt; "
                           "in scripts, this option is required. Use 3-6 lowercase ASCII letters, e.g. acme")
    init.add_argument("--adapter", action="append", default=[],
                      help="AI client adapter to enable (e.g. codex); repeat to enable multiple adapters or choose interactively")
    init.set_defaults(func=cmd_init)
    publish = workspace_sub.add_parser(
        "publish", help="publish catalog entrypoints to enabled AI client directories",
        description="Make catalog commands and recipes available in enabled AI clients by reconciling their managed skill links. No arguments required.",
    )
    publish.add_argument("--dry-run", action="store_true",
                         help="optional: show planned link changes without modifying the workspace")
    publish.set_defaults(func=cmd_sync)
    setup = workspace_sub.add_parser(
        "setup", help="check core, project, work and local provider prerequisites",
        description="Check the three AI Evo areas and project progression, then reconcile required or active local providers.",
    )
    setup.add_argument("--provider", action="append", default=[], metavar="PROVIDER",
                       help="configure this optional provider now, e.g. discord-publisher; repeat if needed")
    setup.add_argument("--skip", action="append", default=[], metavar="PROVIDER",
                       help="optional: skip a non-required provider for this run; repeat for multiple providers")
    setup.set_defaults(func=cmd_setup_sync)

    human = areas.add_parser("human-input", help="native adapter human confirmation bridge")
    human_sub = human.add_subparsers(dest="human_input_command", required=True)
    native = human_sub.add_parser("serve", help="stdio MCP server launched by Codex or Claude")
    native.add_argument("--workspace", required=True)
    native.add_argument("--adapter", choices=["codex", "claude"], required=True)
    native.set_defaults(func=cmd_human_input)
    human_sub.add_parser("creation-authorization", help="read an existing human-authorized creation dialogue").set_defaults(func=cmd_human_input)
    human_sub.add_parser("request", help="register or read a structured catalog question; cannot supply human answers").set_defaults(func=cmd_human_input)
    human_sub.add_parser("install", help="register native human input in local Codex/Claude MCP settings").set_defaults(func=cmd_human_input)

    runtime = areas.add_parser(
        "runtime", help="plan and execute commands or recipes",
        description="Resolve catalog entrypoints into execution plans and advance trusted runtime state.",
    )
    runtime_sub = runtime.add_subparsers(dest="runtime_command", required=True)
    command_root = runtime_sub.add_parser(
        "command", help="plan, execute or finalize one catalog command",
        description="Resolve a command plan or execute a trusted delegated plan supplied on stdin.",
    )
    command_sub = command_root.add_subparsers(dest="command_command", required=True)
    command_plan = command_sub.add_parser(
        "plan", help="resolve a catalog command into an execution plan",
        description="Prepare a catalog command for execution: resolve its inputs and AI adapter, then print a JSON execution plan.",
    )
    command_plan.add_argument("name", help="required: fully qualified catalog command name")
    command_plan.add_argument("--adapter", required=True, help="required: AI adapter coordinating this command")
    command_plan.add_argument("--conversation-origin", action="store_true",
                              help="plan a short-lived delegated conversation turn using the selected adapter")
    command_plan.add_argument("--ai-effort-profile", dest="profile",
                              help="optional: effort profile name; uses the project default when omitted")
    command_plan.add_argument("--deep-reason",
                              help="reason to use the deep model for an eligible command")
    command_plan.add_argument("--input", action="append", default=[], metavar="KEY=VALUE",
                              help="optional: command input; repeat for multiple values")
    command_plan.add_argument("--inputs-json-stdin", action="store_true",
                              help="read an object of string inputs from stdin, keeping values out of argv")
    command_plan.add_argument("--activity-issue", type=int,
                              help="optional: issue number for activity; requires --activity-session")
    command_plan.add_argument("--activity-session",
                              help="optional: worklog session for activity; requires --activity-issue")
    command_plan.set_defaults(func=cmd_command_plan)
    execute = command_sub.add_parser(
        "execute", help="execute a trusted delegated command plan from stdin",
        description=(
            "Execute a previously resolved, trusted command plan read as JSON from standard input "
            "and report the native executor result. JSON on stdin is required; CLI options are optional."
        ),
    )
    execute.add_argument("--resume-session", help="optional: native executor session ID to resume when permitted")
    execute.add_argument("--correction", action="store_true",
                         help="optional: mark a resumed run as a correction; requires --resume-session")
    execute.add_argument("--timeout", type=positive_timeout, default=900.0,
                         help="optional: positive execution timeout in seconds (default: 900)")
    execute.add_argument("--artifacts-dir", help="optional: preserve native stdout/stderr here; requires an output schema")
    execute.add_argument("--conversation-origin", action="store_true",
                         help="sanitize transient native-session variables for a conversation turn")
    execute.set_defaults(func=cmd_command_execute)
    finalize = command_sub.add_parser('finalize', help='validate and persist current-AI output without executing again')
    finalize.add_argument('--plan', required=True, type=Path, help='resolved current-AI command or recipe-step plan')
    finalize.add_argument('--input', required=True, type=Path, help='native output file, preserved byte for byte')
    finalize.add_argument('--artifacts-dir', required=True, type=Path, help='new directory for validated result and presentations')
    finalize.set_defaults(func=cmd_command_finalize)

    recipe_root = runtime_sub.add_parser(
        "recipe", help="plan, advance or recover a recipe runtime",
        description="Resolve recipe plans and deterministically advance or recover their runtime state.",
    )
    recipe_sub = recipe_root.add_subparsers(dest="recipe_command", required=True)
    plan = recipe_sub.add_parser(
        "plan", help="expand a public or personal recipe into an execution plan",
        description="Prepare a shared or personal recipe for execution: expand its steps and print a JSON execution plan.",
    )
    plan.add_argument("name", help="required: fully qualified recipe name")
    plan.add_argument("--adapter", required=True, help="required: AI adapter coordinating this recipe")
    plan.add_argument("--conversation-origin", action="store_true",
                      help="resolve every recipe command as a delegated conversation step")
    plan.add_argument("--ai-effort-profile", dest="profile",
                      help="optional: effort profile name; uses the project default when omitted")
    plan.add_argument("--deep-step", action="append", default=[], metavar="STEP_ID=REASON",
                      help="route one eligible command step to the deep model; repeat if needed")
    plan.add_argument("--input", action="append", default=[], metavar="KEY=VALUE",
                      help="optional: recipe input; repeat for multiple values")
    plan.set_defaults(func=cmd_recipe_plan)
    advance = recipe_sub.add_parser(
        "advance", help="resolve the next deterministic recipe transition from stdin",
        description="Determine the next recipe step from runtime state supplied as JSON on standard input. JSON on stdin is required; CLI options are optional.",
    )
    advance.add_argument("--activity-issue", type=int, help="optional: issue number for worklog activity")
    advance.add_argument("--activity-session", help="optional: worklog session for activity")
    advance.set_defaults(func=cmd_recipe_advance)
    recover = recipe_sub.add_parser(
        "recover", help="build a new runtime state from a verified reusable prefix",
        description="Reuse verified completed recipe steps in a new runtime state. --source-state and --plan are always required; --evidence and --output-dir are also required unless --inspect is used.",
    )
    recover.add_argument("--source-state", required=True, help="required: previous recipe runtime state JSON file")
    recover.add_argument("--plan", required=True, help="required: new compatible recipe plan JSON file")
    recover.add_argument("--evidence", help="required except with --inspect: verified recovery evidence JSON file")
    recover.add_argument("--output-dir", help="required except with --inspect: new directory for recovered state and report")
    recover.add_argument("--inspect", action="store_true",
                         help="optional: print an evidence template without creating recovery state")
    recover.add_argument("--session-parameter", help="optional: replacement native session parameter for recovered state")
    recover.set_defaults(func=cmd_recipe_recover)

    work = areas.add_parser(
        "work", help="manage developer-owned activity and integration state in .ai-evo-work",
        description="Record work activity and operate developer-local integrations such as Discord.",
    )
    work_sub = work.add_subparsers(dest="work_command", required=True)
    work_git = work_sub.add_parser("git", help="synchronize the .ai-evo-work Git repository")
    work_git_sub = work_git.add_subparsers(dest="work_git_command", required=True)
    work_git_sub.add_parser("once", help="commit, pull and push once").set_defaults(func=cmd_work_git_once)
    work_git_run = work_git_sub.add_parser("run", help="synchronize continuously in the foreground")
    work_git_run.add_argument("--interval", type=positive_timeout, default=300.0,
                              help="seconds between cycles (default: 300)")
    work_git_run.add_argument("--max-backoff", type=positive_timeout, default=300.0,
                              help="maximum retry delay after an error (default: 300)")
    work_git_run.set_defaults(func=cmd_work_git_run)
    for action in ("start", "status", "stop", "restart"):
        item = work_git_sub.add_parser(action, help=f"{action} the detached work Git sync")
        if action in {"start", "restart"}:
            item.add_argument("--interval", type=positive_timeout, default=300.0,
                              help="seconds between cycles (default: 300)")
            item.add_argument("--max-backoff", type=positive_timeout, default=300.0,
                              help="maximum retry delay after an error (default: 300)")
        item.set_defaults(func=cmd_work_git_lifecycle)
    conversations = work_sub.add_parser("conversations", help="issue-scoped CLI conversation")
    conversations_sub = conversations.add_subparsers(dest="conversation_command", required=True)
    conversation_cli = conversations_sub.add_parser("cli", help="dialogue on one issue from this terminal")
    conversation_scope = conversation_cli.add_mutually_exclusive_group(required=True)
    conversation_scope.add_argument("--issue", type=int)
    conversation_scope.add_argument("--project", action="store_true", help="open issue-project")
    conversation_cli.add_argument("--text", help="send one turn and exit; otherwise use interactive mode")
    conversation_cli.set_defaults(func=cmd_conversation_cli)
    conversation_setup = conversations_sub.add_parser(
        "setup", help="guide private identity configuration and first Discord bridge launch")
    conversation_setup.add_argument("--no-start", action="store_true",
                                    help="configure and validate without starting the bridge")
    conversation_setup.add_argument("--override", action="store_true",
                                    help="update the AI adapter and optionally your Discord identity; stop the bridge first")
    conversation_setup.set_defaults(func=cmd_conversation_setup)
    conversation_run = conversations_sub.add_parser("run", help="run the selected conversation adapter in foreground")
    conversation_run.add_argument("--adapter", choices=("discord", "test"), default="discord",
                                      help="discord (default) or local outbound test collector")
    conversation_run.set_defaults(func=cmd_conversation_discord_run)
    for action in ("start", "status", "stop", "restart"):
        summary = ("complete first-run setup and start the detached Discord conversation bridge"
                   if action == "start" else
                   "stop and start the detached Discord conversation bridge" if action == "restart" else
                   f"{action} the detached conversation adapter")
        item = conversations_sub.add_parser(action, help=summary)
        item.add_argument("--adapter", choices=("discord", "test"), default="discord",
                                      help="discord (default) or local outbound test collector")
        item.set_defaults(func=cmd_conversation_lifecycle)
    emit = conversations_sub.add_parser("emit", help="queue a structured outbound JSON message for the local test adapter")
    emit.add_argument("--adapter", choices=("test",), required=True)
    emit.set_defaults(func=cmd_conversation_test_emit)
    conversation_recover = conversations_sub.add_parser("recover", help="reconcile one interrupted issue turn")
    conversation_recover.add_argument("--issue", type=int, required=True)
    conversation_recover.add_argument("--process-tree-verified-dead", action="store_true",
                                      help="manual assertion after verifying all native child processes have exited")
    conversation_recover.set_defaults(func=cmd_conversation_recover)
    context = conversations_sub.add_parser("context", help="verify a private conversation checkout binding")
    context_sub = context.add_subparsers(dest="context_command", required=True)
    context_verify = context_sub.add_parser("verify", help="check the bound checkout before a catalog step")
    context_verify.add_argument("--repository-root", required=True)
    context_verify.add_argument("--issue", type=int)
    context_verify.add_argument("--draft-id")
    context_verify.add_argument("--worklog-session-name", default="")
    context_verify.add_argument("--expected-coordinator-root", required=True)
    context_verify.add_argument("--expected-context-id", required=True)
    context_verify.add_argument("--expected-trunk-ref", required=True)
    context_verify.set_defaults(func=cmd_conversation_context_verify)
    identities = conversations_sub.add_parser("identities", help="encrypt or decrypt the private identity map")
    identity_sub = identities.add_subparsers(dest="identity_action", required=True)
    for action in ("encrypt", "decrypt"):
        item = identity_sub.add_parser(action)
        item.add_argument("--force", action="store_true")
        item.set_defaults(func=cmd_conversation_identity_crypto)
    effects = conversations_sub.add_parser("effect", help="workflow guard for one remote effect")
    effect_sub = effects.add_subparsers(dest="effect_command", required=True)
    for action in ("request", "authorize", "complete", "status"):
        item = effect_sub.add_parser(action)
        item.add_argument("--issue", type=int, required=True)
        if action != "status":
            item.add_argument("--attempt", required=True)
            item.add_argument("--effect", required=True,
                              choices=("push_branch", "pr_create", "pr_update", "pr_draft", "pr_stack_link",
                                       "issue_label", "issue_create_child", "issue_link_child",
                                       "issue_implementation_plan"))
            item.add_argument("--target", required=True)
            item.add_argument("--resource-version", required=True)
        if action in {"authorize", "complete"}:
            item.add_argument("--request-id", required=True)
        if action == "request":
            item.add_argument("--require-explicit-approval", action="store_true")
        item.set_defaults(func=cmd_conversation_effect)
    autopilot = work_sub.add_parser(
        "autopilot", help="manage authorization for one issue workflow attempt",
        description="Enable, revoke or inspect issue-scoped autopilot authorization.",
    )
    autopilot_sub = autopilot.add_subparsers(dest="autopilot_command", required=True)
    for action in ("enable", "disable", "status"):
        item = autopilot_sub.add_parser(action, help=f"{action} issue autopilot")
        item.add_argument("--issue", type=int, required=True, help="positive GitHub issue number")
        if action != "status":
            item.add_argument("--source", choices=("cli", "recipe-01"), default="cli",
                              help="origin of the explicit decision")
        if action == "enable":
            item.add_argument("--goal", choices=("draft-pr", "branch-only"), required=True)
        item.set_defaults(func=cmd_autopilot)
    decide = autopilot_sub.add_parser("decide-pending", help="record a literal recipe-00 answer")
    decide.add_argument("--session", required=True, help="issue-pending session name")
    decide.add_argument("--answer", choices=("yes", "no"), required=True)
    decide.add_argument("--goal", choices=("draft-pr", "branch-only"),
                        help="required when answer is yes")
    decide.set_defaults(func=cmd_autopilot)
    promote = autopilot_sub.add_parser("promote-pending", help="bind a pending answer to a created issue")
    promote.add_argument("--session", required=True, help="issue-pending session name")
    promote.add_argument("--issue", type=int, required=True)
    promote.set_defaults(func=cmd_autopilot)
    migrate = autopilot_sub.add_parser("migrate-pending", help="clean proven promoted pending decisions")
    migrate.set_defaults(func=cmd_autopilot)
    migrate_goal_parser = autopilot_sub.add_parser("migrate-goal", help="classify one legacy decision explicitly")
    migrate_goal_parser.add_argument("--issue", type=int, required=True)
    migrate_goal_parser.add_argument("--goal", choices=("draft-pr", "branch-only"), required=True)
    migrate_goal_parser.set_defaults(func=cmd_autopilot)
    complete = autopilot_sub.add_parser("complete", help="close the current issue delegation")
    complete.add_argument("--issue", type=int, required=True)
    complete.set_defaults(func=cmd_autopilot)
    check = autopilot_sub.add_parser("check", help="check a bounded operation immediately before its effect")
    check.add_argument("--issue", type=int, required=True)
    check.add_argument("--attempt", required=True)
    check.add_argument("--operation", required=True)
    check.add_argument("--target-issue", type=int, required=True)
    check.add_argument("--scope-json", help="versioned resource and ref claims from the operation-specific helper")
    check.set_defaults(func=cmd_autopilot)
    phase = autopilot_sub.add_parser("phase", help="recheck delegation before a recipe transition")
    phase.add_argument("--issue", type=int, required=True)
    phase.add_argument("--attempt", required=True)
    phase.set_defaults(func=cmd_autopilot)
    derived = autopilot_sub.add_parser("derive-child", help="grant one verified epic child a revocable delegation")
    derived.add_argument("--parent", type=int, required=True)
    derived.add_argument("--parent-attempt", required=True)
    derived.add_argument("--child", type=int, required=True)
    derived.add_argument("--child-attempt", required=True)
    derived.add_argument("--item-id", required=True)
    derived.add_argument("--github-id", type=int, required=True)
    derived.add_argument("--link-request-id", required=True)
    derived.add_argument("--link-resource-version", required=True)
    derived.add_argument("--relation-digest", required=True)
    derived.set_defaults(func=cmd_autopilot)
    resolutions = work_sub.add_parser('resolutions', help='record evidence-backed outcome resolution candidates')
    resolution_sub = resolutions.add_subparsers(dest='resolution_command', required=True)
    proposal = resolution_sub.add_parser('propose', help='record an AI-proposed route for a fallback or unmapped outcome')
    proposal.add_argument('--issue', type=int, required=True)
    proposal.add_argument('--attempt', required=True)
    proposal.add_argument('--source', required=True, help='runtime artifact directory with a fallback or unmapped resolution')
    proposal.add_argument('--proposal', required=True, help='JSON file matching the proposal schema')
    proposal.set_defaults(func=cmd_resolution_candidate)
    verification = resolution_sub.add_parser('verify', help='replay a later result and record an observed postcondition')
    verification.add_argument('--issue', type=int, required=True)
    verification.add_argument('--attempt', required=True)
    verification.add_argument('--candidate-id', required=True)
    verification.add_argument('--after', required=True, help='later runtime artifact directory')
    verification.add_argument('--action-evidence', required=True,
                              help='relative JSON receipt under the issue attempt for the attempted action')
    verification.set_defaults(func=cmd_resolution_candidate)
    review = resolution_sub.add_parser('review-bundle', help='export a verified candidate and inactive catalog rule for code review')
    review.add_argument('--issue', type=int, required=True)
    review.add_argument('--attempt', required=True)
    review.add_argument('--candidate-id', required=True)
    review.set_defaults(func=cmd_resolution_candidate)
    activity_root = work_sub.add_parser(
        "activity", help="record structured issue-worklog activity",
        description="Append best-effort progress, completion, waiting or failure notes to an issue worklog.",
    )
    activity_sub = activity_root.add_subparsers(dest="activity_command", required=True)
    delivery = activity_sub.add_parser("delivery", help="inspect local and Discord delivery evidence for one event")
    delivery.add_argument("--issue", type=int, required=True)
    delivery.add_argument("--event-id", required=True)
    delivery.add_argument("--session", help="required when an event id is reused across sessions")
    delivery.set_defaults(func=cmd_activity_delivery)
    note = activity_sub.add_parser(
        "note", help="append one activity note",
        description=(
            "Add a progress, completion, waiting or failure note to an issue worklog. --message is always required. "
            "Use --context with exactly one of --note-id or --event-id, or supply --issue, --session, "
            "--recipe and --event-id explicitly."
        ),
    )
    note.add_argument("--context", help="required for context form: token emitted by a command or recipe plan")
    note.add_argument("--note-id", help="optional with --context: logical ID; alternative to --event-id")
    note.add_argument("--issue", type=int, help="required without --context: issue number")
    note.add_argument("--session", help="required without --context: canonical worklog session name")
    note.add_argument("--recipe", help="required without --context: recipe name")
    note.add_argument("--command", help="optional without --context: command name")
    note.add_argument("--status", choices=("progress", "completed", "waiting", "failed"), default="progress",
                      help="optional: activity status (default: progress)")
    note.add_argument("--pull-request-url",
                      help="optional: canonical https://github.com/<owner>/<repo>/pull/<number> URL")
    note.add_argument("--event-id", help="required without --context; with --context, alternative to --note-id")
    note.add_argument("--message", required=True, help="required: activity text, from 1 to 500 characters")
    note.set_defaults(func=cmd_activity_note)
    bind_claude = activity_sub.add_parser(
        "bind-claude", help="associate this Claude session with one issue activity context",
        description="Bind the current Claude Code session to a planned step's issue context, including in an IDE. Run from Claude's Bash tool before approval prompts.",
    )
    bind_claude.add_argument("--context", required=True, help="required: note_context token from a planned command or recipe step")
    bind_claude.set_defaults(func=cmd_activity_bind_claude)
    activity_sub.add_parser(
        "install-claude-hooks", help="install Claude human-input activity hooks in this worktree",
        description="Add Claude question, approval and completion hooks to .claude/settings.local.json in this worktree, preserving existing settings. No arguments required.",
    ).set_defaults(func=cmd_activity_install_claude_hooks)
    activity_sub.add_parser(
        "claude-hook", help="record Claude permission lifecycle events from hook JSON on stdin",
        description="Receive Claude Code hook JSON on standard input and record waiting and ended activity for a bound session.",
    ).set_defaults(func=cmd_activity_claude_hook)
    discord = work_sub.add_parser(
        "discord", help="operate the developer-local Discord activity publisher",
        description=(
            "Run the developer-local Discord activity publisher, check its configuration and "
            "manage encrypted settings."
        ),
    )
    discord_sub = discord.add_subparsers(dest="discord_publisher_command", required=True)
    discord_once = discord_sub.add_parser(
        "once", help="process one publisher cycle and exit",
        description="Send pending issue worklog activity to Discord once and exit. No arguments required.",
    )
    discord_once.add_argument("--issue", type=int, help="optional: process only this issue number")
    discord_once.set_defaults(func=cmd_discord_publisher_once)
    discord_run = discord_sub.add_parser(
        "run", help="run the publisher continuously until interrupted",
        description="Continuously publish pending issue worklog activity to Discord until interrupted. No arguments required.",
    )
    discord_run.add_argument("--interval", type=positive_timeout, default=5.0,
                             help="optional: polling interval in seconds (default: 5)")
    discord_run.add_argument("--max-backoff", type=positive_timeout, default=60.0,
                             help="optional: maximum error backoff in seconds (default: 60)")
    discord_run.set_defaults(func=cmd_discord_publisher_run)
    for action in ("start", "stop", "restart", "status"):
        summary = ("show the detached Discord activity publisher status" if action == "status"
                   else f"{action} the detached Discord activity publisher")
        item = discord_sub.add_parser(action, help=summary)
        if action in {"start", "restart"}:
            item.add_argument("--interval", type=positive_timeout, default=5.0,
                              help="optional: polling interval in seconds (default: 5)")
            item.add_argument("--max-backoff", type=positive_timeout, default=60.0,
                              help="optional: maximum error backoff in seconds (default: 60)")
        item.set_defaults(func=cmd_discord_publisher_lifecycle)
    discord_check = discord_sub.add_parser(
        "check", help="validate local Discord configuration without network access",
        description="Check whether local Discord settings and publisher state are ready, without contacting Discord. No arguments required.",
    )
    discord_check.set_defaults(func=cmd_discord_publisher_check)
    discord_activity = discord_sub.add_parser(
        "activity", help="mute, unmute or inspect global activity publication",
        description="Control whether new activity events are published for this developer work area.",
    )
    discord_activity_sub = discord_activity.add_subparsers(dest="activity_command", required=True)
    activity_help = {
        "mute": "stop publishing new activity and advance local cursors",
        "unmute": "resume publishing activity created after the mute boundary",
        "status": "show whether activity publication is currently muted",
    }
    for action, summary in activity_help.items():
        discord_activity_sub.add_parser(action, help=summary, description=summary.capitalize() + ". No arguments required.").set_defaults(
            func=cmd_discord_publisher_activity
        )
    discord_config = discord_sub.add_parser(
        "config", help="encrypt or decrypt developer-local Discord JSON files",
        description="Manage password-protected copies of Discord secrets and configuration.",
    )
    discord_config_sub = discord_config.add_subparsers(dest="config_command", required=True)
    for action in ("encrypt", "decrypt"):
        summary = f"{action} Discord secrets and configuration JSON"
        item = discord_config_sub.add_parser(
            action, help=summary,
            description=summary.capitalize() + ". A password is required: pass --password, read it with --password-stdin or enter it at the terminal prompt.",
        )
        password_input = item.add_mutually_exclusive_group()
        password_input.add_argument("--password", help="required password: pass it here, use --password-stdin or enter it at the terminal prompt")
        password_input.add_argument("--password-stdin", action="store_true",
                                    help="read the required password from standard input instead of passing it or entering it at a prompt")
        item.add_argument("--force", action="store_true",
                          help="optional: replace a conflicting destination after validation")
        item.set_defaults(func=cmd_discord_publisher_config)
    discord_delete = discord_sub.add_parser(
        "can-delete", help="check whether archived issue state is safe to delete",
        description="Check whether an archived issue's Discord thread is closed so its local state can be deleted safely.",
    )
    discord_delete.add_argument("--issue", type=int, required=True, help="required: archived issue number")
    discord_delete.set_defaults(func=cmd_discord_publisher_can_delete)
    return root


def main() -> None:
    try:
        if len(sys.argv) == 1:
            parser().print_help()
            print("\nStart here: ai-evo-skills status (or info). Configure: ai-evo-skills core wizard.")
            return
        args = parser().parse_args()
        if os.environ.get("AI_EVO_EXECUTION_HANDOFF") == "resolved":
            coordinator = os.environ.get("AI_EVO_EXECUTION_SCOPE") == "recipe-coordinator"
            if args.func is cmd_command_plan or (not coordinator and args.func in (
                cmd_recipe_plan, cmd_command_execute, cmd_recipe_advance, cmd_recipe_recover,
            )):
                raise EvoError("handoff is already resolved: execute the supplied task without planning or delegating again")
        args.func(args)
    except (EvoError, ConversationError, AutopilotDenied, ExecutionError, ActivityConflict, ProcessTreeError, PublisherError, WorkGitError, DiscordClientError, SetupSyncError,
            OSError, KeyError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(124 if isinstance(exc, ExecutionTimeout) else 1) from exc


if __name__ == "__main__":
    main()
