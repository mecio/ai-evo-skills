"""Deterministic, bounded recipe progress derived from validated runtime transitions."""
from __future__ import annotations

import hashlib
import fcntl
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .activity import activity_dir, validate_coordinates
from .recipe_runtime import resolve_output


def _session_file(issue_root: Path, session: str) -> Path:
    digest = hashlib.sha256(session.encode("utf-8")).hexdigest()
    return issue_root / "activity" / "recipe-progress" / f"{digest}.json"


def _weight(plan: dict, step_id: str) -> int:
    return plan.get("progress", {}).get("weights", {}).get(step_id, 1)


def calculate_recipe_progress(request: dict, transition: dict) -> dict:
    """Count verified command results; unresolved for_each cardinality stays unknown."""
    plan, results = request["plan"], request["results"]
    by_id = {result["step"]: result for result in results}
    outputs = {result["step"]: result["output"] for result in results
               if result["status"] in {"succeeded", "skipped"}}
    steps: list[tuple[str, int]] = []
    unknown_total = False
    for node in plan["execution"]["steps"]:
        if "for_each" not in node:
            steps.append((node["id"], _weight(plan, node["id"])))
            continue
        try:
            raw = resolve_output(node["for_each"]["items"], outputs)
            items = json.loads(raw) if isinstance(raw, str) else raw
        except (KeyError, ValueError, TypeError):
            unknown_total = True
            continue
        if not isinstance(items, list):
            unknown_total = True
            continue
        for index in range(len(items)):
            for template in node["steps"]:
                step_id = template["id"].replace(node["id"] + ".", node["id"] + f".{index}.", 1)
                steps.append((step_id, _weight(plan, template["id"])))
    applicable = [(step_id, weight) for step_id, weight in steps
                  if by_id.get(step_id, {}).get("status") != "skipped"]
    completed = [(step_id, weight) for step_id, weight in applicable
                 if by_id.get(step_id, {}).get("status") == "succeeded"]
    total_weight = sum(weight for _, weight in applicable)
    completed_weight = sum(weight for _, weight in completed)
    current = transition.get("step") if transition["status"] == "ready" else None
    return {
        "schema_version": 1,
        "recipe": plan["recipe"],
        "plan_sha256": hashlib.sha256(json.dumps(plan, sort_keys=True, separators=(",", ":"),
                                         ensure_ascii=False).encode("utf-8")).hexdigest(),
        "results_count": len(results),
        "status": transition["status"],
        "completed_steps": len(completed),
        "total_steps": len(applicable) if not unknown_total else None,
        "completed_weight": completed_weight,
        "total_weight": total_weight if not unknown_total else None,
        "current_step": current["id"] if current else None,
        "current_command": current["uses"] if current else None,
    }


def save_recipe_progress(start: Path, issue: int, session: str,
                         request: dict, transition: dict) -> None:
    """Publish a result summary without command outputs; older retries cannot regress it."""
    validate_coordinates(issue, session)
    issue_root = activity_dir(start, issue).parent
    target = _session_file(issue_root, session)
    target.parent.mkdir(exist_ok=True)
    if target.parent.is_symlink():
        raise ValueError("recipe progress directory must not be a symlink")
    value = calculate_recipe_progress(request, transition)
    value.update({"issue": issue, "session": session,
                  "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
    lock_fd = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        previous = read_recipe_progress(issue_root, session)
        if previous is not None:
            if previous["plan_sha256"] != value["plan_sha256"]:
                raise ValueError("recipe progress plan changed within a session")
            if previous["results_count"] > value["results_count"]:
                return
        descriptor, temporary = tempfile.mkstemp(dir=target.parent, prefix=".progress-")
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                json.dump(value, stream, ensure_ascii=False, sort_keys=True)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, target)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
    finally:
        os.close(lock_fd)


def read_recipe_progress(issue_root: Path, session: str) -> dict | None:
    target = _session_file(issue_root, session)
    if ((issue_root / "activity").is_symlink() or target.parent.is_symlink()
            or target.is_symlink() or not target.is_file()):
        return None
    try:
        if target.stat().st_size > 8192:
            return None
        value = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        return None
    if (not isinstance(value, dict) or value.get("schema_version") != 1
            or value.get("session") != session or type(value.get("issue")) is not int
            or not isinstance(value.get("recipe"), str)
            or not isinstance(value.get("plan_sha256"), str)
            or type(value.get("results_count")) is not int
            or type(value.get("completed_steps")) is not int
            or type(value.get("completed_weight")) is not int
            or value["completed_steps"] < 0 or value["completed_weight"] < 0
            or (value.get("total_steps") is not None
                and (type(value["total_steps"]) is not int
                     or value["total_steps"] < value["completed_steps"]))
            or ((value.get("total_steps") is None) != (value.get("total_weight") is None))
            or (value.get("total_weight") is not None
                and (type(value["total_weight"]) is not int
                     or value["total_weight"] < value["completed_weight"]))
            or not isinstance(value.get("status"), str)
            or (value.get("current_command") is not None
                and not isinstance(value["current_command"], str))):
        return None
    return value
