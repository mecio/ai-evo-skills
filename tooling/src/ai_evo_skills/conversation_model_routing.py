"""Developer-owned model choices for top-level conversation turns."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .connector_paths import connectors_directory
from .conversation_models import ConversationError
from .conversation_store import _private_directory, _read_json, _write_json


ROUTES = ("discussion", "inquiry", "supervisor", "project_discussion")
ADAPTERS = ("claude", "codex")
REASONING_LEVELS = ("low", "medium", "high")
MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}\Z")


def routing_path(root: Path, adapter: str) -> Path:
    if adapter not in ADAPTERS:
        raise ConversationError("unknown model adapter")
    return connectors_directory(root) / adapter / "model-routing.json"


def default_value(adapter: str) -> dict[str, Any]:
    if adapter not in ADAPTERS:
        raise ConversationError("unknown model adapter")
    return {"schema_version": 1, "adapter": adapter,
            "routes": {route: None for route in ROUTES},
            "reasoning": {route: None for route in ROUTES}}


@dataclass(frozen=True)
class ModelRouting:
    adapter: str
    routes: dict[str, str | None]
    reasoning: dict[str, str | None] | None = None

    @classmethod
    def load(cls, root: Path, adapter: str, *, repair_permissions: bool = False) -> ModelRouting:
        path = routing_path(root, adapter)
        value = _read_json(path, repair_permissions=repair_permissions)
        if value is None:
            value = default_value(adapter)  # Existing installations retain native model selection until setup.
        routes = value.get("routes")
        reasoning = value.get("reasoning", {route: None for route in ROUTES})
        if (set(value) not in ({"schema_version", "adapter", "routes"},
                               {"schema_version", "adapter", "routes", "reasoning"})
                or type(value["schema_version"]) is not int or value["schema_version"] != 1
                or value["adapter"] != adapter or not isinstance(routes, dict)
                or set(routes) != set(ROUTES)
                or any(model is not None and (not isinstance(model, str)
                                              or MODEL_NAME.fullmatch(model) is None)
                       for model in routes.values())
                or not isinstance(reasoning, dict) or set(reasoning) != set(ROUTES)
                or any(level is not None and level not in REASONING_LEVELS
                       for level in reasoning.values())):
            raise ConversationError(f"invalid model routing for {adapter}")
        return cls(adapter, routes, reasoning)

    def model(self, route: str) -> str | None:
        if route not in ROUTES:
            raise ConversationError("unknown model routing role")
        return self.routes[route]

    def reasoning_level(self, route: str) -> str | None:
        if route not in ROUTES:
            raise ConversationError("unknown model routing role")
        return (self.reasoning or {}).get(route)


def ensure_default(root: Path, adapter: str) -> bool:
    """Create the versioned default once; preserve and validate developer edits."""
    path = routing_path(root, adapter)
    _private_directory(root / "integrations")
    _private_directory(connectors_directory(root))
    _private_directory(path.parent)
    if os.path.lexists(path):
        ModelRouting.load(root, adapter, repair_permissions=True)
        return False
    _write_json(path, default_value(adapter))
    ModelRouting.load(root, adapter)
    return True
