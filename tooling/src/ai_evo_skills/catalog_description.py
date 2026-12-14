"""Deterministic, read-only rendering of project catalog skill interfaces."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

import yaml

from .yaml_loading import load_strict_yaml


class CatalogDescriptionError(ValueError):
    pass


def render_description(name: str, description: str, inputs: dict[str, Any],
                       glossary: dict[str, Any], *, format: str, prefix: str = "") -> str:
    required = [key for key, spec in inputs.items() if spec.get("required") is True]
    invocation = " ".join([prefix + name, *(f'{key}="<{key}>"' for key in required)])
    if format == "markdown":
        def cell(value: str) -> str:
            return value.replace("|", "\\|").replace("\n", " ")

        lines = [f"# {name}", "", description, "", f"`{invocation}`", ""]
        if inputs:
            lines += ["| Input | Type | Required | Default | Choices | Description |",
                      "|---|---|---|---|---|---|"]
            for key, spec in inputs.items():
                definition = glossary.get(key, {})
                choices = ", ".join(definition.get("choices", [])) or "—"
                default = repr(spec["default"]) if "default" in spec else "—"
                lines.append("| " + " | ".join(cell(str(value)) for value in (
                    key, definition.get("type", "—"), "yes" if spec.get("required") else "no",
                    default, choices, spec["description"],
                )) + " |")
        else:
            lines.append("No inputs.")
    elif format == "text":
        lines = [prefix + name, description, f"Invocation: {invocation}"]
        if inputs:
            lines.append("Inputs:")
            for key, spec in inputs.items():
                definition = glossary.get(key, {})
                details = [definition.get("type", "unspecified"),
                           "required" if spec.get("required") else f'default: {spec["default"]!r}']
                if definition.get("choices"):
                    details.append("choices: " + ", ".join(definition["choices"]))
                lines.append(f"- {key} ({'; '.join(details)}): {spec['description']}")
        else:
            lines.append("No inputs.")
    elif format == "discord":
        lines = [f"**{prefix}{name}**", description, f"Uso: `{invocation}`"]
        if inputs:
            lines.append("**Input**")
            for key, spec in inputs.items():
                definition = glossary.get(key, {})
                details = ["obbligatorio" if spec.get("required") else f'default: {spec["default"]!r}']
                if definition.get("type"):
                    details.append(definition["type"])
                if definition.get("choices"):
                    details.append("scelte: " + ", ".join(definition["choices"]))
                lines.append(f"`{key}` — {' · '.join(details)}: {spec['description']}")
        else:
            lines.append("Nessun input.")
        return "\n\n".join(lines)
    else:
        raise CatalogDescriptionError(f"unknown description format: {format}")
    return "\n".join(lines)


def _read_regular_yaml(path: Path) -> Any:
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 1024 * 1024:
        raise CatalogDescriptionError(f"missing or unsafe catalog file: {path}")
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        with os.fdopen(descriptor, encoding="utf-8") as stream:
            value = load_strict_yaml(stream.read())
            if not isinstance(value, dict):
                raise CatalogDescriptionError(f"catalog file must be a mapping: {path}")
            return value
    except (OSError, UnicodeError, ValueError, yaml.YAMLError) as exc:
        raise CatalogDescriptionError(f"cannot read catalog file: {path}: {exc}") from exc


def project_catalog_description(project: Path, kind: str, name: str, *, format: str,
                                prefix: str = "") -> str:
    if kind not in {"recipe", "cmd"} or re.fullmatch(r"[a-z][a-z0-9-]{2,127}", name) is None:
        raise CatalogDescriptionError(f"unknown project skill: {name}")
    skills = project / ".ai-evo-prj/skills"
    collections = ("catalog/recipes", "custom/recipes") if kind == "recipe" else ("catalog/commands",)
    matches = []
    for collection in collections:
        directory = skills / collection / name
        if directory.is_symlink():
            raise CatalogDescriptionError(f"unsafe project skill directory: {directory}")
        if directory.is_dir():
            matches.append(directory)
    if len(matches) != 1:
        raise CatalogDescriptionError(f"unknown or ambiguous {kind}: {name}")
    directory = matches[0]
    skill_path = directory / "SKILL.md"
    if skill_path.is_symlink() or not skill_path.is_file() or skill_path.stat().st_size > 1024 * 1024:
        raise CatalogDescriptionError(f"missing or unsafe catalog file: {skill_path}")
    descriptor = os.open(skill_path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(descriptor, encoding="utf-8") as stream:
        skill_text = stream.read()
    match = re.match(r"\A---\n(.*?)\n---\n(.*)\Z", skill_text, re.S)
    if match is None:
        raise CatalogDescriptionError(f"invalid project skill frontmatter: {skill_path}")
    try:
        frontmatter = load_strict_yaml(match.group(1))
    except yaml.YAMLError as exc:
        raise CatalogDescriptionError(f"invalid project skill frontmatter: {skill_path}: {exc}") from exc
    expected = "recipe" if kind == "recipe" else "command"
    if (not isinstance(frontmatter, dict) or frontmatter.get("name") != name
            or not isinstance(frontmatter.get("description"), str)
            or not isinstance(frontmatter.get("metadata"), dict)
            or frontmatter["metadata"].get("ai-evo-kind") != expected):
        raise CatalogDescriptionError(f"invalid project skill frontmatter: {skill_path}")
    contract = None
    if kind == "recipe":
        recipe_path = directory / "recipe.yaml"
        from .input_contract import load_recipe_inputs
        from .execution import ExecutionError
        try:
            inputs, contract = load_recipe_inputs(recipe_path, _read_regular_yaml(recipe_path))
        except ExecutionError as exc:
            raise CatalogDescriptionError(str(exc)) from exc
    else:
        blocks = re.findall(r"```yaml ai-evo-interface\n(.*?)\n```", match.group(2), re.S)
        if len(blocks) != 1:
            raise CatalogDescriptionError(f"invalid command interface: {skill_path}")
        try:
            interface = load_strict_yaml(blocks[0])
        except yaml.YAMLError as exc:
            raise CatalogDescriptionError(f"invalid command interface: {skill_path}: {exc}") from exc
        from .input_contract import load_command_inputs
        from .execution import ExecutionError
        try:
            inputs, contract = load_command_inputs(skill_path, interface) if isinstance(interface, dict) else (None, None)
        except ExecutionError as exc:
            raise CatalogDescriptionError(str(exc)) from exc
    if not isinstance(inputs, dict):
        raise CatalogDescriptionError(f"invalid skill inputs: {skill_path}")
    if any(not isinstance(key, str) or not isinstance(spec, dict)
           or not isinstance(spec.get("description"), str)
           or ("required" not in spec and "default" not in spec)
           for key, spec in inputs.items()):
        raise CatalogDescriptionError(f"invalid skill inputs: {skill_path}")
    glossary_path = skills / "catalog/recipe-input-glossary.yaml"
    glossary = _read_regular_yaml(glossary_path).get("inputs", {}) if glossary_path.exists() else {}
    if not isinstance(glossary, dict):
        raise CatalogDescriptionError(f"invalid input glossary: {glossary_path}")
    if contract:
        from .input_contract import input_glossary
        glossary = input_glossary(contract)
    return render_description(name, frontmatter["description"], inputs, glossary, format=format, prefix=prefix)
