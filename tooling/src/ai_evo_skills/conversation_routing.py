"""Validated, project-owned routing for managed conversations."""
from __future__ import annotations

import json
import os
import stat
from dataclasses import dataclass
from functools import lru_cache
from importlib.resources import files
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator

from .conversation_models import ConversationError
from .yaml_loading import load_strict_yaml


ROUTING_PATH = Path("skills/config/conversation-routing.yaml")
MAX_ROUTING_BYTES = 64 * 1024


@lru_cache(maxsize=1)
def _validator() -> Draft202012Validator:
    schema = json.loads(files("ai_evo_skills").joinpath("conversation-routing.schema.json").read_text())
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


@dataclass(frozen=True)
class ConversationRouting:
    """Read and resolve the exact catalog routing file; values remain catalog-owned."""

    catalog: Path
    value: dict[str, Any]

    @classmethod
    def from_project(cls, project: Path, *, optional: bool = False) -> ConversationRouting | None:
        return cls.from_catalog(Path(project) / ".ai-evo-prj", optional=optional)

    @classmethod
    def from_catalog(cls, catalog: Path, *, optional: bool = False) -> ConversationRouting | None:
        catalog = Path(catalog)
        path = catalog / ROUTING_PATH
        if not os.path.lexists(path):
            if os.path.lexists(path.with_name("conversations.yaml")):
                raise ConversationError(f"legacy conversations.yaml is unsupported; rename it to {path.name}")
            if optional:
                return None
        try:
            if not os.path.lexists(path) or path.is_symlink():
                raise ConversationError(f"project conversation index is missing or unsafe: {path}")
            descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
            try:
                info = os.fstat(descriptor)
                if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_ROUTING_BYTES:
                    raise ConversationError(f"project conversation index is missing or unsafe: {path}")
                with os.fdopen(descriptor, "rb", closefd=False) as stream:
                    raw = stream.read(MAX_ROUTING_BYTES + 1)
                if len(raw) > MAX_ROUTING_BYTES:
                    raise ConversationError(f"project conversation index is missing or unsafe: {path}")
            finally:
                os.close(descriptor)
            value = load_strict_yaml(raw.decode("utf-8"))
        except (OSError, UnicodeError, yaml.YAMLError) as exc:
            raise ConversationError(f"cannot read project conversation routing: {path}") from exc
        error = next(_validator().iter_errors(value), None)
        if error is not None:
            location = "/" + "/".join(str(part) for part in error.absolute_path)
            raise ConversationError(f"invalid project conversation routing at {location}: {error.message}")
        return cls(catalog, value)

    def command(self, role: str, *, optional: bool = False) -> str | None:
        result = self.value.get("commands", {}).get(role)
        if result is None and not optional:
            raise ConversationError(f"project conversation command is not configured: {role}")
        return result

    def handoff(self, role: str, *, optional: bool = False) -> dict[str, Any] | None:
        result = self.value.get("handoffs", {}).get(role)
        if result is None and not optional:
            raise ConversationError(f"project handoff is not configured: {role}")
        return result

    def native_question(self, role: str) -> dict[str, Any]:
        result = self.value.get('native_question_routes', {}).get(role)
        if result is None:
            raise ConversationError(f'project native question route is not configured: {role}')
        return result

    def context_probe(self) -> tuple[str, int] | None:
        path = self.value.get("context_probe_script")
        return (path, self.value["context_probe_protocol"]) if path is not None else None
