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
    if role not in {"plan_validation", "implementation_plan", "plan_revision_choices",
                    "plan_revision_preflight", "plan_revision_base", "plan_revision_apply",
                    "plan_content_preflight", "wip_adoption", "recipe_journal_recovery", "sync_base",
                    "investigation_resolution", "implementation_recovery", "workflow_actions"}:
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


def inspect_plan_validation(project: Path, coordinator: Path, issue: int) -> dict[str, Any]:
    """Inspect the current canonical plan without approving or changing it."""
    script = plan_validation_script(project, coordinator)
    return _inspection(_call(script, coordinator, ["inspect", "--issue", str(issue)]), issue)


def report_plan(project: Path, coordinator: Path, issue: int) -> dict[str, Any]:
    """Read the plan report directly from the project helper, without an AI turn."""
    script = local_handoff_script(project, coordinator, "implementation_plan")
    value = _call(script, coordinator, ["--issue", str(issue), "--local-only"], max_output=512 * 1024)
    validation = value.get("validation")
    implementation = value.get("implementation")
    plan = value.get("plan")
    version = value.get("schema_version")
    if (version not in (1, 2) or type(value.get("issue")) is not int
            or value["issue"] != issue or type(value.get("attempt")) is not int
            or value["attempt"] < 1 or not isinstance(value.get("markdown"), str)
            or not isinstance(validation, dict) or not isinstance(validation.get("status"), str)
            or not isinstance(validation.get("message"), str)
            or (implementation is not None and (not isinstance(implementation, dict)
                or not {"worktree", "branch"} <= set(implementation)
                or set(implementation) - {"worktree", "branch", "parent_branch", "base_oid"}
                or any(not isinstance(implementation[key], str)
                       for key in implementation)
                or ("base_oid" in implementation and
                    re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", implementation["base_oid"]) is None)))
            or (plan is not None and (not _valid_structured_plan(plan)
                or any(key in plan and plan[key] != value[key]
                       for key in ("issue", "attempt", "markdown_sha256") if key in value)))
            or (version == 2 and (plan is None) != (value.get("plan_json_sha256") is None))
            or (version == 2 and plan is not None and any(
                not isinstance(value.get(key), str) or not SHA.fullmatch(value[key])
                for key in ("markdown_sha256", "plan_json_sha256")))):
        raise ConversationError("plan report helper returned an invalid schema")
    return value


def investigation_resolution(project: Path, coordinator: Path, issue: int,
                             snapshot_id: str | None = None) -> dict[str, Any]:
    """Use a project-owned script for a verified resolution; never execute AI prose."""
    script = local_handoff_script(project, coordinator, "investigation_resolution")
    args = ["inspect" if snapshot_id is None else "apply", "--issue", str(issue)]
    if snapshot_id is not None:
        if not SHA.fullmatch(snapshot_id):
            raise ConversationError("invalid investigation resolution snapshot")
        args += ["--snapshot-id", snapshot_id]
    result = _call(script, coordinator, args, max_output=256 * 1024)
    status = result.get("status")
    if (result.get("schema_version") != 1 or result.get("issue") != issue
            or status not in ({"ready", "unavailable"} if snapshot_id is None else {"applied"})):
        raise ConversationError("investigation resolution returned an invalid schema")
    if status == "ready" and (
            type(result.get("attempt")) is not int or result["attempt"] < 1
            or not isinstance(result.get("summary"), str) or not 1 <= len(result["summary"]) <= 2000
            or not isinstance(result.get("base_branch"), str)
            or not 1 <= len(result["base_branch"]) <= 256
            or not isinstance(result.get("base_oid"), str)
            or re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", result["base_oid"]) is None
            or any(not isinstance(result.get(key), str) or not SHA.fullmatch(result[key])
                   for key in ("snapshot_id",))
            or not isinstance(result.get("changes"), list) or not 1 <= len(result["changes"]) <= 8
            or any(not isinstance(item, dict) or set(item) != {"field", "old", "new"}
                   or item["field"] not in {"risks", "implementation_proposal"}
                   or not isinstance(item["old"], str) or not 1 <= len(item["old"]) <= 8000
                   or not isinstance(item["new"], str) or not 1 <= len(item["new"]) <= 8000
                   for item in result["changes"])):
        raise ConversationError("investigation resolution preview is invalid")
    if status == "unavailable" and (
            not isinstance(result.get("reason"), str) or not 1 <= len(result["reason"]) <= 2000):
        raise ConversationError("investigation resolution unavailability is invalid")
    if status == "applied" and (
            type(result.get("attempt")) is not int or result["attempt"] < 1
            or any(not isinstance(result.get(key), str) or not SHA.fullmatch(result[key])
                   for key in ("plan_sha256", "plan_json_sha256"))
            or result.get("next_command") != "!plan-info"):
        raise ConversationError("investigation resolution receipt is invalid")
    return result


def _valid_structured_plan(value: Any) -> bool:
    required = {"title", "mode", "context", "execution_mode", "workspace_mode", "base_branch",
                "worktree", "branch", "parent_branch", "work_items", "tests", "decisions", "risks",
                "open_questions"}
    if not isinstance(value, dict) or not required <= set(value) or value.get("mode") not in {"single", "stacked", "epic"}:
        return False
    if ("schema_version" in value and value["schema_version"] != 1) or any(
            key in value and (type(value[key]) is not int or value[key] < 1)
            for key in ("issue", "attempt")):
        return False
    if any(key in value and (not isinstance(value[key], str) or not SHA.fullmatch(value[key]))
           for key in ("plan_sha256", "markdown_sha256", "analysis_sha256", "breakdown_sha256")):
        return False
    scalar = ("title", "context", "execution_mode", "workspace_mode", "base_branch", "worktree",
              "branch", "parent_branch")
    return (all(isinstance(value[key], str) and value[key] for key in scalar)
            and isinstance(value["work_items"], list)
            and all(isinstance(item, dict) for item in value["work_items"])
            and all(isinstance(value[key], list) and all(isinstance(item, str) for item in value[key])
                    for key in ("tests", "decisions", "risks", "open_questions")))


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


def preflight_plan_content(project: Path, coordinator: Path, issue: int,
                           markdown_digest: str = "", plan_json_digest: str = "") -> dict[str, Any] | None:
    """Ask a project-owned helper whether the current plan content can be approved."""
    try:
        script = local_handoff_script(project, coordinator, "plan_content_preflight")
    except ConversationError as exc:
        if str(exc) == "project handoff is not configured: plan_content_preflight":
            return None
        raise
    if not markdown_digest or not plan_json_digest:
        report = report_plan(project, coordinator, issue)
        markdown_digest = report.get("markdown_sha256", "")
        plan_json_digest = report.get("plan_json_sha256", "")
    if not SHA.fullmatch(markdown_digest) or not SHA.fullmatch(plan_json_digest):
        raise ConversationError("invalid plan content preflight request")
    result = _call(script, coordinator, ["check", "--issue", str(issue),
                                        "--expected-sha256", markdown_digest,
                                        "--plan-json-sha256", plan_json_digest])
    status = result.get("status")
    if (result.get("issue") != issue or status not in {"ready", "clarification-required"}
            or status == "ready" and (
                result.get("markdown_sha256") != markdown_digest
                or result.get("plan_json_sha256") != plan_json_digest)
            or status == "clarification-required" and (
                not isinstance(result.get("reason"), str) or not result["reason"]
                or not isinstance(result.get("response"), str) or not result["response"])):
        raise ConversationError("plan content preflight returned an invalid schema")
    return result


def preflight_plan_revision(project: Path, coordinator: Path, issue: int, digest: str,
                            selections: dict[str, str]) -> dict[str, Any] | None:
    """Check project-specific revision blockers before starting a mutating recipe."""
    try:
        script = local_handoff_script(project, coordinator, "plan_revision_preflight")
    except ConversationError as exc:
        if str(exc) == "project handoff is not configured: plan_revision_preflight":
            return None
        raise
    if not SHA.fullmatch(digest) or set(selections) - {
            "context", "execution_mode", "workspace_mode", "base_branch"}:
        raise ConversationError("invalid plan revision preflight request")
    args = ["check", "--issue", str(issue), "--expected-sha256", digest]
    for key, value in selections.items():
        if not isinstance(value, str) or not value or len(value) > 256:
            raise ConversationError("invalid plan revision preflight value")
        args.extend(("--" + key.replace("_", "-"), value))
    result = _call(script, coordinator, args)
    if result.get("issue") != issue or result.get("status") not in {"ready", "clarification-required"}:
        raise ConversationError("plan revision preflight has an invalid schema")
    if result["status"] == "clarification-required" and (
            not isinstance(result.get("reason"), str) or not result["reason"]
            or not isinstance(result.get("response"), str) or not result["response"]):
        raise ConversationError("plan revision preflight clarification has an invalid schema")
    return result


def prepare_plan_revision_base(project: Path, coordinator: Path, issue: int, digest: str,
                               base_branch: str) -> dict[str, Any]:
    """Let the project verify and record an explicitly selected base before plan confirmation."""
    script = local_handoff_script(project, coordinator, "plan_revision_base")
    if not SHA.fullmatch(digest) or not isinstance(base_branch, str) or not base_branch or len(base_branch) > 256:
        raise ConversationError("invalid plan revision base request")
    result = _call(script, coordinator, ["prepare", "--issue", str(issue),
                                         "--expected-sha256", digest, "--base-branch", base_branch])
    if (result.get("issue") != issue or result.get("status") not in {"ready", "clarification-required"}
            or result["status"] == "ready" and (
                result.get("base_branch") != base_branch
                or not isinstance(result.get("base_oid"), str)
                or not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", result["base_oid"]))
            or result["status"] == "clarification-required" and (
                not isinstance(result.get("reason"), str) or not result["reason"]
                or not isinstance(result.get("response"), str) or not result["response"])):
        raise ConversationError("plan revision base helper returned an invalid schema")
    return result


def apply_plan_revision(project: Path, coordinator: Path, issue: int, digest: str,
                        selections: dict[str, str]) -> dict[str, Any] | None:
    """Apply a project revision through a deterministic handoff when configured."""
    try:
        script = local_handoff_script(project, coordinator, "plan_revision_apply")
    except ConversationError as exc:
        if str(exc) == "project handoff is not configured: plan_revision_apply":
            return None
        raise
    if not SHA.fullmatch(digest) or not selections or set(selections) - {
            "context", "execution_mode", "workspace_mode", "base_branch"}:
        raise ConversationError("invalid plan revision application request")
    args = ["apply", "--issue", str(issue), "--expected-sha256", digest]
    for key, value in selections.items():
        if not isinstance(value, str) or not value or len(value) > 256:
            raise ConversationError("invalid plan revision application value")
        args.extend(("--" + key.replace("_", "-"), value))
    result = _call(script, coordinator, args)
    status = result.get("status")
    if result.get("issue") != issue or status not in {"applied", "delegate", "clarification-required"}:
        raise ConversationError("plan revision application returned an invalid schema")
    if status == "applied":
        receipt = result.get("receipt")
        if (not isinstance(receipt, dict) or receipt.get("issue") != issue
                or receipt.get("previous_sha256") != digest
                or any(not isinstance(receipt.get(key), str) or not SHA.fullmatch(receipt[key])
                       for key in ("markdown_sha256", "plan_json_sha256"))
                or not isinstance(receipt.get("metadata"), dict)
                or any(receipt["metadata"].get(key) != value for key, value in selections.items())):
            raise ConversationError("plan revision application receipt is invalid")
    elif status == "clarification-required" and (
            not isinstance(result.get("reason"), str) or not result["reason"]
            or not isinstance(result.get("response"), str) or not result["response"]):
        raise ConversationError("plan revision application clarification is invalid")
    return result


def revision_current(report: dict[str, Any]) -> dict[str, str]:
    """Read planning metadata from the canonical technical plan, never its Markdown view."""
    plan = report.get("plan")
    current: dict[str, str] = {}
    if isinstance(plan, dict):
        for key in ("context", "execution_mode", "workspace_mode", "base_branch"):
            value = plan.get(key)
            if isinstance(value, str) and value:
                current[key] = value
    for key in ("workspace_mode", "base_branch"):
        current.setdefault(key, "da definire")
    return current


def _call(script: Path, coordinator: Path, arguments: list[str], *, max_output: int = 64 * 1024, timeout: int = 30) -> dict[str, Any]:
    try:
        result = subprocess.run([str(script), *arguments], cwd=coordinator, capture_output=True,
                                text=True, timeout=timeout, check=False)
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
    if value.get("schema_version") == 2:
        required = {"schema_version", "issue", "attempt", "markdown_sha256", "plan_json_sha256",
                    "analysis_sha256", "breakdown_sha256", "validation"}
        if (not required <= set(value) or set(value) - required - {"plan_sha256"}
                or type(value.get("issue")) is not int or value["issue"] != issue
                or type(value.get("attempt")) is not int or value["attempt"] < 1
                or any(not isinstance(value.get(key), str) or not SHA.fullmatch(value[key])
                       for key in ("markdown_sha256", "plan_json_sha256", "analysis_sha256", "breakdown_sha256"))
                or ("plan_sha256" in value and value["plan_sha256"] != value["markdown_sha256"])
                or not isinstance(validation, dict) or set(validation) != {"status", "message"}
                or validation.get("status") not in {"required", "approved", "stale", "invalid"}
                or not isinstance(validation.get("message"), str)):
            raise ConversationError("plan validation inspection has an invalid schema")
        return value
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
    digest_key = "plan_json_sha256" if before["schema_version"] == 2 else "plan_sha256"
    if before[digest_key] != digest:
        raise ConversationError("plan digest does not match the current canonical plan")
    status = before["validation"]["status"]
    replace_approved_v2 = status == "stale" and before["schema_version"] == 2
    if status not in {"required", "approved"} and not replace_approved_v2:
        raise ConversationError(f"plan validation is {status}: {before['validation']['message']}")
    if status == "required" or replace_approved_v2:
        receipt = _call(script, coordinator, ["approve", "--issue", str(issue),
                                              "--attempt", str(before["attempt"]),
                                              "--plan-json-sha256" if before["schema_version"] == 2 else "--plan-sha256",
                                              digest, "--actor", actor])
        keys = (("issue", "attempt", "plan_json_sha256", "markdown_sha256", "analysis_sha256", "breakdown_sha256")
                if before["schema_version"] == 2 else
                ("issue", "attempt", "plan_sha256", "analysis_sha256", "breakdown_sha256"))
        expected = {key: before[key] for key in keys}
        if (receipt.get("schema_version") != before["schema_version"] or receipt.get("status") != "approved"
                or (before["schema_version"] == 2 and
                    (not isinstance(receipt.get("plan_json_path"), str) or not receipt["plan_json_path"]))
                or any(receipt.get(key) != value for key, value in expected.items())
                or receipt.get("actor") != actor or not isinstance(receipt.get("approved_at"), str)):
            raise ConversationError("plan validation receipt does not match the authenticated decision")
    after = _inspection(_call(script, coordinator, ["inspect", "--issue", str(issue)]), issue)
    if (after["validation"]["status"] != "approved"
            or any(after[key] != before[key] for key in keys)):
        raise ConversationError("plan validation changed during verification")
    return {"issue": issue, "attempt": before["attempt"], "plan_sha256": digest,
            "already_approved": status == "approved"}


def sync_plan_base(project: Path, coordinator: Path, request: dict) -> dict:
    from jsonschema import validate, ValidationError
    script = local_handoff_script(project, coordinator, 'sync_base')
    value = _call(script, coordinator, ['sync', json.dumps(request)], timeout=120)
    schema = json.loads(Path(__file__).with_name('base-sync-result.schema.json').read_text())
    try:
        validate(value, schema)
    except ValidationError as exc:
        raise ConversationError('invalid base sync response') from exc
    if any(value[key] != request[key] for key in ('issue','attempt','base_branch')):
        raise ConversationError('base sync response coordinates differ')
    if (value['status']=='unchanged' and value['current_oid']!=value['previous_oid']
            or value['status']=='updated' and value['current_oid']==value['previous_oid']):
        raise ConversationError('base sync response has inconsistent OIDs')
    return value
