"""Durable per-issue conversation state, turn ownership and transcript."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import stat
import tempfile
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

from .conversation_models import ChannelRef, ConversationError, InboundMessage
from .worklog_paths import locate_issue_worklog


SECRET_PATTERNS = (
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"(?im)^(authorization\s*:\s*(?:bearer|bot)\s+)\S+"),
)


def redact_text(value: str) -> str:
    for pattern in SECRET_PATTERNS:
        value = pattern.sub(lambda match: match.group(1) + "[redacted]" if match.lastindex else "[redacted]",
                            value)
    return value


def project_ai_selection(root: Path, default: str, *, kind: str = "core") -> tuple[str, str | None]:
    """Return the project-wide AI and its switch revision, if any."""
    if default not in {"codex", "claude"}:
        raise ConversationError("invalid default AI adapter")
    if kind not in {"core", "catalog"}:
        raise ConversationError("invalid AI selection kind")
    directory = root / "conversations"
    value = _read_json(directory / f"ai-adapter-{kind}.json")
    if value is None:
        value = _read_json(directory / "ai-adapter.json")  # Pre-split selection.
    if value is None:
        return default, None
    if (not isinstance(value, dict) or set(value) != {"schema_version", "adapter", "revision"}
            or type(value["schema_version"]) is not int or value["schema_version"] != 1
            or value["adapter"] not in {"codex", "claude"}
            or not isinstance(value["revision"], str)
            or not re.fullmatch(r"[0-9a-f]{32}", value["revision"])):
        raise ConversationError("invalid project AI selection")
    return value["adapter"], value["revision"]


def set_project_ai_selection(root: Path, adapter: str, *, kind: str = "core") -> str:
    if adapter not in {"codex", "claude"}:
        raise ConversationError("invalid project AI adapter")
    project_ai_selection(root, adapter, kind=kind)
    directory = root / "conversations"
    _private_directory(directory)
    revision = uuid.uuid4().hex
    _write_json(directory / f"ai-adapter-{kind}.json", {
        "schema_version": 1, "adapter": adapter, "revision": revision})
    return revision


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise ConversationError("duplicate conversation JSON field")
        value[key] = item
    return value


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _stamp(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _parse_time(value: str) -> datetime:
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, ValueError) as exc:
        raise ConversationError("invalid conversation timestamp") from exc
    if result.tzinfo is None:
        raise ConversationError("conversation timestamp lacks timezone")
    return result


def _private_directory(path: Path) -> None:
    if path.is_symlink():
        raise ConversationError(f"symlink is not allowed: {path}")
    if not path.exists():
        path.mkdir(mode=0o700)
    if not path.is_dir():
        raise ConversationError(f"not a directory: {path}")
    path.chmod(0o700)


def _read_json(path: Path, *, repair_permissions: bool = False) -> dict[str, Any] | None:
    if not os.path.lexists(path):
        return None
    metadata = path.lstat()
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > 256 * 1024:
        raise ConversationError(f"invalid conversation state file: {path}")
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        try:
            opened = os.fstat(descriptor)
            if not stat.S_ISREG(opened.st_mode) or opened.st_size > 256 * 1024:
                raise ConversationError(f"invalid conversation state file: {path}")
            if opened.st_mode & 0o077:
                if not repair_permissions:
                    raise ConversationError(f"invalid conversation state file: {path}")
                try:
                    os.fchmod(descriptor, 0o600)
                except OSError as exc:
                    raise ConversationError(f"cannot repair conversation state file permissions: {path}: {exc}") from exc
            with os.fdopen(descriptor, "r", encoding="utf-8", closefd=False) as stream:
                value = json.load(stream, object_pairs_hook=_unique_object)
        finally:
            os.close(descriptor)
    except ConversationError:
        raise
    except (OSError, ValueError, UnicodeError) as exc:
        raise ConversationError(f"cannot read conversation state: {path}") from exc
    if not isinstance(value, dict):
        raise ConversationError("conversation state must be an object")
    return value


def _write_json(path: Path, value: dict[str, Any]) -> None:
    if path.parent.is_symlink() or not path.parent.is_dir() or path.is_symlink():
        raise ConversationError("unsafe conversation state path")
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{path.name}-", dir=path.parent)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_name, path)
        directory_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        Path(temporary_name).unlink(missing_ok=True)


def _default_control(issue: int) -> dict[str, Any]:
    return {"schema_version": 1, "issue": issue, "owner_channel": None, "active_work": None,
            "queue": [], "challenge": None, "handoff_events": []}


class IssueConversationStore:
    """The only writer of one issue's baton and conversation event files.

    A short flock protects each state transition. The lock is never held while
    an AI, GitHub or Discord request is running.
    """

    def __init__(self, worklog_root: Path, issue: int):
        found = locate_issue_worklog(worklog_root, issue)
        if found is None or not found.active:
            raise ConversationError(f"issue-{issue} has no active worklog")
        self.issue = issue
        self.issue_root = found.path
        self.worklog_root = worklog_root.resolve(strict=True)
        self.state_dir = self.issue_root / "conversations"
        self.control_path = self.state_dir / "control.json"
        self.lock_dir = self.worklog_root / "conversations"
        self.lock_path = self.lock_dir / f"issue-{issue}.lock"

    @contextmanager
    def locked(self) -> Iterator[None]:
        _private_directory(self.lock_dir)
        if self.lock_path.is_symlink():
            raise ConversationError("issue lock must not be a symlink")
        descriptor = os.open(self.lock_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            yield
        finally:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
            os.close(descriptor)

    def _read_control(self, *, repair_permissions: bool = False) -> dict[str, Any]:
        value = _read_json(self.control_path, repair_permissions=repair_permissions)
        if value is None:
            return _default_control(self.issue)
        if "handoff_events" not in value:
            value["handoff_events"] = []  # Backward-compatible with the first local format.
        if (set(value) != {"schema_version", "issue", "owner_channel", "active_work", "queue", "challenge", "handoff_events"}
                or type(value["schema_version"]) is not int or value["schema_version"] != 1
                or type(value["issue"]) is not int or value["issue"] != self.issue
                or value["owner_channel"] is not None and not isinstance(value["owner_channel"], str)
                or not isinstance(value["queue"], list) or len(value["queue"]) > 20
                or not isinstance(value["handoff_events"], list) or len(value["handoff_events"]) > 100):
            raise ConversationError("invalid issue conversation control state")
        def channel(item: object) -> bool:
            return isinstance(item, str) and bool(re.fullmatch(r"[a-z][a-z0-9-]{0,31}", item))
        if value["owner_channel"] is not None and not channel(value["owner_channel"]):
            raise ConversationError("invalid owner channel")
        active = value["active_work"]
        if active is not None:
            if (not isinstance(active, dict) or not {"channel", "actor", "turn_id", "started_at"} <= set(active)
                    or set(active) - {"channel", "actor", "turn_id", "started_at", "pid", "start_ticks",
                                      "supervisor_owner", "execution_exit_code"}
                    or not channel(active["channel"]) or active["channel"] != value["owner_channel"]
                    or not isinstance(active["actor"], str) or not active["actor"]
                    or not isinstance(active["turn_id"], str) or not active["turn_id"]):
                raise ConversationError("invalid active issue turn")
            if ("pid" in active) != ("start_ticks" in active):
                raise ConversationError("incomplete active process identity")
            if "pid" in active and (type(active["pid"]) is not int or active["pid"] < 1
                                    or type(active["start_ticks"]) is not int or active["start_ticks"] < 1):
                raise ConversationError("invalid active process identity")
            if "supervisor_owner" in active and (not isinstance(active["supervisor_owner"], str)
                                                 or not active["supervisor_owner"]):
                raise ConversationError("invalid supervisor owner")
            if "execution_exit_code" in active and ("pid" not in active
                                                     or type(active["execution_exit_code"]) is not int
                                                     or active["execution_exit_code"] < 0):
                raise ConversationError("invalid execution completion evidence")
            _parse_time(active["started_at"])
        ids: set[str] = set()
        for item in value["queue"]:
            if (not isinstance(item, dict) or set(item) != {"request_id", "channel", "actor", "created_at"}
                    or not isinstance(item["request_id"], str) or not re.fullmatch(r"[0-9a-f]{32}", item["request_id"])
                    or item["request_id"] in ids or not channel(item["channel"])
                    or item["channel"] == value["owner_channel"]
                    or not isinstance(item["actor"], str) or not item["actor"]):
                raise ConversationError("invalid issue handoff queue")
            ids.add(item["request_id"])
            _parse_time(item["created_at"])
        challenge = value["challenge"]
        if challenge is not None:
            if (not isinstance(challenge, dict) or set(challenge) != {"request_id", "owner_channel", "deadline"}
                    or not value["queue"] or challenge["request_id"] != value["queue"][0]["request_id"]
                    or challenge["owner_channel"] != value["owner_channel"] or active is not None):
                raise ConversationError("invalid issue handoff challenge")
            _parse_time(challenge["deadline"])
        for event in value["handoff_events"]:
            if (not isinstance(event, dict) or set(event) != {"request_id", "status", "requester_channel", "at"}
                    or not re.fullmatch(r"[0-9a-f]{32}", str(event["request_id"]))
                    or not isinstance(event["status"], str)
                    or event["status"] not in {"cancelled", "transferred", "denied"}
                    or not channel(event["requester_channel"])):
                raise ConversationError("invalid issue handoff event")
            _parse_time(event["at"])
        return value

    def _save(self, value: dict[str, Any]) -> None:
        _private_directory(self.state_dir)
        _write_json(self.control_path, value)

    def snapshot(self, *, repair_permissions: bool = False) -> dict[str, Any]:
        with self.locked():
            return self._read_control(repair_permissions=repair_permissions)

    @staticmethod
    def _language_key(channel: ChannelRef) -> str:
        if not isinstance(channel, ChannelRef) or not re.fullmatch(r"[a-z][a-z0-9-]{0,31}", channel.adapter):
            raise ConversationError("invalid conversation channel")
        return f"{channel.adapter}:{hashlib.sha256(channel.conversation_id.encode('utf-8')).hexdigest()}"

    def language(self, channel: ChannelRef) -> str:
        """Return the language selected for this issue's conversation thread."""
        key = self._language_key(channel)
        with self.locked():
            path = self.state_dir / "languages.json"
            value = _read_json(path)
            if value is None:
                return "en"
            if (not isinstance(value, dict) or set(value) != {"schema_version", "channels"}
                    or type(value["schema_version"]) is not int
                    or value["schema_version"] != 1
                    or not isinstance(value["channels"], dict)
                    or any(not re.fullmatch(r"[a-z][a-z0-9-]{0,31}:[0-9a-f]{64}", key)
                           or language not in {"en", "it"}
                           for key, language in value["channels"].items())):
                raise ConversationError("invalid conversation languages")
            return value["channels"].get(key, "en")

    def set_language(self, channel: ChannelRef, language: str) -> None:
        if language not in {"en", "it"}:
            raise ConversationError("invalid conversation language")
        key = self._language_key(channel)
        with self.locked():
            _private_directory(self.state_dir)
            path = self.state_dir / "languages.json"
            value = _read_json(path) or {"schema_version": 1, "channels": {}}
            if (not isinstance(value, dict) or set(value) != {"schema_version", "channels"}
                    or type(value["schema_version"]) is not int
                    or value["schema_version"] != 1
                    or not isinstance(value["channels"], dict)
                    or any(not re.fullmatch(r"[a-z][a-z0-9-]{0,31}:[0-9a-f]{64}", item)
                           or selected not in {"en", "it"}
                           for item, selected in value["channels"].items())):
                raise ConversationError("invalid conversation languages")
            value["channels"][key] = language
            _write_json(path, value)

    def ai_adapter(self, channel: ChannelRef, default: str,
                   *, revision: str | None = None, kind: str = "core") -> str:
        if default not in {"codex", "claude"}:
            raise ConversationError("invalid default AI adapter")
        key = self._language_key(channel)
        with self.locked():
            if kind not in {"core", "catalog"}:
                raise ConversationError("invalid AI selection kind")
            if kind == "catalog":
                issue_choice = _read_json(self.state_dir / "catalog-ai.json")
                if issue_choice is not None:
                    if (not isinstance(issue_choice, dict)
                            or set(issue_choice) != {"schema_version", "adapter", "revision"}
                            or type(issue_choice["schema_version"]) is not int
                            or issue_choice["schema_version"] != 1
                            or issue_choice["adapter"] not in {"codex", "claude"}
                            or (issue_choice["revision"] is not None
                                and (not isinstance(issue_choice["revision"], str)
                                     or re.fullmatch(r"[0-9a-f]{32}", issue_choice["revision"]) is None))):
                        raise ConversationError("invalid issue catalog AI selection")
                    return (issue_choice["adapter"] if issue_choice["revision"] == revision
                            else default)
            value = _read_json(self.state_dir / f"ai-adapters-{kind}.json")
            if value is None:
                value = _read_json(self.state_dir / "ai-adapters.json")
            if value is None:
                return default
            if (not isinstance(value, dict) or set(value) != {"schema_version", "channels"}
                    or type(value["schema_version"]) is not int
                    or value["schema_version"] != 1
                    or not isinstance(value["channels"], dict)
                    or any(not re.fullmatch(r"[a-z][a-z0-9-]{0,31}:[0-9a-f]{64}", item)
                           or not self._valid_ai_choice(selected)
                           for item, selected in value["channels"].items())):
                raise ConversationError("invalid conversation AI adapters")
            selected = value["channels"].get(key)
            if isinstance(selected, str):
                return selected if revision is None else default
            if isinstance(selected, dict) and selected["revision"] == revision:
                return selected["adapter"]
            return default

    @staticmethod
    def _valid_ai_choice(value: Any) -> bool:
        return value in {"codex", "claude"} if isinstance(value, str) else (
            isinstance(value, dict) and set(value) == {"adapter", "revision"}
            and value["adapter"] in {"codex", "claude"}
            and isinstance(value["revision"], str)
            and re.fullmatch(r"[0-9a-f]{32}", value["revision"]) is not None)

    def set_ai_adapter(self, channel: ChannelRef, adapter: str, *, require_idle: bool = False,
                       revision: str | None = None, kind: str = "core") -> None:
        if adapter not in {"codex", "claude"}:
            raise ConversationError("invalid conversation AI adapter")
        key = self._language_key(channel)
        with self.locked():
            if require_idle and self._read_control()["active_work"] is not None:
                raise ConversationError("active work turn prevents switching AI")
            _private_directory(self.state_dir)
            if kind not in {"core", "catalog"}:
                raise ConversationError("invalid AI selection kind")
            if revision is not None and not re.fullmatch(r"[0-9a-f]{32}", revision):
                raise ConversationError("invalid project AI revision")
            if kind == "catalog":
                _write_json(self.state_dir / "catalog-ai.json", {
                    "schema_version": 1, "adapter": adapter, "revision": revision})
                return
            path = self.state_dir / f"ai-adapters-{kind}.json"
            value = _read_json(path)
            if value is None:
                value = _read_json(self.state_dir / "ai-adapters.json")
            value = value or {"schema_version": 1, "channels": {}}
            if (not isinstance(value, dict) or set(value) != {"schema_version", "channels"}
                    or type(value["schema_version"]) is not int
                    or value["schema_version"] != 1
                    or not isinstance(value["channels"], dict)
                    or any(not re.fullmatch(r"[a-z][a-z0-9-]{0,31}:[0-9a-f]{64}", item)
                           or not self._valid_ai_choice(selected)
                           for item, selected in value["channels"].items())):
                raise ConversationError("invalid conversation AI adapters")
            value["channels"][key] = adapter if revision is None else {
                "adapter": adapter, "revision": revision}
            _write_json(path, value)

    def initialize_owner(self, channel: str) -> dict[str, Any]:
        if not isinstance(channel, str) or not re.fullmatch(r"[a-z][a-z0-9-]{0,31}", channel):
            raise ConversationError("invalid channel")
        with self.locked():
            state = self._read_control()
            if state["owner_channel"] is None:
                state["owner_channel"] = channel
                self._save(state)
            return state

    def _start_challenge(self, state: dict[str, Any], now: datetime) -> bool:
        if state["active_work"] is not None or state["challenge"] is not None or not state["queue"]:
            return False
        item = state["queue"][0]
        state["challenge"] = {"request_id": item["request_id"], "owner_channel": state["owner_channel"],
                              "deadline": _stamp(now + timedelta(seconds=10))}
        return True

    def request_take(self, channel: str, actor: str, *, now: datetime | None = None) -> dict[str, Any]:
        if not isinstance(channel, str) or not re.fullmatch(r"[a-z][a-z0-9-]{0,31}", channel) or not actor:
            raise ConversationError("channel and actor are required")
        now = now or _now()
        with self.locked():
            state = self._read_control()
            if state["owner_channel"] is None:
                state["owner_channel"] = channel
                self._save(state)
                return {"status": "owner", "owner_channel": channel}
            if state["owner_channel"] == channel:
                return {"status": "already-owner", "owner_channel": channel}
            for position, queued in enumerate(state["queue"], 1):
                if queued["channel"] == channel:
                    return {"status": "queued" if position > 1 or state["challenge"] is None else "challenge",
                            "request_id": queued["request_id"], "position": position,
                            "owner_channel": state["owner_channel"],
                            "active_work": state["active_work"] is not None}
            if len(state["queue"]) >= 20:
                raise ConversationError("issue handoff queue is full")
            request_id = uuid.uuid4().hex
            state["queue"].append({"request_id": request_id, "channel": channel,
                                   "actor": actor, "created_at": _stamp(now)})
            started = self._start_challenge(state, now)
            self._save(state)
            return {"status": "challenge" if started else "queued", "request_id": request_id,
                    "position": len(state["queue"]), "owner_channel": state["owner_channel"],
                    "active_work": state["active_work"] is not None}

    def oppose(self, channel: str, *, now: datetime | None = None) -> dict[str, Any]:
        now = now or _now()
        with self.locked():
            state = self._read_control()
            challenge = state["challenge"]
            if (not isinstance(challenge, dict) or state["owner_channel"] != channel
                    or challenge["owner_channel"] != channel or now > _parse_time(challenge["deadline"])):
                raise ConversationError("there is no current handoff to oppose")
            removed = state["queue"].pop(0)
            state["challenge"] = None
            state["handoff_events"].append({"request_id": removed["request_id"], "status": "cancelled",
                                             "requester_channel": removed["channel"], "at": _stamp(now)})
            state["handoff_events"] = state["handoff_events"][-100:]
            self._start_challenge(state, now)
            self._save(state)
            return {"status": "cancelled", "request_id": removed["request_id"],
                    "requester_channel": removed["channel"]}

    def advance(self, *, now: datetime | None = None,
                authorize: Callable[[str, str], bool] | None = None) -> dict[str, Any] | None:
        now = now or _now()
        with self.locked():
            state = self._read_control()
            challenge = state["challenge"]
            if challenge is None:
                if self._start_challenge(state, now):
                    self._save(state)
                    return {"status": "challenge", **state["challenge"]}
                return None
            if state["active_work"] is not None or now < _parse_time(challenge["deadline"]):
                return None
            item = state["queue"].pop(0)
            if authorize is not None and not authorize(item["channel"], item["actor"]):
                state["challenge"] = None
                state["handoff_events"].append({"request_id": item["request_id"], "status": "denied",
                                                 "requester_channel": item["channel"], "at": _stamp(now)})
                state["handoff_events"] = state["handoff_events"][-100:]
                self._start_challenge(state, now)
                self._save(state)
                return {"status": "denied", "request_id": item["request_id"],
                        "requester_channel": item["channel"]}
            state["owner_channel"] = item["channel"]
            state["challenge"] = None
            state["handoff_events"].append({"request_id": item["request_id"], "status": "transferred",
                                             "requester_channel": item["channel"], "at": _stamp(now)})
            state["handoff_events"] = state["handoff_events"][-100:]
            self._start_challenge(state, now)
            self._save(state)
            return {"status": "transferred", "request_id": item["request_id"],
                    "owner_channel": item["channel"], "actor": item["actor"]}

    def start_work(self, channel: str, actor: str, turn_id: str, *, now: datetime | None = None) -> None:
        if not isinstance(channel, str) or not re.fullmatch(r"[a-z][a-z0-9-]{0,31}", channel) or not actor or not turn_id:
            raise ConversationError("channel, actor and turn_id are required")
        with self.locked():
            state = self._read_control()
            if _read_json(self.state_dir / "cancel-request.json") is not None:
                raise ConversationError("issue turn requires recovery after cancellation")
            if state["owner_channel"] != channel or state["active_work"] is not None or state["challenge"] is not None:
                raise ConversationError("issue is owned or occupied by another conversation")
            state["active_work"] = {"channel": channel, "actor": actor, "turn_id": turn_id,
                                    "started_at": _stamp(now or _now())}
            self._save(state)

    def finish_work(self, turn_id: str, *, now: datetime | None = None) -> dict[str, Any]:
        with self.locked():
            state = self._read_control()
            active = state["active_work"]
            if not isinstance(active, dict) or active.get("turn_id") != turn_id:
                raise ConversationError("turn is not the active work")
            state["active_work"] = None
            started = self._start_challenge(state, now or _now())
            self._save(state)
            return {"status": "finished", "challenge_started": started, "challenge": state["challenge"]}

    def attach_process(self, turn_id: str, pid: int, start_ticks: int) -> None:
        if type(pid) is not int or pid < 1 or type(start_ticks) is not int or start_ticks < 1:
            raise ConversationError("invalid process identity")
        with self.locked():
            state = self._read_control()
            active = state["active_work"]
            if not isinstance(active, dict) or active["turn_id"] != turn_id or "pid" in active:
                raise ConversationError("cannot attach process to this turn")
            active["pid"] = pid
            active["start_ticks"] = start_ticks
            self._save(state)

    def attach_supervisor_owner(self, turn_id: str, owner: str) -> None:
        if not owner:
            raise ConversationError("invalid supervisor owner")
        with self.locked():
            state = self._read_control()
            active = state["active_work"]
            if not isinstance(active, dict) or active["turn_id"] != turn_id:
                raise ConversationError("cannot attach supervisor owner")
            active["supervisor_owner"] = owner
            self._save(state)

    def mark_execution_finished(self, turn_id: str, exit_code: int) -> None:
        if type(exit_code) is not int or exit_code < 0:
            raise ConversationError("execution did not exit cleanly")
        with self.locked():
            state = self._read_control()
            active = state["active_work"]
            if not isinstance(active, dict) or active["turn_id"] != turn_id or "pid" not in active:
                raise ConversationError("cannot mark this execution finished")
            active["execution_exit_code"] = exit_code
            self._save(state)

    def cancel_request(self, *, repair_permissions: bool = False) -> dict[str, Any] | None:
        with self.locked():
            return _read_json(self.state_dir / "cancel-request.json", repair_permissions=repair_permissions)

    def request_cancel(self, turn_id: str, actor: str) -> None:
        with self.locked():
            state = self._read_control()
            active = state["active_work"]
            if not isinstance(active, dict) or active["turn_id"] != turn_id or active["actor"] != actor:
                raise ConversationError("only the active turn owner can request stop")
            _private_directory(self.state_dir)
            _write_json(self.state_dir / "cancel-request.json", {
                "schema_version": 1, "issue": self.issue, "turn_id": turn_id,
                "actor": actor, "supervisor_owner": active.get("supervisor_owner"),
                "requested_at": _stamp(_now())})

    def clear_cancel(self, turn_id: str) -> None:
        with self.locked():
            path = self.state_dir / "cancel-request.json"
            value = _read_json(path)
            if value is not None:
                if value.get("issue") != self.issue or value.get("turn_id") != turn_id:
                    raise ConversationError("cancel request belongs to another turn")
                path.unlink()

    def append_inbound(self, message: InboundMessage, developer_id: str) -> bool:
        """Return False for an already recorded Discord/CLI message."""
        with self.locked():
            digest = hashlib.sha256((message.channel.adapter + "\x00" + message.channel.conversation_id)
                                    .encode("utf-8")).hexdigest()
            transcript_root = self.state_dir / "transcripts"
            directory = transcript_root / digest
            for part in (self.state_dir, transcript_root, directory):
                _private_directory(part)
            path = directory / "events.jsonl"
            if path.is_symlink():
                raise ConversationError("transcript must not be a symlink")
            events: list[dict[str, Any]] = []
            if path.exists():
                if path.stat().st_mode & 0o077 or path.stat().st_size > 8 * 1024 * 1024:
                    raise ConversationError("transcript is too large")
                for line in path.read_text(encoding="utf-8").splitlines():
                    try:
                        events.append(json.loads(line, object_pairs_hook=_unique_object))
                    except json.JSONDecodeError as exc:
                        raise ConversationError("invalid transcript") from exc
            if any(event.get("event_id") == message.event_id for event in events):
                return False
            event = {"schema_version": 1, "sequence": len(events) + 1, "event_id": message.event_id,
                     "direction": "inbound", "kind": "user_message", "developer_id": developer_id,
                     "external_message_id": message.message_id, "received_at": message.received_at,
                     "correlation_id": f"turn:{message.event_id}",
                     "content": redact_text(message.text), "recorded_at": _stamp(_now())}
            descriptor = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
            try:
                os.write(descriptor, (json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8"))
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
            return True

    def _transcript_path(self, adapter: str, conversation_id: str) -> Path:
        digest = hashlib.sha256((adapter + "\x00" + conversation_id).encode("utf-8")).hexdigest()
        return self.state_dir / "transcripts" / digest / "events.jsonl"

    def history(self, adapter: str, conversation_id: str, *, limit: int = 24) -> list[dict[str, Any]]:
        if not 1 <= limit <= 100:
            raise ConversationError("invalid history limit")
        with self.locked():
            path = self._transcript_path(adapter, conversation_id)
            if not path.exists():
                return []
            if path.is_symlink() or path.stat().st_mode & 0o077 or path.stat().st_size > 8 * 1024 * 1024:
                raise ConversationError("invalid transcript")
            try:
                events = [json.loads(line, object_pairs_hook=_unique_object)
                          for line in path.read_text(encoding="utf-8").splitlines()]
            except (OSError, UnicodeError, ValueError) as exc:
                raise ConversationError("invalid transcript") from exc
            return events[-limit:]

    def find_event(self, adapter: str, conversation_id: str, event_id: str) -> dict[str, Any] | None:
        with self.locked():
            path = self._transcript_path(adapter, conversation_id)
            if not path.exists():
                return None
            if path.is_symlink() or path.stat().st_mode & 0o077 or path.stat().st_size > 8 * 1024 * 1024:
                raise ConversationError("invalid transcript")
            try:
                for line in path.read_text(encoding="utf-8").splitlines():
                    event = json.loads(line, object_pairs_hook=_unique_object)
                    if event.get("event_id") == event_id:
                        return event
            except (OSError, UnicodeError, ValueError) as exc:
                raise ConversationError("invalid transcript") from exc
            return None

    def append_outbound(self, adapter: str, conversation_id: str, *, event_id: str,
                        kind: str, content: str,
                        actions: tuple[dict[str, Any], ...] = ()) -> bool:
        if not event_id or not kind or not isinstance(content, str) or len(content) > 64_000:
            raise ConversationError("invalid outbound event")
        with self.locked():
            path = self._transcript_path(adapter, conversation_id)
            _private_directory(self.state_dir)
            _private_directory(path.parent.parent)
            _private_directory(path.parent)
            if path.is_symlink():
                raise ConversationError("transcript must not be a symlink")
            events = []
            if path.exists():
                if path.stat().st_mode & 0o077 or path.stat().st_size > 8 * 1024 * 1024:
                    raise ConversationError("transcript is too large")
                try:
                    events = [json.loads(line, object_pairs_hook=_unique_object)
                              for line in path.read_text(encoding="utf-8").splitlines()]
                except (OSError, UnicodeError, ValueError) as exc:
                    raise ConversationError("invalid transcript") from exc
            if any(event.get("event_id") == event_id for event in events):
                return False
            event = {"schema_version": 1, "sequence": len(events) + 1, "event_id": event_id,
                     "direction": "outbound", "kind": kind, "content": redact_text(content),
                     **({"actions": list(actions)} if actions else {}),
                     "recorded_at": _stamp(_now())}
            descriptor = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
            try:
                os.write(descriptor, (json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8"))
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
            return True

    def supervisor_notice(self) -> dict[str, Any] | None:
        with self.locked():
            value = _read_json(self.state_dir / "supervisor-notice.json")
            if value is not None and (value.get("schema_version") != 1
                    or value.get("issue") != self.issue or type(value.get("waiting")) is not bool
                    or not isinstance(value.get("reason"), str)):
                raise ConversationError("invalid supervisor notice")
            if value is not None and "next_actions" in value:
                actions = value["next_actions"]
                if (not isinstance(actions, list) or not 1 <= len(actions) <= 3
                        or any(not isinstance(item, str) or item not in {
                            "plan_info", "revise_plan", "run_menu", "status",
                            "sync_base", "resume", "investigate_error"} for item in actions)
                        or len(set(actions)) != len(actions)
                        or "decision_request" in value):
                    raise ConversationError("invalid supervisor notice actions")
            if value is not None and "oracle_resolution" in value:
                from .conversation_oracle import validate_output
                validate_output(value["oracle_resolution"])
            return value

    def status_translation(self, source: str, language: str) -> str | None:
        key = f"{language}:{hashlib.sha256(source.encode('utf-8')).hexdigest()}"
        with self.locked():
            value = _read_json(self.state_dir / "status-translations.json")
            if value is None:
                return None
            if (value.get("schema_version") != 1 or not isinstance(value.get("entries"), dict)
                    or any(not isinstance(item, str) for item in value["entries"].values())):
                raise ConversationError("invalid status translations")
            return value["entries"].get(key)

    def save_status_translation(self, source: str, language: str, translated: str) -> None:
        key = f"{language}:{hashlib.sha256(source.encode('utf-8')).hexdigest()}"
        with self.locked():
            _private_directory(self.state_dir)
            path = self.state_dir / "status-translations.json"
            value = _read_json(path) or {"schema_version": 1, "entries": {}}
            if (value.get("schema_version") != 1 or not isinstance(value.get("entries"), dict)
                    or any(not isinstance(item, str) for item in value["entries"].values())):
                raise ConversationError("invalid status translations")
            entries = value["entries"]
            entries.pop(key, None)
            entries[key] = translated[:48_000]
            while len(entries) > 3:
                entries.pop(next(iter(entries)))
            _write_json(path, value)

    def set_supervisor_notice(self, reason: str, *, waiting: bool, profile: str | None = None,
                              decision_request: dict[str, Any] | None = None,
                              next_actions: list[str] | None = None,
                              oracle_resolution: dict[str, Any] | None = None) -> None:
        from .autopilot import _attempt
        from datetime import datetime, timezone
        with self.locked():
            _private_directory(self.state_dir)
            _write_json(self.state_dir / "supervisor-notice.json", {
                "schema_version": 1, "issue": self.issue, "waiting": waiting, "reason": reason[:64_000],
                "profile": profile, "attempt": _attempt(self.issue_root),
                "question_at": datetime.now(timezone.utc).isoformat(),
                **({"decision_request": decision_request} if decision_request is not None else {}),
                **({"next_actions": next_actions} if next_actions is not None else {}),
                **({"oracle_resolution": oracle_resolution} if oracle_resolution is not None else {})})

    def get_pending(self) -> dict[str, Any] | None:
        with self.locked():
            return _read_json(self.state_dir / "pending.json")

    def human_confirmation(self) -> dict[str, Any] | None:
        with self.locked():
            value = _read_json(self.state_dir / "human-confirmation.json")
            if value is None:
                return None
            request = value.get("request")
            if (value.get("schema_version") != 1 or value.get("issue") != self.issue
                    or request is not None and (not isinstance(request, dict)
                        or request.get("kind") != "wip-adoption" or request.get("issue") != self.issue
                        or not isinstance(request.get("id"), str)
                        or not re.fullmatch(r"[0-9a-f]{32}", request["id"]))):
                raise ConversationError("invalid human confirmation state")
            return request

    def set_human_confirmation(self, request: dict[str, Any] | None) -> None:
        with self.locked():
            _private_directory(self.state_dir)
            _write_json(self.state_dir / "human-confirmation.json", {
                "schema_version": 1, "issue": self.issue, "request": request})

    def chat_clarification(self) -> dict[str, Any] | None:
        with self.locked():
            value = _read_json(self.state_dir / "chat-clarification.json")
            if value is None:
                return None
            if (value.get("schema_version") != 1 or value.get("issue") != self.issue
                    or not isinstance(value.get("request"), (dict, type(None)))):
                raise ConversationError("invalid chat clarification state")
            request = value["request"]
            if request is not None and (
                    not isinstance(request.get("id"), str)
                    or not isinstance(request.get("question"), str)
                    or not isinstance(request.get("options"), list)
                    or any(not isinstance(option, dict) or not isinstance(option.get("id"), str)
                           for option in request["options"])):
                raise ConversationError("invalid chat clarification state")
            return request

    def set_chat_clarification(self, request: dict[str, Any] | None) -> None:
        with self.locked():
            _private_directory(self.state_dir)
            _write_json(self.state_dir / "chat-clarification.json", {
                "schema_version": 1, "issue": self.issue, "request": request})

    def investigation_resolution(self) -> dict[str, Any] | None:
        with self.locked():
            value = _read_json(self.state_dir / "investigation-resolution.json")
            if value is None:
                return None
            request = value.get("request")
            if (value.get("schema_version") != 1 or value.get("issue") != self.issue
                    or request is not None and (not isinstance(request, dict)
                        or not isinstance(request.get("id"), str)
                        or not re.fullmatch(r"[0-9a-f]{24}", request["id"])
                        or not isinstance(request.get("snapshot_id"), str)
                        or not re.fullmatch(r"[0-9a-f]{64}", request["snapshot_id"]))):
                raise ConversationError("invalid investigation resolution state")
            return request

    def set_investigation_resolution(self, request: dict[str, Any] | None) -> None:
        with self.locked():
            _private_directory(self.state_dir)
            _write_json(self.state_dir / "investigation-resolution.json", {
                "schema_version": 1, "issue": self.issue, "request": request})

    def plan_revision_draft(self, digest: str) -> dict[str, str]:
        """Return selections for the current canonical plan only."""
        with self.locked():
            value = _read_json(self.state_dir / "plan-revision-draft.json")
            if value is None or value.get("plan_sha256") != digest:
                return {}
            selected = value.get("selected")
            if (value.get("schema_version") != 1 or value.get("issue") != self.issue
                    or not isinstance(selected, dict)
                    or set(selected) - {"context", "execution_mode", "workspace_mode", "base_branch"}
                    or any(not isinstance(item, str) or not item or len(item) > 256
                           for item in selected.values())):
                raise ConversationError("invalid plan revision draft")
            return dict(selected)

    def select_plan_revision_value(self, digest: str, field: str, selection: str) -> dict[str, str]:
        if (not re.fullmatch(r"[0-9a-f]{64}", digest)
                or field not in {"context", "execution_mode", "workspace_mode", "base_branch"}
                or not isinstance(selection, str) or not 1 <= len(selection) <= 256):
            raise ConversationError("invalid plan revision selection")
        with self.locked():
            value = _read_json(self.state_dir / "plan-revision-draft.json")
            if isinstance(value, dict) and value.get("plan_sha256") == digest:
                previous = value.get("selected")
                if (value.get("schema_version") != 1 or value.get("issue") != self.issue
                        or not isinstance(previous, dict)
                        or set(previous) - {"context", "execution_mode", "workspace_mode", "base_branch"}
                        or any(not isinstance(item, str) or not item or len(item) > 256
                               for item in previous.values())):
                    raise ConversationError("invalid plan revision draft")
                selected = dict(previous)
            else:
                selected = {}
            selected[field] = selection
            _private_directory(self.state_dir)
            _write_json(self.state_dir / "plan-revision-draft.json", {
                "schema_version": 1, "issue": self.issue, "plan_sha256": digest, "selected": selected})
            return selected

    def clear_plan_revision_draft(self) -> None:
        with self.locked():
            (self.state_dir / "plan-revision-draft.json").unlink(missing_ok=True)

    def set_pending(self, value: dict[str, Any] | None) -> None:
        with self.locked():
            _private_directory(self.state_dir)
            path = self.state_dir / "pending.json"
            if value is None:
                path.unlink(missing_ok=True)
            else:
                if value.get("schema_version") != 1 or value.get("issue") != self.issue:
                    raise ConversationError("invalid pending issue request")
                _write_json(path, value)

    def inbound_cursor(self, adapter: str, conversation_id: str) -> str | None:
        with self.locked():
            path = self.state_dir / "inbound-cursors.json"
            value = _read_json(path)
            if value is None:
                return None
            if value.get("schema_version") != 1 or not isinstance(value.get("cursors"), dict):
                raise ConversationError("invalid inbound cursor state")
            key = hashlib.sha256(json.dumps([adapter, conversation_id]).encode("utf-8")).hexdigest()
            cursor = value["cursors"].get(key)
            if cursor is not None and (not isinstance(cursor, str) or not cursor.isdigit()):
                raise ConversationError("invalid inbound cursor")
            return cursor

    def advance_inbound_cursor(self, adapter: str, conversation_id: str, message_id: str) -> None:
        if not isinstance(message_id, str) or not message_id.isdigit():
            raise ConversationError("inbound cursor must be a numeric message ID")
        with self.locked():
            path = self.state_dir / "inbound-cursors.json"
            value = _read_json(path) or {"schema_version": 1, "cursors": {}}
            if value.get("schema_version") != 1 or not isinstance(value.get("cursors"), dict):
                raise ConversationError("invalid inbound cursor state")
            key = hashlib.sha256(json.dumps([adapter, conversation_id]).encode("utf-8")).hexdigest()
            current = value["cursors"].get(key)
            if current is not None and int(message_id) <= int(current):
                return
            value["cursors"][key] = message_id
            _private_directory(self.state_dir)
            _write_json(path, value)

    def admit_request(self, actor: str, *, now: datetime | None = None,
                      limit: int = 20, window_seconds: int = 60) -> bool:
        if not isinstance(actor, str) or not actor or not 1 <= limit <= 100 or not 1 <= window_seconds <= 3600:
            raise ConversationError("invalid conversation rate limit")
        now = now or _now()
        with self.locked():
            path = self.state_dir / "rate.json"
            value = _read_json(path) or {"schema_version": 1, "actors": {}}
            if value.get("schema_version") != 1 or not isinstance(value.get("actors"), dict):
                raise ConversationError("invalid conversation rate state")
            recent = value["actors"].get(actor, [])
            if not isinstance(recent, list) or any(not isinstance(item, str) for item in recent):
                raise ConversationError("invalid conversation rate state")
            recent = [item for item in recent if now - _parse_time(item) < timedelta(seconds=window_seconds)]
            if len(recent) >= limit:
                return False
            recent.append(_stamp(now))
            value["actors"][actor] = recent
            _private_directory(self.state_dir)
            _write_json(path, value)
            return True
