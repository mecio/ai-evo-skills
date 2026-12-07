"""Core-owned JSON fragments for Discord conversation output contracts."""
from __future__ import annotations

from importlib.resources import files


_TEMPLATES = {
    "clarification_request": "clarification_request.json.tpl",
    "decision_request": "decision_request.json.tpl",
    "next_actions": "next_actions.json.tpl",
}


def discord_response_templates(properties: dict) -> list[str]:
    """Offer only fragments supported by the selected project's output schema."""
    root = files("ai_evo_skills").joinpath("templates", "discord")
    return [
        "Fill this core Discord response template for the verified current issue. "
        "Replace every angle-bracket placeholder, include only fields allowed by the selected output schema, "
        "and return the full schema-compliant output object. This fragment is not a standalone response. "
        f"Template for {field}:\n{root.joinpath(filename).read_text(encoding='utf-8')}"
        for field, filename in _TEMPLATES.items() if field in properties
    ]
