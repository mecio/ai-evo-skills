"""Read-only discovery of project command and recipe entrypoints."""
from __future__ import annotations

import os
import re
import stat
from pathlib import Path

import yaml

from .conversation_models import ConversationError
from .yaml_loading import load_strict_yaml


def project_skill_names(project: Path, kind: str, query: str | None = None) -> list[str]:
    if kind not in {"recipe", "cmd"}:
        raise ConversationError("unknown project skill kind")
    try:
        skills = (project / ".ai-evo-prj" / "skills").resolve(strict=True)
    except OSError as exc:
        raise ConversationError(f"project skill catalog is unavailable: {exc}") from exc
    if not skills.is_dir():
        raise ConversationError("project skill catalog is not a directory")
    collections = (("catalog/commands",) if kind == "cmd"
                   else ("catalog/recipes", "custom/recipes"))
    expected_kind = "command" if kind == "cmd" else "recipe"
    names: set[str] = set()
    for collection in collections:
        root = skills / collection
        if not os.path.lexists(root):
            continue
        if root.is_symlink() or not root.is_dir():
            raise ConversationError(f"unsafe project skill collection: {root}")
        try:
            entries = sorted(root.iterdir())
        except OSError as exc:
            raise ConversationError(f"cannot list project skills: {root}: {exc}") from exc
        for entry in entries:
            if entry.name.startswith("_") and collection == "catalog/recipes":
                continue  # Internal steps and iterations are not entrypoints.
            path = entry / "SKILL.md"
            try:
                if entry.is_symlink() or not entry.is_dir():
                    raise ConversationError(f"unsafe project skill entry: {entry}")
                descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
                try:
                    info = os.fstat(descriptor)
                    if not stat.S_ISREG(info.st_mode) or info.st_size > 64 * 1024:
                        raise ConversationError(f"unsafe project skill file: {path}")
                    with os.fdopen(descriptor, "r", encoding="utf-8", closefd=False) as stream:
                        body = stream.read(64 * 1024 + 1)
                    if len(body) > 64 * 1024:
                        raise ConversationError(f"unsafe project skill file: {path}")
                finally:
                    os.close(descriptor)
                match = re.match(r"\A---\n(.*?)\n---\n", body, re.S)
                if match is None:
                    raise ConversationError(f"invalid project skill frontmatter: {path}")
                front = load_strict_yaml(match.group(1))
            except (OSError, UnicodeError, yaml.YAMLError) as exc:
                raise ConversationError(f"cannot read project skill: {path}: {exc}") from exc
            metadata = front.get("metadata") if isinstance(front, dict) else None
            if (not re.fullmatch(r"[a-z][a-z0-9-]{2,127}", entry.name)
                    or not isinstance(front, dict) or front.get("name") != entry.name
                    or not isinstance(metadata, dict) or metadata.get("ai-evo-kind") != expected_kind):
                raise ConversationError(f"invalid project skill entry: {path}")
            if entry.name in names:
                raise ConversationError(f"duplicate project skill name: {entry.name}")
            names.add(entry.name)
    return sorted(name for name in names if query is None or query.casefold() in name.casefold())


def project_handoff_skill(project: Path, role: str) -> tuple[str, str]:
    """Resolve a bridge handoff from the project-owned conversation index."""
    index = project / ".ai-evo-prj" / "skills" / "config" / "conversations.yaml"
    try:
        if index.is_symlink() or not index.is_file() or index.stat().st_size > 64 * 1024:
            raise ConversationError("project conversation index is missing or unsafe")
        value = load_strict_yaml(index.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise ConversationError("cannot read project conversation index") from exc
    mapping = value.get("handoffs") if isinstance(value, dict) else None
    entry = mapping.get(role) if isinstance(mapping, dict) else None
    if not isinstance(entry, dict):
        raise ConversationError(f"project handoff is not configured: {role}")
    if role == "implementation_plan" and entry.get("kind") == "local-script":
        if (set(entry) != {"kind", "path", "protocol"}
                or not isinstance(entry.get("path"), str)
                or not re.fullmatch(r"scripts/[A-Za-z0-9_.-]+", entry["path"])
                or type(entry.get("protocol")) is not int or entry["protocol"] != 1):
            raise ConversationError(f"invalid project handoff: {role}")
        return "local-script", entry["path"]
    if set(entry) != {"kind", "name"}:
        raise ConversationError(f"project handoff is not configured: {role}")
    kind, name = entry["kind"], entry["name"]
    if (not isinstance(kind, str) or kind not in {"recipe", "cmd"} or not isinstance(name, str)
            or not re.fullmatch(r"[a-z][a-z0-9-]{2,127}", name)):
        raise ConversationError(f"invalid project handoff: {role}")
    if name not in project_skill_names(project, kind, name):
        raise ConversationError(f"project handoff skill is missing: {name}")
    return kind, name
