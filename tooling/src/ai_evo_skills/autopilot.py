"""Issue-scoped, revocable authorization for catalog workflows.

Consumers must call ``require_operation`` immediately before a remote effect.
The status printed by the CLI or embedded in an earlier plan is informational.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import subprocess
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .activity import worklog_root
from .worklog_paths import locate_issue_worklog


# Only the recipe-04 initial push has a documented bounded helper so far.
# Extend this set only while wiring an operation-specific guard at its effect site.
OPERATIONS = frozenset({"push_branch"})
KNOWN_OPERATIONS = OPERATIONS | frozenset({
    "issue_update", "issue_label", "issue_create_child", "issue_link_child",
    "push_stack", "pr_submit", "pr_draft", "pr_create", "pr_update",
    "issue_comment", "issue_close", "push_atomic_stack",
})
ATTEMPT_RE = re.compile(r"attempt-(0*[1-9][0-9]*)")
OID_RE = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")


class AutopilotDenied(ValueError):
    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


def _identity(start: Path) -> str:
    result = subprocess.run(["git", "config", "--get", "remote.origin.url"], cwd=start,
                            text=True, capture_output=True, check=False)
    if result.returncode == 0 and result.stdout.strip():
        return "origin-sha256:" + hashlib.sha256(result.stdout.strip().encode("utf-8")).hexdigest()
    result = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
                            cwd=start, text=True, capture_output=True, check=False)
    if result.returncode:
        raise ValueError("cannot identify repository")
    return "git-common-sha256:" + hashlib.sha256(
        str(Path(result.stdout.strip()).resolve()).encode("utf-8")
    ).hexdigest()


def _issue_dir(start: Path, issue: int, *, create: bool = False) -> Path:
    if isinstance(issue, bool) or not isinstance(issue, int) or issue < 1:
        raise ValueError("issue must be positive")
    root = worklog_root(start).resolve(strict=True)
    existing = locate_issue_worklog(root, issue)
    if existing is not None and not existing.active:
        raise AutopilotDenied("archived_issue")
    path = existing.path if existing is not None else root / f"issue-{issue}"
    if path.is_symlink():
        raise ValueError("issue directory must not be a symlink")
    if create:
        path.mkdir(exist_ok=True)
    return path


@contextmanager
def _locked_root(start: Path):
    root = worklog_root(start).resolve(strict=True)
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield root
    finally:
        os.close(fd)


def _write(path: Path, record: dict) -> None:
    fd, temporary = tempfile.mkstemp(prefix=".autopilot-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(record, stream, sort_keys=True, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        dir_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _pending_dir(start: Path, session: str) -> Path:
    if not re.fullmatch(r"issue-pending(?:-(?:[2-9]|[1-9][0-9]+))?", session):
        raise ValueError("invalid pending session")
    root = worklog_root(start).resolve(strict=True)
    path = root / session
    if path.is_symlink():
        raise ValueError("pending session must not be a symlink")
    path.mkdir(exist_ok=True)
    return path


def _attempt(path: Path) -> str:
    numbers = []
    if not path.exists():
        return "attempt-01"
    for child in path.iterdir():
        if child.is_dir() and not child.is_symlink() and ATTEMPT_RE.fullmatch(child.name):
            numbers.append(int(ATTEMPT_RE.fullmatch(child.name).group(1)))
    events = path / "activity" / "events.jsonl"
    if events.exists():
        for line in events.read_text(encoding="utf-8").splitlines():
            session = json.loads(line).get("session", "")
            match = re.search(r"(?:^|/)attempt-(0*[1-9][0-9]*)(?:/|$)", session)
            if match:
                numbers.append(int(match.group(1)))
    return f"attempt-{max(numbers, default=1):02d}"


def _read(path: Path) -> dict | None:
    if not path.exists():
        return None
    if path.is_symlink() or not path.is_file():
        raise ValueError("autopilot state must be a regular file")
    record = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(record, dict) or record.get("schema_version") != 1:
        raise ValueError("invalid autopilot state")
    return record


def status(start: Path, issue: int) -> dict:
    directory = _issue_dir(start, issue)
    current_attempt = _attempt(directory)
    record = _read(directory / "autopilot.json")
    if record is None:
        return {"schema_version": 1, "issue": issue, "attempt": current_attempt,
                "enabled": False, "reason": "not_enabled"}
    if record.get("repository") != _identity(start) or record.get("issue") != issue:
        raise ValueError("autopilot state belongs to another repository or issue")
    if record.get("attempt") != current_attempt:
        return {**record, "enabled": False, "reason": "stale_attempt"}
    return {**record, "enabled": record.get("state") == "enabled",
            "reason": record.get("state")}


def set_enabled(start: Path, issue: int, enabled: bool, source: str = "cli") -> dict:
    if source not in {"cli", "recipe-00", "recipe-01"}:
        raise ValueError("invalid autopilot source")
    with _locked_root(start):
        directory = _issue_dir(start, issue, create=True)
        old = _read(directory / "autopilot.json")
        attempt = _attempt(directory)
        identity = _identity(start)
        if old and (old.get("repository") != identity or old.get("issue") != issue):
            raise ValueError("autopilot state belongs to another repository or issue")
        if old and old.get("attempt") != attempt:
            # A new worklog attempt starts with no inherited authorization.
            # An explicit CLI or recipe decision may create its own record.
            old = None
        if old and old.get("state") == "completed":
            raise AutopilotDenied("completed_attempt")
        state = "enabled" if enabled else "disabled"
        if old and old.get("state") == state:
            return status(start, issue)
        record = {"schema_version": 1, "repository": identity, "issue": issue,
                  "attempt": attempt, "state": state, "operations": sorted(OPERATIONS),
                  "source": source, "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        _write(directory / "autopilot.json", record)
        return {**record, "enabled": enabled, "reason": state}


def set_pending_decision(start: Path, session: str, answer: str) -> dict:
    """Record only a literal yes/no answer from recipe 00."""
    if answer not in {"yes", "no"}:
        raise ValueError("autopilot decision must be literally yes or no")
    with _locked_root(start):
        directory = _pending_dir(start, session)
        existing = _read(directory / "autopilot.json")
        identity = _identity(start)
        if existing and existing.get("repository") != identity:
            raise ValueError("pending decision belongs to another repository")
        state = "enabled" if answer == "yes" else "disabled"
        if existing and existing.get("state") == state:
            return existing
        if existing and existing.get("promoted_issue") is not None:
            raise AutopilotDenied("pending_already_promoted")
        record = {"schema_version": 1, "repository": identity, "pending_session": session,
                  "state": state, "operations": sorted(OPERATIONS), "source": "recipe-00",
                  "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        _write(directory / "autopilot.json", record)
        return record


def promote_pending(start: Path, session: str, issue: int) -> dict:
    """Bind the pending decision to the created issue exactly once."""
    with _locked_root(start):
        pending = _pending_dir(start, session)
        previous = _read(pending / "autopilot.json")
        if previous is None:
            raise AutopilotDenied("pending_decision_missing")
        identity = _identity(start)
        if previous.get("repository") != identity:
            raise ValueError("pending decision belongs to another repository")
        if previous.get("promoted_issue") is not None:
            if previous["promoted_issue"] != issue:
                raise AutopilotDenied("pending_already_promoted")
            return status(start, issue)
        target = _issue_dir(start, issue, create=True)
        attempt = _attempt(target)
        target_record = _read(target / "autopilot.json")
        if target_record is not None:
            if (target_record.get("repository") == identity and target_record.get("issue") == issue
                    and target_record.get("pending_session") == session):
                _write(pending / "autopilot.json", {**previous, "promoted_issue": issue})
                return status(start, issue)
            raise AutopilotDenied("issue_state_already_exists")
        record = {"schema_version": 1, "repository": identity, "issue": issue,
                  "attempt": attempt, "state": previous["state"],
                  "operations": sorted(OPERATIONS), "source": "recipe-00",
                  "pending_session": session, "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        _write(target / "autopilot.json", record)
        _write(pending / "autopilot.json", {**previous, "promoted_issue": issue})
        return {**record, "enabled": record["state"] == "enabled", "reason": record["state"]}


def complete_attempt(start: Path, issue: int) -> dict:
    """Close the delegation when the issue workflow finishes or is archived."""
    with _locked_root(start):
        directory = _issue_dir(start, issue)
        record = _read(directory / "autopilot.json")
        if record is None:
            raise AutopilotDenied("not_enabled")
        if record.get("repository") != _identity(start) or record.get("issue") != issue:
            raise ValueError("autopilot state belongs to another repository or issue")
        if record.get("attempt") != _attempt(directory):
            raise AutopilotDenied("stale_attempt")
        if record["state"] != "completed":
            record = {**record, "state": "completed",
                      "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
            _write(directory / "autopilot.json", record)
        return {**record, "enabled": False, "reason": "completed"}


def _validate_scope(scope: dict, issue: int, operation: str) -> None:
    """Validate helper claims, not the truth of remote Git or GitHub state."""
    if (not isinstance(scope, dict) or set(scope) != {
        "schema_version", "issue", "attempt", "operation", "target_issue",
        "target_kind", "target_id", "git", "resource_version",
    } or type(scope["schema_version"]) is not int or scope["schema_version"] != 1
            or type(scope["issue"]) is not int or scope["issue"] != issue
            or scope["operation"] != operation):
        raise AutopilotDenied("invalid_scope")
    if type(scope["target_issue"]) is not int or scope["target_issue"] != issue:
        raise AutopilotDenied("target_mismatch")
    if not isinstance(scope["target_id"], str) or not scope["target_id"] or len(scope["target_id"]) > 256:
        raise AutopilotDenied("invalid_scope")
    if (not isinstance(scope["attempt"], str) or not ATTEMPT_RE.fullmatch(scope["attempt"])
            or not isinstance(scope["target_kind"], str)
            or scope["target_kind"] not in {"issue", "pull_request", "branch", "stack"}):
        raise AutopilotDenied("invalid_scope")
    if operation == "push_branch":
        git = scope["git"]
        if (scope["target_kind"] != "branch" or scope["resource_version"] != "not_applicable"
                or not isinstance(git, dict) or set(git) != {
                    "branch", "remote", "ref", "local_oid", "expected_remote_oid"
                } or any(not isinstance(git[key], str) or not git[key]
                         for key in git) or not OID_RE.fullmatch(git["local_oid"])
                or git["expected_remote_oid"] != "absent"
                or git["ref"] != f"refs/heads/{git['branch']}"
                or scope["target_id"] != git["branch"]):
            raise AutopilotDenied("invalid_scope")
    elif (scope["git"] != "not_applicable" or not isinstance(scope["resource_version"], str)
          or not scope["resource_version"]):
        raise AutopilotDenied("invalid_scope")


def phase_status(start: Path, issue: int, attempt: str) -> dict:
    """Fresh coordinator gate; catalog resolver still selects the next recipe."""
    try:
        current = status(start, issue)
    except AutopilotDenied as exc:
        return {"schema_version": 1, "issue": issue, "attempt": attempt,
                "ready": False, "reason": exc.reason}
    reason = (current["reason"] if not current["enabled"] else
              "attempt_mismatch" if current["attempt"] != attempt else "ready")
    return {"schema_version": 1, "issue": issue, "attempt": attempt,
            "ready": reason == "ready", "reason": reason}


def require_operation(start: Path, issue: int, attempt: str, operation: str,
                      target_issue: int, scope: dict | None = None) -> dict:
    """Fail closed; remote helpers call this just before their effect."""
    if operation not in KNOWN_OPERATIONS:
        raise AutopilotDenied("operation_not_allowed")
    if operation not in OPERATIONS:
        raise AutopilotDenied("operation_not_enabled")
    record = status(start, issue)
    if not record["enabled"]:
        raise AutopilotDenied(record["reason"])
    if attempt != record["attempt"]:
        raise AutopilotDenied("attempt_mismatch")
    if target_issue != issue:
        raise AutopilotDenied("target_mismatch")
    if scope is not None:
        _validate_scope(scope, issue, operation)
        if scope["attempt"] != attempt:
            raise AutopilotDenied("attempt_mismatch")
    if operation not in record["operations"]:
        raise AutopilotDenied("operation_not_allowed")
    return record
