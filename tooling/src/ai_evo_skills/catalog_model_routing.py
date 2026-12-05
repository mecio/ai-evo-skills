"""Resolve project-owned model choices for catalog commands."""
from __future__ import annotations

from pathlib import Path
from typing import Any
import re

import yaml

from .yaml_loading import load_strict_yaml


class CatalogModelRoutingError(ValueError):
    pass


MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}\Z")


def load_catalog_model_routing(project: Path) -> dict[str, Any] | None:
    path = project / "skills/config/model-routing.yaml"
    if not path.is_file():
        return None
    try:
        value = load_strict_yaml(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, yaml.YAMLError) as exc:
        raise CatalogModelRoutingError(f"invalid catalog model routing: {path}") from exc
    if not isinstance(value, dict) or value.get("version") != "1.0":
        raise CatalogModelRoutingError("catalog model routing requires version 1.0")
    policy = value.get("policy")
    profiles = value.get("profiles")
    commands = value.get("commands")
    current_mode = value.get("current_mode_commands", [])
    escalations = value.get("escalations", {})
    if not isinstance(escalations, dict):
        raise CatalogModelRoutingError("invalid catalog model escalations")
    escalation = escalations.get("deep", {})
    if (not isinstance(policy, dict) or policy.get("selection") not in
            {"recommendation-only", "enforced"} or not isinstance(profiles, dict)
            or not isinstance(commands, dict) or not isinstance(current_mode, list)):
        raise CatalogModelRoutingError("invalid catalog model routing structure")
    for name, profile in profiles.items():
        if not isinstance(name, str) or not isinstance(profile, dict):
            raise CatalogModelRoutingError("invalid catalog model profile")
        for adapter in ("claude", "codex"):
            choice = profile.get(adapter)
            if (not isinstance(choice, dict) or not isinstance(choice.get("model"), str)
                    or MODEL_NAME.fullmatch(choice["model"]) is None
                    or choice.get("reasoning") not in {"low", "medium", "high"}):
                raise CatalogModelRoutingError(f"invalid {adapter} model profile {name}")
    if any(not isinstance(command, str) or profile not in profiles
           for command, profile in commands.items()):
        raise CatalogModelRoutingError("catalog command model profile is unknown")
    if (any(not isinstance(command, str) for command in current_mode)
            or len(set(current_mode)) != len(current_mode)
            or any(command not in commands or commands[command] == "deep"
                   for command in current_mode)):
        raise CatalogModelRoutingError("invalid current-mode command model route")
    if escalation and (not isinstance(escalation, dict)
                       or escalation.get("from_profile") != "standard"
                       or "deep" not in profiles
                       or not isinstance(escalation.get("commands"), list)
                       or any(not isinstance(command, str) or commands.get(command) != "standard"
                              for command in escalation["commands"])):
        raise CatalogModelRoutingError("invalid deep model escalation")
    return value


def command_choice(routing: dict[str, Any] | None, command: str, adapter: str,
                   *, deep_reason: str | None = None) -> dict[str, str] | None:
    if routing is None or routing["policy"]["selection"] != "enforced":
        if deep_reason is not None:
            raise CatalogModelRoutingError("deep model escalation requires enforced routing")
        return None
    profile = routing["commands"].get(command)
    if profile is None:
        raise CatalogModelRoutingError(f"missing model route for {command}")
    if deep_reason is not None:
        allowed = routing.get("escalations", {}).get("deep", {}).get("commands", [])
        if not deep_reason.strip() or profile != "standard" or command not in allowed:
            raise CatalogModelRoutingError(f"deep model escalation is not allowed for {command}")
        profile = "deep"
    choice = routing["profiles"][profile].get(adapter)
    if not isinstance(choice, dict):
        raise CatalogModelRoutingError(f"missing {adapter} model for {command}")
    return choice


def requires_current_mode(routing: dict[str, Any] | None, command: str) -> bool:
    return bool(routing and command in routing.get("current_mode_commands", []))
