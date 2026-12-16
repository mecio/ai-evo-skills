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


def issue_preview_response(issue: dict, *, language: str, can_import: bool) -> tuple[str, tuple[dict, ...]]:
    """Render trusted template structure; issue text never becomes an action."""
    import json
    from string import Template
    from .conversation_models import ConversationError

    number = issue.get("number")
    if type(number) is not int or not 1 <= number <= 999999999999999999:
        raise ConversationError("invalid issue preview number")
    path = files("ai_evo_skills").joinpath("templates", "discord", "issue_preview.json.tpl")
    template = json.loads(path.read_text(encoding="utf-8"))[language]
    description = issue["body"].strip() or template["empty"]
    if len(description) > 3000:
        description = description[:3000] + "…"
    values = {"number": str(number), "title": issue["title"], "state": issue["state"],
              "url": issue["url"], "description": description,
              "assignees": ", ".join(item["login"] for item in issue["assignees"]) or template["unassigned"]}
    values["instruction"] = Template(template["instruction"]).substitute(number=number) if can_import else template["observer_instruction"]
    actions = ({key: Template(value).substitute(number=number)
                for key, value in template["action"].items()},) if can_import else ()
    return Template(template["text"]).substitute(values), actions


def command_choice_response(name: str, *, language: str, adapter: str) -> tuple[str, tuple[dict, ...]]:
    """Present finite core command choices as text plus adapter actions."""
    import json
    path = files("ai_evo_skills").joinpath("templates", "discord", "command_choices.json.tpl")
    template = json.loads(path.read_text(encoding="utf-8"))[name]
    prefix = "!" if adapter == "discord" else "/"
    choices = tuple({"label": item["label"], "command": prefix + item["command"]}
                    for item in template["choices"])
    text = template["prompt"][language] + "\n" + "\n".join(
        f"- {item['label']}: `{item['command']}`" for item in choices)
    return text, choices if adapter == "discord" else ()
