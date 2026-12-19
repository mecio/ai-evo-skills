"""Generic project-owned workflow actions for issue conversations."""
from __future__ import annotations

import json
from functools import lru_cache
from importlib.resources import files
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from .conversation_models import ConversationError
from .conversation_plan_validation import local_handoff_script, _call


@lru_cache(maxsize=1)
def _validator() -> Draft202012Validator:
    schema = json.loads(files("ai_evo_skills").joinpath(
        "conversation-workflow-actions.schema.json").read_text())
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def _validate(value: Any, issue: int) -> dict[str, Any]:
    if not isinstance(value, dict) or type(value.get("issue")) is not int or value["issue"] != issue:
        raise ConversationError("invalid project workflow actions")
    if next(_validator().iter_errors(value), None) is not None:
        raise ConversationError("invalid project workflow actions")
    names = [action["name"] for action in value["actions"]]
    if len(set(names)) != len(names):
        raise ConversationError("duplicate project workflow action")
    return value


def inspect(project: Path, coordinator: Path, issue: int) -> dict[str, Any]:
    script = local_handoff_script(project, coordinator, "workflow_actions")
    return _validate(_call(script, coordinator, ["inspect", "--issue", str(issue)]), issue)


def revalidate(project: Path, coordinator: Path, issue: int,
               inspected: dict[str, Any]) -> dict[str, Any]:
    script = local_handoff_script(project, coordinator, "workflow_actions")
    fresh = _validate(_call(script, coordinator, ["revalidate", "--issue", str(issue),
                                           "--fingerprint", inspected["fingerprint"]]), issue)
    if fresh != inspected:
        raise ConversationError("project workflow action changed; request its current status")
    return fresh


def reconcile(project: Path, coordinator: Path, issue: int) -> None:
    script = local_handoff_script(project, coordinator, "workflow_actions")
    result = _call(script, coordinator, ["reconcile", "--issue", str(issue)])
    if (not isinstance(result, dict) or set(result) != {"schema_version", "issue", "status"}
            or result["schema_version"] != 1 or type(result["issue"]) is not int
            or result["issue"] != issue or result["status"] not in {"unchanged", "reconciled"}):
        raise ConversationError("invalid project workflow reconciliation")


def action(value: dict[str, Any], name: str) -> dict[str, Any] | None:
    return next((item for item in value["actions"] if item["name"] == name), None)
