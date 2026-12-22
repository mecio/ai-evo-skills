"""Project-mapped recipe entrypoint shared after adapter normalization."""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any

from .conversation_models import ConversationError
from .conversation_skill_catalog import project_handoff_skill


@dataclass(frozen=True)
class PendingRecipeRoute:
    role: str
    recipe: str
    execution_root: Path


class ProjectRecipeBus:
    """Resolve a station and enter the ordinary recipe planner/runtime."""

    def __init__(self, agent: Any):
        self.agent = agent

    def mapped_recipe(self, role: str, project: Path | None = None) -> str | None:
        project = project or getattr(self.agent, "project_root", None)
        if not isinstance(project, Path):
            return None
        try:
            kind, name = project_handoff_skill(project, role)
        except ConversationError as exc:
            if "is not configured" in str(exc) or "index is missing" in str(exc):
                return None
            raise
        if kind != "recipe":
            raise ConversationError(f"project handoff must be a recipe: {role}")
        return name

    def execute_pending(self, route: PendingRecipeRoute, *, draft_id: str,
                        turn_id: str, adapter: str, inputs: dict[str, str],
                        artifacts: Path,
                        post_step_guard: dict[str, Any] | None = None) -> dict[str, Any]:
        if self.mapped_recipe(route.role, route.execution_root) != route.recipe:
            raise ConversationError("selected checkout has a different project recipe")
        result = self.agent.invoke_skill(turn_id, route.recipe, "recipe", 0, adapter,
                                         artifacts, project_root=route.execution_root,
                                         inputs=inputs, pending_draft_id=draft_id,
                                         post_step_guard=post_step_guard)
        envelope = result.value if hasattr(result, "value") else result
        if (not isinstance(envelope, dict) or envelope.get("kind") != "recipe"
                or envelope.get("name") != route.recipe):
            raise ConversationError("project recipe returned another entrypoint")
        try:
            value = json.loads(envelope["output"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ConversationError("project recipe returned invalid JSON") from exc
        if not isinstance(value, dict):
            raise ConversationError("project recipe returned an invalid object")
        return value
