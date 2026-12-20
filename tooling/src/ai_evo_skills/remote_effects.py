"""Issue and attempt scoped, single-use confirmations for remote effects."""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .autopilot import AutopilotDenied, require_operation, _attempt
from .conversation_models import ConversationError
from .conversation_identity import read_issue_assignees
from .conversation_store import IssueConversationStore, _private_directory, _read_json, _write_json


EFFECTS = frozenset({
    "push_branch", "pr_create", "pr_update", "pr_draft", "pr_stack_link",
    "issue_label", "issue_create_child", "issue_link_child",
    "issue_implementation_plan",
})
ATTEMPT = re.compile(r"attempt-(?:0*[1-9][0-9]*)\Z")
VERSION = re.compile(r"[0-9a-f]{64}\Z")
PUSH_TARGET = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+:refs/heads/[A-Za-z0-9_./#-]+\Z")
PR_EXISTING_TARGET = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+:pr/[1-9][0-9]*\Z")
PR_CREATE_TARGET = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+:pr/head/[A-Za-z0-9_./#-]+/base/[A-Za-z0-9_./#-]+\Z")
PR_STACK_TARGET = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+:stack/issue/[1-9][0-9]*\Z")
ISSUE_LABEL_TARGET = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+:issue/([1-9][0-9]*)/labels/epic\Z")
ISSUE_CREATE_CHILD_TARGET = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+:issue/([1-9][0-9]*)/children/[A-Za-z0-9][A-Za-z0-9_-]{0,127}\Z")
ISSUE_LINK_CHILD_TARGET = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+:issue/([1-9][0-9]*)/sub_issue/[1-9][0-9]*\Z")
ISSUE_IMPLEMENTATION_PLAN_TARGET = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+:issue/([1-9][0-9]*)/implementation-plan\Z")
TARGETS = {"push_branch": PUSH_TARGET, "pr_create": PR_CREATE_TARGET,
           "pr_update": PR_EXISTING_TARGET, "pr_draft": PR_EXISTING_TARGET,
           "pr_stack_link": PR_STACK_TARGET,
           "issue_label": ISSUE_LABEL_TARGET, "issue_create_child": ISSUE_CREATE_CHILD_TARGET,
           "issue_link_child": ISSUE_LINK_CHILD_TARGET,
           "issue_implementation_plan": ISSUE_IMPLEMENTATION_PLAN_TARGET}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _stamp(value: datetime) -> str:
    return value.isoformat(timespec="microseconds").replace("+00:00", "Z")


def _date(value: str) -> datetime:
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, ValueError) as exc:
        raise ConversationError("invalid remote confirmation timestamp") from exc
    if result.tzinfo is None:
        raise ConversationError("remote confirmation timestamp lacks timezone")
    return result


class RemoteEffectGate:
    """Catalog helpers request, then consume approval immediately before an effect.

    The helper must calculate the current resource version again for consume().
    The gate deliberately has no API to perform the remote write itself.
    """

    def __init__(self, project_root: Path, worklog_root: Path, issue: int):
        self.project_root = project_root
        self.store = IssueConversationStore(worklog_root, issue)
        self.issue = issue
        self.path = self.store.state_dir / "remote-effect.json"
        self.history_path = self.store.state_dir / "remote-effects-history.json"

    def _check(self, attempt: str, effect: str, target: str, resource_version: str) -> None:
        if (not isinstance(attempt, str) or not ATTEMPT.fullmatch(attempt)
                or not isinstance(effect, str) or effect not in EFFECTS
                or not isinstance(target, str) or not 1 <= len(target) <= 512
                or not isinstance(resource_version, str) or not VERSION.fullmatch(resource_version)
                or not TARGETS[effect].fullmatch(target)
                or ".." in target or "//" in target):
            raise ConversationError("invalid remote effect coordinates")
        if effect in {"pr_stack_link", "issue_label", "issue_create_child", "issue_link_child",
                      "issue_implementation_plan"}:
            match = TARGETS[effect].fullmatch(target)
            if match is None or int(match.group(1)) != self.issue:
                raise ConversationError("remote effect targets another issue")
        if any(ord(char) < 32 for char in target + resource_version):
            raise ConversationError("invalid remote effect coordinates")
        metadata = read_issue_assignees(self.store.issue_root, self.issue)
        if not metadata.get("assignees"):
            raise ConversationError("issue has no Assignee in issue-metadata.json")
        if target.split(":", 1)[0].casefold() != metadata["repository"].casefold():
            raise ConversationError("remote effect targets another repository")
        if _attempt(self.store.issue_root) != attempt:
            raise ConversationError("remote effect belongs to another attempt")

    def _read(self) -> dict[str, Any] | None:
        value = _read_json(self.path)
        if value is None:
            return None
        if (set(value) - {"presentation"} != {"schema_version", "issue", "attempt", "effect", "target", "resource_version",
                           "request_id", "status", "created_at", "expires_at", "approved_by", "consumed_at",
                           "revoked_by", "revoked_at"}
                or type(value["schema_version"]) is not int or value["schema_version"] != 1
                or type(value["issue"]) is not int or value["issue"] != self.issue
                or not isinstance(value["attempt"], str) or not ATTEMPT.fullmatch(value["attempt"])
                or not isinstance(value["effect"], str) or value["effect"] not in EFFECTS
                or not isinstance(value["target"], str)
                or not 1 <= len(value["target"]) <= 512
                or not isinstance(value["resource_version"], str)
                or not 1 <= len(value["resource_version"]) <= 256
                or not isinstance(value["request_id"], str)
                or not (re.fullmatch(r"[0-9a-f]{24}", value["request_id"])
                        or value["request_id"] == "autopilot")
                or not isinstance(value["status"], str)
                or value["status"] not in {"pending", "approved", "consumed", "completed", "revoked"}
                or value["approved_by"] is not None and not isinstance(value["approved_by"], str)
                or value["consumed_at"] is not None and not isinstance(value["consumed_at"], str)
                or value["revoked_by"] is not None and not isinstance(value["revoked_by"], str)
                or value["revoked_at"] is not None and not isinstance(value["revoked_at"], str)):
            raise ConversationError("invalid remote confirmation state")
        if "presentation" in value:
            from .remote_effect_presentation import validate
            validate(value["presentation"])
        _date(value["created_at"])
        _date(value["expires_at"])
        if value["consumed_at"] is not None:
            _date(value["consumed_at"])
        if value["revoked_at"] is not None:
            _date(value["revoked_at"])
        if ((value["status"] == "pending" and (value["approved_by"] is not None or value["consumed_at"] is not None))
                or value["status"] == "approved" and (not value["approved_by"] or value["consumed_at"] is not None)
                or value["status"] in {"consumed", "completed"}
                and (not value["approved_by"] or value["consumed_at"] is None)
                or value["status"] == "revoked"
                and (not value["revoked_by"] or value["revoked_at"] is None
                     or value["consumed_at"] is not None)
                or value["status"] != "revoked" and
                (value["revoked_by"] is not None or value["revoked_at"] is not None)):
            raise ConversationError("invalid remote confirmation lifecycle")
        return value

    def _save(self, value: dict[str, Any]) -> None:
        _private_directory(self.store.state_dir)
        _write_json(self.path, value)

    def _history(self) -> list[dict[str, Any]]:
        value = _read_json(self.history_path)
        if value is None:
            return []
        if (not isinstance(value, dict) or set(value) != {"schema_version", "effects"}
                or value["schema_version"] != 1 or not isinstance(value["effects"], list)
                or any(not isinstance(item, dict) or item.get("status") != "completed"
                       or item.get("issue") != self.issue or not isinstance(item.get("request_id"), str)
                       for item in value["effects"])):
            raise ConversationError("invalid remote effect history")
        return value["effects"]

    def request(self, attempt: str, effect: str, target: str, resource_version: str,
                *, now: datetime | None = None, require_explicit: bool = False) -> dict[str, Any]:
        self._check(attempt, effect, target, resource_version)
        autopilot_allowed = False
        if effect != "issue_implementation_plan" and not require_explicit:
            try:
                require_operation(self.project_root, self.issue, attempt, effect, self.issue)
            except (AutopilotDenied, ValueError):
                pass
            else:
                autopilot_allowed = True
        now = now or _now()
        coordinates = (attempt, effect, target, resource_version)
        with self.store.locked():
            previous = self._read()
            history = self._history()
            if (previous and previous["request_id"] != "autopilot"
                    and (previous["attempt"], previous["effect"], previous["target"])
                    == (attempt, effect, target)):
                # An expired or revoked explicit request must never fall back to autopilot.
                autopilot_allowed = False
            if any(item.get("request_id") != "autopilot" and
                   (item.get("attempt"), item.get("effect"), item.get("target"))
                   == (attempt, effect, target) for item in history):
                autopilot_allowed = False
            if any((item.get("attempt"), item.get("effect"), item.get("target"),
                    item.get("resource_version")) == coordinates for item in history):
                raise ConversationError("this remote effect is already completed")
            if previous and previous["status"] in {"consumed", "completed"}:
                if previous["status"] == "consumed":
                    raise ConversationError("remote effect outcome is uncertain; manual reconciliation required")
            elif (previous and previous["status"] == "approved"
                  and previous["request_id"] != "autopilot"):
                old = (previous["attempt"], previous["effect"], previous["target"], previous["resource_version"])
                if old == coordinates:
                    # The expiry limits the opportunity to answer, not the lifetime of a
                    # version-bound approval already recorded by the developer.
                    return previous
            elif previous and previous["status"] != "revoked" and _date(previous["expires_at"]) > now:
                old = (previous["attempt"], previous["effect"], previous["target"], previous["resource_version"])
                if old == coordinates:
                    return {**previous, "status": "autopilot"} if previous["request_id"] == "autopilot" else previous
                raise ConversationError("another remote confirmation is already pending")
            digest = ("autopilot" if autopilot_allowed else
                      hashlib.sha256(json.dumps((self.issue, *coordinates, uuid.uuid4().hex)).encode("utf-8")).hexdigest()[:24])
            value = {"schema_version": 1, "issue": self.issue, "attempt": attempt, "effect": effect,
                     "target": target, "resource_version": resource_version, "request_id": digest,
                     "status": "approved" if autopilot_allowed else "pending", "created_at": _stamp(now),
                     "expires_at": _stamp(now + timedelta(minutes=30)), "approved_by": None,
                     "consumed_at": None, "revoked_by": None, "revoked_at": None}
            if not autopilot_allowed:
                from .remote_effect_presentation import from_catalog
                presentation = from_catalog(self.project_root, value)
                if presentation is not None: value["presentation"] = presentation
            if autopilot_allowed:
                value["approved_by"] = "autopilot"
            self._save(value)
            return {**value, "status": "autopilot"} if autopilot_allowed else value

    def prepare_question(self, request_id: str) -> dict[str, Any]:
        """Freeze catalog wording for a legacy pending request without changing its scope."""
        with self.store.locked():
            value = self._read()
            if (value is None or value['request_id'] != request_id or value['status'] != 'pending'
                    or _date(value['expires_at']) <= _now()):
                raise ConversationError('no matching unexpired pending remote confirmation')
            self._check(value['attempt'], value['effect'], value['target'], value['resource_version'])
            if 'presentation' not in value:
                from .remote_effect_presentation import from_catalog
                presentation = from_catalog(self.project_root, value)
                if presentation is not None:
                    value['presentation'] = presentation
                    self._save(value)
            return value

    def pending(self) -> dict[str, Any] | None:
        with self.store.locked():
            value = self._read()
            if value is None or value["status"] != "pending" or _date(value["expires_at"]) <= _now():
                return None
            return value

    def renew_expired(self) -> dict[str, Any] | None:
        """Reissue only an expired, untouched explicit request with the same scope."""
        with self.store.locked():
            previous = self._read()
            now = _now()
            if (previous is None or previous['status'] != 'pending'
                    or previous['request_id'] == 'autopilot'
                    or _date(previous['expires_at']) > now):
                return None
            self._check(previous['attempt'], previous['effect'], previous['target'],
                        previous['resource_version'])
            if any((item.get('attempt'), item.get('effect'), item.get('target')) ==
                   (previous['attempt'], previous['effect'], previous['target'])
                   for item in self._history()):
                raise ConversationError('remote effect already completed')
            path = self.store.state_dir / 'remote-effect-renewal.json'
            lineage = _read_json(path)
            coordinates = {key: previous[key] for key in
                           ('attempt', 'effect', 'target', 'resource_version')}
            if lineage is not None and not isinstance(lineage, dict):
                raise ConversationError('invalid remote confirmation renewal lineage')
            if lineage is not None and lineage.get('current_request_id') == previous['request_id']:
                if (set(lineage) != {'schema_version', 'root_request_id',
                                    'current_request_id', 'coordinates', 'generation'}
                        or lineage['schema_version'] != 1
                        or lineage['coordinates'] != coordinates
                        or type(lineage['generation']) is not int
                        or lineage['generation'] < 1):
                    raise ConversationError('remote confirmation renewal lineage changed')
                root_id, generation = lineage['root_request_id'], lineage['generation'] + 1
            else:
                root_id, generation = previous['request_id'], 1
            request_id = hashlib.sha256(json.dumps((self.issue, *coordinates.values(),
                                                    uuid.uuid4().hex)).encode()).hexdigest()[:24]
            value = {**previous, 'request_id': request_id, 'created_at': _stamp(now),
                     'expires_at': _stamp(now + timedelta(minutes=30))}
            from .remote_effect_presentation import from_catalog
            presentation = from_catalog(self.project_root, value)
            if presentation is not None:
                value['presentation'] = presentation
            self._save(value)
            _write_json(path, {'schema_version': 1, 'root_request_id': root_id,
                               'current_request_id': request_id,
                               'coordinates': coordinates, 'generation': generation})
            return value

    def status(self) -> dict[str, Any] | None:
        with self.store.locked():
            return self._read()

    def revoke(self, request_id: str, actor: str, *, now: datetime | None = None) -> dict[str, Any]:
        if not request_id or not actor:
            raise ConversationError("revocation actor and reference are required")
        with self.store.locked():
            value = self._read()
            if (value is None or value["request_id"] != request_id
                    or value["status"] not in {"pending", "approved"}):
                raise ConversationError("no matching revocable remote confirmation")
            value["status"] = "revoked"
            value["revoked_by"] = actor
            value["revoked_at"] = _stamp(now or _now())
            self._save(value)
            return value

    def revoke_current(self, actor: str) -> dict[str, Any] | None:
        with self.store.locked():
            value = self._read()
            if value is None or value["status"] not in {"pending", "approved"}:
                return None
            value["status"] = "revoked"
            value["revoked_by"] = actor
            value["revoked_at"] = _stamp(_now())
            self._save(value)
            return value

    def complete(self, request_id: str, attempt: str, effect: str, target: str,
                 resource_version: str) -> dict[str, Any]:
        """Record a verified remote outcome; never perform the remote write here."""
        self._check(attempt, effect, target, resource_version)
        with self.store.locked():
            value = self._read()
            if (value is None or value["request_id"] != request_id
                    or value["status"] not in {"consumed", "completed"}
                    or (value["attempt"], value["effect"], value["target"], value["resource_version"])
                    != (attempt, effect, target, resource_version)):
                raise ConversationError("remote effect completion does not match consumed authorization")
            if value["status"] == "completed":
                return value
            value["status"] = "completed"
            history = self._history()
            history.append(value)
            _write_json(self.history_path, {"schema_version": 1, "effects": history})
            self._save(value)
            return value

    def approve(self, request_id: str, developer_id: str, *, now: datetime | None = None,
                expected: dict[str, Any] | None = None) -> dict[str, Any]:
        if not developer_id or not request_id:
            raise ConversationError("confirmation actor and reference are required")
        now = now or _now()
        with self.store.locked():
            value = self._read()
            if (value is None or request_id == "autopilot" or value["request_id"] != request_id
                    or value["status"] != "pending"):
                raise ConversationError("no matching pending remote confirmation")
            if _date(value["expires_at"]) <= now:
                raise ConversationError("remote confirmation expired")
            self._check(value["attempt"], value["effect"], value["target"], value["resource_version"])
            if expected is not None and value != expected:
                raise ConversationError("remote confirmation changed while awaiting the human")
            value["status"] = "approved"
            value["approved_by"] = developer_id
            self._save(value)
            return value

    def consume(self, request_id: str, attempt: str, effect: str, target: str,
                resource_version: str, *, now: datetime | None = None) -> dict[str, Any]:
        self._check(attempt, effect, target, resource_version)
        now = now or _now()
        with self.store.locked():
            value = self._read()
            if (value is None or value["request_id"] != request_id or value["status"] != "approved"
                    or (value["attempt"], value["effect"], value["target"], value["resource_version"])
                    != (attempt, effect, target, resource_version)):
                raise ConversationError("remote confirmation does not match this effect")
            if request_id == "autopilot" and _date(value["expires_at"]) <= now:
                raise ConversationError("remote confirmation expired")
            value["status"] = "consumed"
            value["consumed_at"] = _stamp(now)
            self._save(value)
            return value

    def authorize(self, request_id: str, attempt: str, effect: str, target: str,
                  resource_version: str) -> dict[str, Any]:
        """Final guard invoked with a freshly read version at the effect site."""
        self._check(attempt, effect, target, resource_version)
        if request_id == "autopilot":
            try:
                require_operation(self.project_root, self.issue, attempt, effect, self.issue)
            except AutopilotDenied as exc:
                raise ConversationError(f"autopilot authorization denied: {exc.reason}") from exc
            result = self.consume(request_id, attempt, effect, target, resource_version)
            return {"status": "authorized", "source": "autopilot", "issue": self.issue,
                    "attempt": attempt, "effect": effect, "target": target,
                    "resource_version": resource_version, "request_id": result["request_id"]}
        result = self.consume(request_id, attempt, effect, target, resource_version)
        return {"status": "authorized", "source": "approval", "request_id": request_id,
                "approved_by": result["approved_by"], "issue": self.issue,
                "attempt": attempt, "effect": effect, "target": target,
                "resource_version": resource_version}
