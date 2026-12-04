"""Deterministic, project-owned plan validation protocol for conversations."""
from __future__ import annotations

import json
import os
import re
import stat
import subprocess
from pathlib import Path
from typing import Any
import yaml

from .conversation_models import ConversationError
from .yaml_loading import load_strict_yaml


SHA = re.compile(r"[0-9a-f]{64}\Z")
SCRIPT = re.compile(r"scripts/[A-Za-z0-9_.-]+\Z")


def local_handoff_script(project: Path, coordinator: Path, role: str) -> Path:
    """Resolve a configured local script in the bound coordinator checkout."""
    if role not in {"plan_validation", "implementation_plan", "plan_revision_choices"}:
        raise ConversationError("unknown local handoff")
    index = project / ".ai-evo-prj/skills/config/conversations.yaml"
    try:
        if index.is_symlink() or not index.is_file() or index.stat().st_size > 64 * 1024:
            raise ConversationError("project conversation index is missing or unsafe")
        value = load_strict_yaml(index.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError, yaml.YAMLError) as exc:
        raise ConversationError("cannot read project conversation index") from exc
    handoffs = value.get("handoffs") if isinstance(value, dict) else None
    entry = handoffs.get(role) if isinstance(handoffs, dict) else None
    if not isinstance(entry, dict):
        raise ConversationError(f"project handoff is not configured: {role}")
    if (set(entry) != {"kind", "path", "protocol"} or entry.get("kind") != "local-script"
            or type(entry.get("protocol")) is not int or entry["protocol"] != 1
            or not isinstance(entry.get("path"), str) or not SCRIPT.fullmatch(entry["path"])):
        raise ConversationError(f"invalid project handoff: {role}")
    root = coordinator.resolve(strict=True)
    scripts = root / ".ai-evo-prj/scripts"
    candidate = scripts / Path(entry["path"]).name
    try:
        if (scripts.is_symlink() or candidate.is_symlink() or not candidate.is_file()
                or not stat.S_ISREG(candidate.stat().st_mode) or not os.access(candidate, os.X_OK)
                or candidate.resolve(strict=True).parent != scripts.resolve(strict=True)):
            raise ConversationError("unsafe plan validation script")
    except OSError as exc:
        raise ConversationError("plan validation script is unavailable") from exc
    return candidate


def plan_validation_script(project: Path, coordinator: Path) -> Path:
    return local_handoff_script(project, coordinator, "plan_validation")


def report_plan(project: Path, coordinator: Path, issue: int) -> dict[str, Any]:
    """Read the plan report directly from the project helper, without an AI turn."""
    script = local_handoff_script(project, coordinator, "implementation_plan")
    value = _call(script, coordinator, ["--issue", str(issue), "--local-only"], max_output=512 * 1024)
    validation = value.get("validation")
    implementation = value.get("implementation")
    if (value.get("schema_version") != 1 or type(value.get("issue")) is not int
            or value["issue"] != issue or type(value.get("attempt")) is not int
            or value["attempt"] < 1 or not isinstance(value.get("markdown"), str)
            or not isinstance(validation, dict) or not isinstance(validation.get("status"), str)
            or not isinstance(validation.get("message"), str)
            or (implementation is not None and (not isinstance(implementation, dict)
                or set(implementation) != {"worktree", "branch"}
                or any(not isinstance(implementation[key], str) for key in ("worktree", "branch"))))):
        raise ConversationError("plan report helper returned an invalid schema")
    return value


def revision_choices(project: Path, coordinator: Path, issue: int) -> dict[str, list[str]]:
    script = local_handoff_script(project, coordinator, "plan_revision_choices")
    value = _call(script, coordinator, ["choices", "--issue", str(issue)], max_output=512 * 1024)
    choices = value.get("choices")
    if (value.get("issue") != issue or not isinstance(choices, dict)
            or set(choices) != {"context", "execution_mode", "workspace_mode", "base_branch"}
            or any(not isinstance(options, list) or not options or len(options) > 10000
                   or any(not isinstance(item, str) or not item or len(item) > 256 for item in options)
                   for options in choices.values())):
        raise ConversationError("plan revision choices have an invalid schema")
    return choices


def revision_current(report: dict[str, Any]) -> dict[str, str]:
    """Extract the four metadata values displayed in the canonical plan report."""
    markdown = report.get("markdown", "")
    labels = {"context": "Context", "execution_mode": "Modalità",
              "workspace_mode": "Modalità workspace", "base_branch": "Branch base"}
    current = {}
    for key, label in labels.items():
        match = re.search(rf"^- {re.escape(label)}: `([^`\n]+)`$", markdown, re.MULTILINE)
        if match:
            current[key] = match.group(1)
    for key in ("workspace_mode", "base_branch"):
        current.setdefault(key, "da definire")
    return current


def _call(script: Path, coordinator: Path, arguments: list[str], *, max_output: int = 64 * 1024) -> dict[str, Any]:
    try:
        result = subprocess.run([str(script), *arguments], cwd=coordinator, capture_output=True,
                                text=True, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ConversationError("local handoff helper could not run") from exc
    if result.returncode:
        raise ConversationError("local handoff helper failed: " + (result.stderr.strip()[:500] or "unknown error"))
    if len(result.stdout) > max_output:
        raise ConversationError("local handoff helper returned too much data")
    try:
        value = json.loads(result.stdout)
    except ValueError as exc:
        raise ConversationError("local handoff helper returned invalid JSON") from exc
    if not isinstance(value, dict):
        raise ConversationError("local handoff helper returned invalid data")
    return value


def _inspection(value: dict[str, Any], issue: int) -> dict[str, Any]:
    validation = value.get("validation")
    if (set(value) != {"schema_version", "issue", "attempt", "plan_sha256", "analysis_sha256",
                       "breakdown_sha256", "validation"}
            or type(value.get("schema_version")) is not int or value["schema_version"] != 1
            or type(value.get("issue")) is not int or value["issue"] != issue
            or type(value.get("attempt")) is not int or value["attempt"] < 1
            or any(not isinstance(value.get(key), str) or not SHA.fullmatch(value[key])
                   for key in ("plan_sha256", "analysis_sha256", "breakdown_sha256"))
            or not isinstance(validation, dict) or set(validation) != {"status", "message"}
            or validation.get("status") not in {"required", "approved", "stale", "invalid"}
            or not isinstance(validation.get("message"), str)):
        raise ConversationError("plan validation inspection has an invalid schema")
    return value


def validate_plan(project: Path, coordinator: Path, issue: int, digest: str, actor: str) -> dict[str, Any]:
    if not SHA.fullmatch(digest) or not actor or len(actor) > 160:
        raise ConversationError("invalid plan digest or developer identity")
    script = plan_validation_script(project, coordinator)
    before = _inspection(_call(script, coordinator, ["inspect", "--issue", str(issue)]), issue)
    if before["plan_sha256"] != digest:
        raise ConversationError("plan digest does not match the current canonical plan")
    status = before["validation"]["status"]
    if status not in {"required", "approved"}:
        raise ConversationError(f"plan validation is {status}: {before['validation']['message']}")
    if status == "required":
        receipt = _call(script, coordinator, ["approve", "--issue", str(issue),
                                              "--attempt", str(before["attempt"]),
                                              "--plan-sha256", digest, "--actor", actor])
        expected = {key: before[key] for key in ("issue", "attempt", "plan_sha256",
                                                  "analysis_sha256", "breakdown_sha256")}
        if (receipt.get("schema_version") != 1 or receipt.get("status") != "approved"
                or any(receipt.get(key) != value for key, value in expected.items())
                or receipt.get("actor") != actor or not isinstance(receipt.get("approved_at"), str)):
            raise ConversationError("plan validation receipt does not match the authenticated decision")
    after = _inspection(_call(script, coordinator, ["inspect", "--issue", str(issue)]), issue)
    if (after["validation"]["status"] != "approved"
            or any(after[key] != before[key] for key in ("issue", "attempt", "plan_sha256",
                                                        "analysis_sha256", "breakdown_sha256"))):
        raise ConversationError("plan validation changed during verification")
    return {"issue": issue, "attempt": before["attempt"], "plan_sha256": digest,
            "already_approved": status == "approved"}
