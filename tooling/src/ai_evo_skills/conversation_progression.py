"""Project-owned station progression for issue conversation summaries."""
from __future__ import annotations

import re
from pathlib import Path

import yaml

from .conversation_models import ConversationError
from .yaml_loading import load_strict_yaml


def load_progression(project: Path) -> dict:
    path = project / ".ai-evo-prj/skills/config/progression.yaml"
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 64 * 1024:
            raise ConversationError(f"project progression mapping is missing or unsafe: {path}")
        value = load_strict_yaml(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise ConversationError(f"cannot read project progression mapping: {path}: {exc}") from exc
    if (not isinstance(value, dict) or not {"schema_version", "profiles", "stations"} <= set(value)
            or set(value) - {"schema_version", "profiles", "stations", "macro_areas"}
            or type(value["schema_version"]) is not int or value["schema_version"] != 1
            or not isinstance(value["profiles"], dict) or not value["profiles"]
            or not isinstance(value["stations"], list) or not value["stations"]):
        raise ConversationError(f"invalid project progression mapping: {path}")
    stations = value["stations"]
    areas = value.get("macro_areas", {})
    if not isinstance(areas, dict) or ("macro_areas" in value and not areas):
        raise ConversationError(f"invalid macro areas in project progression mapping: {path}")
    for area_id, labels in areas.items():
        if (not isinstance(area_id, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", area_id)
                or not isinstance(labels, dict) or set(labels) != {"label_en", "label_it"}
                or any(not isinstance(labels[key], str) or not labels[key].strip()
                       for key in ("label_en", "label_it"))):
            raise ConversationError(f"invalid macro area in project progression mapping: {area_id!r}")
    ids: set[str] = set()
    recipes: set[str] = set()
    prefixes: set[str] = set()
    catalog = project / ".ai-evo-prj/skills/catalog/recipes"
    for station in stations:
        if (not isinstance(station, dict) or not {"id", "session_prefix", "recipes"} <= set(station)
                or set(station) - {"id", "session_prefix", "recipes", "skip_when", "macro_area", "layered_from"}
                or (areas and (not isinstance(station.get("macro_area"), str)
                               or station["macro_area"] not in areas))
                or (not areas and "macro_area" in station)
                or not isinstance(station["id"], str)
                or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,31}", station["id"])
                or station["id"] in ids or not isinstance(station["session_prefix"], str)
                or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}-", station["session_prefix"])
                or station["session_prefix"] in prefixes
                or not isinstance(station["recipes"], list) or not station["recipes"]):
            raise ConversationError(f"invalid station in project progression mapping: {path}")
        ids.add(station["id"])
        prefixes.add(station["session_prefix"])
        for name in station["recipes"]:
            if (not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9-]{2,127}", name)
                    or name in recipes):
                raise ConversationError(f"invalid or duplicate recipe in project progression mapping: {name!r}")
            recipes.add(name)
            directory = catalog / name
            skill = directory / "SKILL.md"
            try:
                if directory.is_symlink() or skill.is_symlink() or not skill.is_file() or skill.stat().st_size > 64 * 1024:
                    raise ConversationError(f"mapped progression recipe is missing or unsafe: {skill}")
                body = skill.read_text(encoding="utf-8")
                match = re.match(r"\A---\n(.*?)\n---\n", body, re.S)
                front = load_strict_yaml(match.group(1)) if match else None
            except (OSError, UnicodeError, yaml.YAMLError) as exc:
                raise ConversationError(f"cannot read mapped progression recipe: {skill}: {exc}") from exc
            if (not isinstance(front, dict) or front.get("name") != name
                    or not isinstance(front.get("metadata"), dict)
                    or front["metadata"].get("ai-evo-kind") != "recipe"):
                raise ConversationError(f"invalid mapped progression recipe: {skill}")
    for profile, entry in value["profiles"].items():
        if (not isinstance(profile, str) or not re.fullmatch(r"[a-z][a-z0-9-]{0,63}", profile)
                or not isinstance(entry, dict)
                or set(entry) != {"target", "label_en", "label_it"}
                or not isinstance(entry["target"], str)
                or entry["target"] not in ids
                or any(not isinstance(entry[key], str) or not entry[key].strip()
                       for key in ("label_en", "label_it"))):
            raise ConversationError(f"invalid profile in project progression mapping: {profile!r}")
    order = {station["id"]: index for index, station in enumerate(stations)}
    for station in stations:
        layered = station.get("layered_from")
        if layered is not None and not (
                isinstance(layered, dict) and set(layered) == {"station", "artifact", "mode"}
                and isinstance(layered["station"], str) and layered["station"] in order
                and order[layered["station"]] < order[station["id"]]
                and isinstance(layered["artifact"], str)
                and re.fullmatch(r"(?:[A-Za-z0-9_.-]|\{issue\})+", layered["artifact"])
                and layered["artifact"] not in {".", ".."}
                and isinstance(layered["mode"], str)
                and re.fullmatch(r"[A-Za-z0-9_-]+", layered["mode"])):
            raise ConversationError(f"invalid layered source for station {station['id']}")
        rule = station.get("skip_when")
        if rule is None:
            continue
        if not isinstance(rule, dict) or len(rule) != 1:
            raise ConversationError(f"invalid skip rule for station {station['id']}")
        if "later_started" in rule and rule["later_started"] is True:
            continue
        if ("completed" in rule and isinstance(rule["completed"], str)
                and rule["completed"] in order and order[rule["completed"]] > order[station["id"]]):
            continue
        mode = rule.get("mode")
        if (isinstance(mode, dict) and set(mode) == {"station", "artifact", "field", "equals"}
                and isinstance(mode["station"], str) and mode["station"] in order
                and order[mode["station"]] < order[station["id"]]
                and isinstance(mode["artifact"], str)
                and re.fullmatch(r"(?:[A-Za-z0-9_.-]|\{issue\})+", mode["artifact"])
                and mode["artifact"] not in {".", ".."}
                and isinstance(mode["field"], str)
                and re.fullmatch(r"[A-Za-z0-9_-]+", mode["field"])
                and (isinstance(mode["equals"], str) and re.fullmatch(r"[A-Za-z0-9_-]+", mode["equals"])
                     or isinstance(mode["equals"], list) and bool(mode["equals"])
                     and all(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]+", value)
                             for value in mode["equals"]))):
            continue
        raise ConversationError(f"invalid skip rule for station {station['id']}")
    return value
