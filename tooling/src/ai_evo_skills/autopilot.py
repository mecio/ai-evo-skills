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
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .activity import worklog_root
from .conversation_identity import read_issue_assignees
from .worklog_paths import discover_issue_worklogs, locate_issue_worklog


# These effects have dedicated catalog helpers and a single-use effect gate.
OPERATIONS = frozenset({
    "push_branch", "pr_create", "pr_update", "pr_draft",
    "issue_label", "issue_create_child", "issue_link_child",
})
KNOWN_OPERATIONS = OPERATIONS | frozenset({
    "issue_update",
    "push_stack", "pr_submit",
    "issue_comment", "issue_close", "push_atomic_stack",
})
ATTEMPT_RE = re.compile(r"attempt-(0*[1-9][0-9]*)")
OID_RE = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
DIGEST_RE = re.compile(r"[0-9a-f]{64}")
ITEM_RE = re.compile(r"S[1-9][0-9]*")
CHILD_OPERATIONS = frozenset({"push_branch", "pr_create", "pr_update", "pr_draft"})
GOALS = frozenset({"draft-pr", "branch-only"})
PR_OPERATIONS = frozenset({"pr_create", "pr_update", "pr_draft"})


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


def _pending_dir(start: Path, session: str, *, create: bool = True) -> Path:
    if not re.fullmatch(r"issue-pending(?:-(?:[2-9]|[1-9][0-9]+))?", session):
        raise ValueError("invalid pending session")
    root = worklog_root(start).resolve(strict=True)
    path = root / session
    if path.is_symlink():
        raise ValueError("pending session must not be a symlink")
    if create:
        path.mkdir(exist_ok=True)
    return path


def _remove_pending_record(path: Path) -> None:
    path.unlink()
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _promotion_receipt(identity: str, issue: int, session: str, decision_id: str) -> dict:
    return {"schema_version": 1, "repository": identity, "issue": issue,
            "pending_session": session, "decision_id": decision_id}


def _session_receipts(root: Path, identity: str, session: str) -> dict[int, dict]:
    receipts = {}
    for worklog in discover_issue_worklogs(root):
        receipt = _read(worklog.path / "autopilot-pending.json")
        if receipt is not None and receipt.get("pending_session") == session:
            if (receipt.get("repository") != identity or receipt.get("issue") != worklog.issue
                    or not isinstance(receipt.get("decision_id"), str)
                    or not re.fullmatch(r"[0-9a-f]{32}", receipt["decision_id"])):
                raise ValueError("promotion receipt belongs to another repository or issue")
            receipts[worklog.issue] = receipt
    return receipts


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
        derived = _read(directory / "autopilot-derived.json")
        if derived is not None:
            return {"goal": derived.get("goal"), **_derived_status(start, issue, directory, derived)}
        return {"schema_version": 1, "issue": issue, "attempt": current_attempt,
                "goal": None, "enabled": False, "reason": "not_enabled"}
    if record.get("repository") != _identity(start) or record.get("issue") != issue:
        raise ValueError("autopilot state belongs to another repository or issue")
    if record.get("attempt") != current_attempt:
        return {"schema_version": 1, "issue": issue, "attempt": current_attempt,
                "goal": None, "enabled": False, "reason": "stale_attempt"}
    if record.get("goal") not in GOALS | {None}:
        raise ValueError("invalid autopilot goal")
    return {**record, "enabled": record.get("state") == "enabled",
            "goal": record.get("goal"), "reason": record.get("state")}


def _relation_digest(path: Path) -> tuple[dict, str]:
    if path.is_symlink() or not path.is_file():
        raise AutopilotDenied("relation_missing")
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict) or value.get("schema_version") != 1:
        raise AutopilotDenied("invalid_relation")
    digest = hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                       separators=(",", ":")).encode("utf-8")).hexdigest()
    return value, digest


def _derived_status(start: Path, issue: int, directory: Path, grant: dict) -> dict:
    if grant.get("repository") != _identity(start) or grant.get("issue") != issue:
        raise ValueError("derived autopilot state belongs to another repository or issue")
    if grant.get("state") == "completed":
        return {**grant, "enabled": False, "reason": "completed"}
    if grant.get("attempt") != _attempt(directory):
        return {"schema_version": 1, "issue": issue, "attempt": _attempt(directory),
                "goal": None, "enabled": False, "reason": "stale_attempt"}
    parent = grant.get("parent_issue")
    if type(parent) is not int or parent < 1 or parent == issue:
        raise ValueError("invalid derived autopilot parent")
    try:
        parent_dir = _issue_dir(start, parent)
        parent_record = _read(parent_dir / "autopilot.json")
        relation, digest = _relation_digest(parent_dir / "issue-relations.json")
        child_relation, _ = _relation_digest(directory / "issue-relations.json")
        parent_metadata = read_issue_assignees(parent_dir, parent)
        child_metadata = read_issue_assignees(directory, issue, parent_metadata["repository"])
    except AutopilotDenied as exc:
        return {**grant, "enabled": False, "reason": exc.reason}
    except ValueError:
        return {**grant, "enabled": False, "reason": "metadata_mismatch"}
    if not parent_metadata.get("assignees") or not child_metadata.get("assignees"):
        return {**grant, "enabled": False, "reason": "missing_assignee"}
    if (parent_record is None or parent_record.get("repository") != _identity(start)
            or parent_record.get("issue") != parent or parent_record.get("state") != "enabled"
            or parent_record.get("decision_id") != grant.get("parent_decision_id")
            or parent_record.get("attempt") != grant.get("parent_attempt")
            or parent_record.get("attempt") != _attempt(parent_dir)):
        return {**grant, "enabled": False, "reason": "parent_disabled"}
    if digest != grant.get("relation_digest") or child_relation.get("parent") != {"issue": parent}:
        return {**grant, "enabled": False, "reason": "relation_changed"}
    if sum(child.get("id") == grant.get("item_id") and child.get("issue") == issue
           for child in relation.get("children", []) if isinstance(child, dict)) != 1:
        return {**grant, "enabled": False, "reason": "relation_changed"}
    if not set(grant.get("operations", [])) <= set(parent_record.get("operations", [])):
        return {**grant, "enabled": False, "reason": "parent_scope_changed"}
    if grant.get("goal") != parent_record.get("goal"):
        return {**grant, "enabled": False, "reason": "parent_goal_changed"}
    return {**grant, "enabled": True, "reason": "enabled"}


def derive_child(start: Path, parent: int, parent_attempt: str, child: int, child_attempt: str,
                 item_id: str, github_id: int, link_request_id: str,
                 link_resource_version: str, relation_digest: str) -> dict:
    """Grant a linked child only from a completed parent link effect and stable relation."""
    if (type(parent) is not int or parent < 1 or type(child) is not int or child < 1 or child == parent
            or not isinstance(parent_attempt, str) or not ATTEMPT_RE.fullmatch(parent_attempt)
            or not isinstance(child_attempt, str) or not ATTEMPT_RE.fullmatch(child_attempt)
            or not isinstance(item_id, str) or not ITEM_RE.fullmatch(item_id)
            or type(github_id) is not int or github_id < 1
            or not isinstance(link_request_id, str) or not re.fullmatch(r"(?:autopilot|[0-9a-f]{24})", link_request_id)
            or not isinstance(link_resource_version, str) or not DIGEST_RE.fullmatch(link_resource_version)
            or not isinstance(relation_digest, str) or not DIGEST_RE.fullmatch(relation_digest)):
        raise AutopilotDenied("invalid_child_grant")
    with _locked_root(start):
        parent_dir = _issue_dir(start, parent)
        child_dir = _issue_dir(start, child)
        parent_record = _read(parent_dir / "autopilot.json")
        if (parent_record is None or parent_record.get("state") != "enabled"
                or parent_record.get("repository") != _identity(start)
                or not isinstance(parent_record.get("decision_id"), str)
                or parent_record.get("attempt") != parent_attempt
                or _attempt(parent_dir) != parent_attempt
                or "issue_link_child" not in parent_record.get("operations", [])):
            raise AutopilotDenied("parent_not_enabled")
        if _attempt(child_dir) != child_attempt:
            raise AutopilotDenied("attempt_mismatch")
        parent_metadata = read_issue_assignees(parent_dir, parent)
        child_metadata = read_issue_assignees(child_dir, child, parent_metadata["repository"])
        if not parent_metadata.get("assignees") or not child_metadata.get("assignees"):
            raise AutopilotDenied("missing_assignee")
        relation, digest = _relation_digest(parent_dir / "issue-relations.json")
        child_relation, _ = _relation_digest(child_dir / "issue-relations.json")
        if (digest != relation_digest or relation.get("issue") != parent
                or child_relation.get("issue") != child or child_relation.get("parent") != {"issue": parent}
                or sum(entry.get("id") == item_id and entry.get("issue") == child
                       for entry in relation.get("children", []) if isinstance(entry, dict)) != 1):
            raise AutopilotDenied("relation_mismatch")
        history_path = parent_dir / "conversations" / "remote-effects-history.json"
        if history_path.is_symlink() or not history_path.is_file():
            raise AutopilotDenied("link_receipt_missing")
        history = json.loads(history_path.read_text(encoding="utf-8"))
        target = f"{parent_metadata['repository']}:issue/{parent}/sub_issue/{github_id}"
        if (not isinstance(history, dict) or history.get("schema_version") != 1
                or not isinstance(history.get("effects"), list)
                or sum(effect.get("status") == "completed" and effect.get("issue") == parent
                       and effect.get("attempt") == parent_attempt and effect.get("effect") == "issue_link_child"
                       and effect.get("target") == target and effect.get("resource_version") == link_resource_version
                       and effect.get("request_id") == link_request_id
                       for effect in history["effects"] if isinstance(effect, dict)) != 1):
            raise AutopilotDenied("link_receipt_mismatch")
        path = child_dir / "autopilot-derived.json"
        old = _read(path)
        if _read(child_dir / "autopilot.json") is not None:
            raise AutopilotDenied("child_has_direct_decision")
        operations = sorted(CHILD_OPERATIONS & set(parent_record.get("operations", [])))
        if not operations:
            raise AutopilotDenied("parent_scope_missing")
        record = {"schema_version": 1, "repository": _identity(start), "issue": child,
                  "attempt": child_attempt, "state": "enabled", "operations": operations,
                  "goal": parent_record.get("goal"),
                  "source": "derived-child", "parent_issue": parent, "parent_attempt": parent_attempt,
                  "parent_decision_id": parent_record["decision_id"],
                  "item_id": item_id, "github_id": github_id, "link_request_id": link_request_id,
                  "link_resource_version": link_resource_version, "relation_digest": relation_digest,
                  "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        if old is not None:
            if old.get("state") == "completed" or any(old.get(key) != record[key] for key in record if key != "updated_at"):
                raise AutopilotDenied("child_grant_conflict")
            return _derived_status(start, child, child_dir, old)
        _write(path, record)
        return _derived_status(start, child, child_dir, record)


def set_enabled(start: Path, issue: int, enabled: bool, source: str = "cli",
                goal: str | None = None, *, activate_pending: bool = False) -> dict:
    if source not in {"cli", "recipe-00", "recipe-01", "conversation"}:
        raise ValueError("invalid autopilot source")
    if enabled and goal not in GOALS and not (source == "conversation" and goal is None):
        raise AutopilotDenied("goal_required")
    if not enabled and goal is not None:
        raise AutopilotDenied("goal_not_applicable")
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
        if activate_pending:
            if source != "conversation" or not enabled or goal not in GOALS:
                raise ValueError("invalid pending activation")
            if not old or old.get("state") not in {"awaiting-goal", "enabled"}:
                return status(start, issue)
        if old and old.get("state") == "completed":
            raise AutopilotDenied("completed_attempt")
        if enabled and source == "conversation" and goal is None and old:
            goal = old.get("goal")
        if old and enabled and old.get("goal") in GOALS and old["goal"] != goal:
            raise AutopilotDenied("goal_conflict")
        if (old and enabled and old.get("goal") is None
                and old.get("source") != "conversation"):
            raise AutopilotDenied("legacy_goal_requires_migration")
        state = ("awaiting-goal" if goal is None else "enabled") if enabled else "disabled"
        if old and old.get("state") == state:
            return status(start, issue)
        record = {"schema_version": 1, "repository": identity, "issue": issue,
                  "attempt": attempt, "state": state, "operations": sorted(OPERATIONS),
                  "goal": goal if enabled else (old.get("goal") if old else None),
                  "source": source, "decision_id": uuid.uuid4().hex,
                  "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        _write(directory / "autopilot.json", record)
        return {**record, "enabled": state == "enabled", "reason": state}


def set_pending_decision(start: Path, session: str, answer: str,
                         goal: str | None = None) -> dict:
    """Record only a literal yes/no answer from recipe 00."""
    if answer not in {"yes", "no"}:
        raise ValueError("autopilot decision must be literally yes or no")
    if answer == "yes" and goal not in GOALS:
        raise AutopilotDenied("goal_required")
    if answer == "no" and goal is not None:
        raise AutopilotDenied("goal_not_applicable")
    with _locked_root(start):
        directory = _pending_dir(start, session)
        existing = _read(directory / "autopilot.json")
        identity = _identity(start)
        if existing and existing.get("repository") != identity:
            raise ValueError("pending decision belongs to another repository")
        state = "enabled" if answer == "yes" else "disabled"
        if existing and existing.get("promoted_issue") is not None:
            raise AutopilotDenied("pending_already_promoted")
        if existing and existing.get("goal") in GOALS and goal is not None and existing["goal"] != goal:
            raise AutopilotDenied("goal_conflict")
        if existing and existing.get("state") == state and state == "enabled" and existing.get("goal") is None:
            raise AutopilotDenied("legacy_goal_requires_migration")
        if existing and existing.get("state") == state:
            return existing
        record = {"schema_version": 1, "repository": identity, "pending_session": session,
                  "state": state, "goal": goal if goal is not None else (existing.get("goal") if existing else None),
                  "operations": sorted(OPERATIONS), "source": "recipe-00",
                  "decision_id": uuid.uuid4().hex,
                  "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        _write(directory / "autopilot.json", record)
        return record


def promote_pending(start: Path, session: str, issue: int) -> dict:
    """Bind the pending decision to the created issue exactly once."""
    with _locked_root(start) as root:
        pending = _pending_dir(start, session, create=False)
        pending_path = pending / "autopilot.json"
        previous = _read(pending_path)
        identity = _identity(start)
        if previous is not None and (previous.get("repository") != identity
                                     or previous.get("pending_session") != session):
            raise ValueError("pending decision belongs to another repository")
        receipts = _session_receipts(root, identity, session)
        if issue in receipts:
            if previous is not None and (previous.get("promoted_issue") == issue
                                         or previous.get("decision_id") == receipts[issue].get("decision_id")):
                if (previous.get("decision_id") is not None
                        and previous["decision_id"] != receipts[issue].get("decision_id")):
                    raise AutopilotDenied("pending_decision_mismatch")
                _remove_pending_record(pending_path)
            return status(start, issue)
        if previous is None:
            raise AutopilotDenied("pending_already_promoted" if receipts else "pending_decision_missing")
        if previous.get("promoted_issue") is not None:
            if previous["promoted_issue"] != issue:
                raise AutopilotDenied("pending_already_promoted")
        target = _issue_dir(start, issue, create=True)
        attempt = _attempt(target)
        target_record = _read(target / "autopilot.json")
        if target_record is not None:
            if (target_record.get("repository") == identity and target_record.get("issue") == issue
                    and target_record.get("attempt") == attempt
                    and target_record.get("pending_session") == session
                    and target_record.get("goal") == previous.get("goal")
                    and (target_record.get("state") == previous.get("state")
                         or previous.get("promoted_issue") == issue)
                    and (previous.get("decision_id") is None
                         or target_record.get("decision_id") == previous["decision_id"])):
                decision_id = target_record.get("decision_id") or uuid.uuid4().hex
                _write(target / "autopilot-pending.json",
                       _promotion_receipt(identity, issue, session, decision_id))
                _remove_pending_record(pending_path)
                return status(start, issue)
            raise AutopilotDenied("issue_state_already_exists")
        if previous.get("promoted_issue") is not None:
            raise AutopilotDenied("issue_state_missing")
        record = {"schema_version": 1, "repository": identity, "issue": issue,
                  "attempt": attempt, "state": previous["state"],
                  "goal": previous.get("goal"),
                  "operations": sorted(OPERATIONS), "source": "recipe-00",
                  "decision_id": previous.get("decision_id") or uuid.uuid4().hex,
                  "pending_session": session, "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        _write(target / "autopilot.json", record)
        _write(target / "autopilot-pending.json",
               _promotion_receipt(identity, issue, session, record["decision_id"]))
        _remove_pending_record(pending_path)
        return {**record, "enabled": record["state"] == "enabled", "reason": record["state"]}


def migrate_pending(start: Path) -> dict:
    """Clean only pending records with a provable completed promotion."""
    with _locked_root(start) as root:
        identity = _identity(start)
        cleaned, retained = [], []
        for pending in sorted(root.iterdir()):
            if not re.fullmatch(r"issue-pending(?:-(?:[2-9]|[1-9][0-9]+))?", pending.name):
                continue
            if pending.is_symlink() or not pending.is_dir():
                retained.append({"session": pending.name, "reason": "invalid_pending_directory"})
                continue
            record_path = pending / "autopilot.json"
            try:
                previous = _read(record_path)
            except (ValueError, OSError):
                retained.append({"session": pending.name, "reason": "invalid_pending_record"})
                continue
            if previous is None:
                continue
            issue = previous.get("promoted_issue")
            if (previous.get("repository") != identity or previous.get("pending_session") != pending.name
                    or type(issue) is not int or issue < 1):
                retained.append({"session": pending.name, "reason": "promotion_unproven"})
                continue
            worklog = locate_issue_worklog(root, issue)
            if worklog is None:
                retained.append({"session": pending.name, "reason": "issue_state_missing"})
                continue
            receipt_path = worklog.path / "autopilot-pending.json"
            try:
                receipt = _read(receipt_path)
            except (ValueError, OSError):
                retained.append({"session": pending.name, "reason": "invalid_receipt"})
                continue
            if receipt is None:
                try:
                    current = _read(worklog.path / "autopilot.json")
                except (ValueError, OSError):
                    retained.append({"session": pending.name, "reason": "invalid_issue_state"})
                    continue
                if (current is None or current.get("repository") != identity
                        or current.get("issue") != issue
                        or current.get("pending_session") != pending.name):
                    retained.append({"session": pending.name, "reason": "promotion_unproven"})
                    continue
                if (previous.get("decision_id") is not None
                        and previous["decision_id"] != current.get("decision_id")):
                    retained.append({"session": pending.name, "reason": "decision_mismatch"})
                    continue
                receipt = _promotion_receipt(identity, issue, pending.name,
                                             current.get("decision_id") or uuid.uuid4().hex)
                _write(receipt_path, receipt)
            elif (receipt.get("repository") != identity or receipt.get("issue") != issue
                  or receipt.get("pending_session") != pending.name
                  or not isinstance(receipt.get("decision_id"), str)
                  or not re.fullmatch(r"[0-9a-f]{32}", receipt["decision_id"])
                  or (previous.get("decision_id") is not None
                      and receipt.get("decision_id") != previous["decision_id"])):
                retained.append({"session": pending.name, "reason": "receipt_mismatch"})
                continue
            _remove_pending_record(record_path)
            cleaned.append(pending.name)
        return {"schema_version": 1, "cleaned": cleaned, "retained": retained}


def migrate_goal(start: Path, issue: int, goal: str) -> dict:
    """Explicitly classify one legacy decision in its original attempt."""
    if goal not in GOALS:
        raise AutopilotDenied("invalid_goal")
    with _locked_root(start):
        directory = _issue_dir(start, issue)
        path = directory / "autopilot.json"
        record = _read(path)
        if record is None:
            raise AutopilotDenied("not_enabled")
        if record.get("repository") != _identity(start) or record.get("issue") != issue:
            raise ValueError("autopilot state belongs to another repository or issue")
        if record.get("attempt") != _attempt(directory):
            raise AutopilotDenied("stale_attempt")
        if record.get("goal") in GOALS:
            if record["goal"] != goal:
                raise AutopilotDenied("goal_conflict")
            return status(start, issue)
        if record.get("goal") is not None or record.get("state") == "completed":
            raise AutopilotDenied("invalid_legacy_state")
        record = {**record, "goal": goal,
                  "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        _write(path, record)
        return status(start, issue)


def complete_attempt(start: Path, issue: int) -> dict:
    """Close the delegation when the issue workflow finishes or is archived."""
    with _locked_root(start):
        directory = _issue_dir(start, issue)
        record = _read(directory / "autopilot.json")
        path = directory / "autopilot.json"
        if record is None:
            path = directory / "autopilot-derived.json"
            record = _read(path)
        if record is None:
            raise AutopilotDenied("not_enabled")
        if record.get("repository") != _identity(start) or record.get("issue") != issue:
            raise ValueError("autopilot state belongs to another repository or issue")
        if record.get("attempt") != _attempt(directory):
            raise AutopilotDenied("stale_attempt")
        if record["state"] != "completed":
            record = {**record, "state": "completed",
                      "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
            _write(path, record)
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
    else:
        expected_kind = "pull_request" if operation in {"pr_create", "pr_update", "pr_draft"} else "issue"
        if (scope["target_kind"] != expected_kind or scope["git"] != "not_applicable"
                or not isinstance(scope["resource_version"], str) or not scope["resource_version"]):
            raise AutopilotDenied("invalid_scope")
        if operation in {"issue_label", "issue_create_child", "issue_link_child"}:
            if not re.fullmatch(r"[0-9a-f]{64}", scope["resource_version"]):
                raise AutopilotDenied("invalid_scope")
            suffix = {
                "issue_label": rf"issue/{issue}/labels/epic",
                "issue_create_child": rf"issue/{issue}/children/[A-Za-z0-9][A-Za-z0-9_-]{{0,127}}",
                "issue_link_child": rf"issue/{issue}/sub_issue/[1-9][0-9]*",
            }[operation]
            if not re.fullmatch(rf"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+:{suffix}", scope["target_id"]):
                raise AutopilotDenied("target_mismatch")


def phase_status(start: Path, issue: int, attempt: str) -> dict:
    """Fresh coordinator gate; catalog resolver still selects the next recipe."""
    try:
        current = status(start, issue)
    except AutopilotDenied as exc:
        return {"schema_version": 1, "issue": issue, "attempt": attempt,
                "goal": None, "ready": False, "reason": exc.reason}
    reason = (current["reason"] if not current["enabled"] else
              "attempt_mismatch" if current["attempt"] != attempt else
              "goal_unset" if current.get("goal") is None else "ready")
    return {"schema_version": 1, "issue": issue, "attempt": attempt,
            "goal": current.get("goal") if current["attempt"] == attempt else None,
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
    if operation in PR_OPERATIONS and record.get("goal") != "draft-pr":
        raise AutopilotDenied("goal_excludes_pr" if record.get("goal") == "branch-only"
                              else "goal_unset")
    return record
