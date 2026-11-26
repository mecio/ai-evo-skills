"""Publish local issue activity to Discord without coupling recipe execution to Discord."""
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
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Protocol

from .activity import worklog_root
from .discord_client import DiscordClientError


ISSUE_DIRECTORY = re.compile(r"^issue-([1-9][0-9]*)$")
SNOWFLAKE = re.compile(r"^[1-9][0-9]{16,19}$")
EVENT_STATUSES = {"started", "completed", "failed", "waiting", "progress"}


class PublisherError(RuntimeError):
    """Invalid local publisher state or an unavailable remote dependency."""


class ConfigurationError(PublisherError):
    pass


class StateError(PublisherError):
    pass


class DiscordClient(Protocol):
    def find_threads(self, channel_id: str, name: str) -> list[dict[str, Any]]: ...
    def create_thread(self, channel_id: str, name: str) -> dict[str, Any]: ...
    def get_thread(self, thread_id: str) -> dict[str, Any]: ...
    def set_thread_state(self, thread_id: str, *, archived: bool, locked: bool) -> dict[str, Any]: ...
    def send_message(self, thread_id: str, content: str) -> str: ...
    def find_message(self, thread_id: str, marker: str, after_message_id: str | None) -> str | None: ...


def timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def resolve_worklog_root(start: Path) -> Path:
    try:
        root = worklog_root(start).resolve(strict=True)
    except (OSError, ValueError) as exc:
        raise ConfigurationError(str(exc)) from exc
    if not root.is_dir():
        raise ConfigurationError("worklog root must be a directory")
    return root


def prepare_worklog_root(start: Path) -> Path:
    """Resolve the shared work root, creating it only for explicit publisher setup."""
    try:
        path = worklog_root(start)
        if not os.path.lexists(path):
            path.mkdir(mode=0o700)
        root = path.resolve(strict=True)
    except (OSError, ValueError) as exc:
        raise ConfigurationError(str(exc)) from exc
    if not root.is_dir():
        raise ConfigurationError("worklog root must be a directory")
    return root


def _read_object(path: Path, label: str) -> dict[str, Any]:
    try:
        metadata = path.lstat()
        if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISREG(metadata.st_mode):
            raise ConfigurationError(f"{label} must be a regular file, not a symbolic link")
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ConfigurationError(f"cannot read {label}: {exc}") from exc
    if not isinstance(value, dict):
        raise ConfigurationError(f"{label} must contain a JSON object")
    return value


def _snowflake(value: Any, label: str) -> str:
    if not isinstance(value, str) or not SNOWFLAKE.fullmatch(value):
        raise ConfigurationError(f"invalid Discord {label}")
    return value


def _token(value: Any) -> str:
    if not isinstance(value, str) or not value or len(value) > 300 or "\n" in value or "\r" in value:
        raise ConfigurationError("invalid Discord bot token")
    return value


def load_secrets(root: Path) -> dict[str, Any]:
    directory = root / "discord"
    if directory.is_symlink() or not directory.is_dir():
        raise ConfigurationError("Discord secrets directory must be a real directory")
    if directory.stat().st_mode & 0o077:
        raise ConfigurationError("Discord secrets directory permissions are too broad; use mode 0700")
    path = directory / "secrets.json"
    value = _read_object(path, "Discord secrets")
    if set(value) != {"schema_version", "bot_token"} or value.get("schema_version") != 1:
        raise ConfigurationError("Discord secrets must contain only schema_version 1 and bot_token")
    _token(value.get("bot_token"))
    mode = path.stat().st_mode & 0o777
    if mode & 0o077:
        raise ConfigurationError("Discord secrets permissions are too broad; use mode 0600")
    return value


def load_issue_config(path: Path) -> dict[str, Any] | None:
    if not os.path.lexists(path):
        return None
    value = _read_object(path, "Discord issue configuration")
    allowed = {"schema_version", "enabled", "channel_id", "thread_name"}
    if set(value) - allowed or value.get("schema_version") != 1:
        raise ConfigurationError("Discord issue configuration has unsupported fields or schema_version")
    if type(value.get("enabled")) is not bool:
        raise ConfigurationError("Discord issue configuration enabled must be boolean")
    _snowflake(value.get("channel_id"), "channel id")
    if "thread_name" in value:
        name = value["thread_name"]
        if not isinstance(name, str) or not name.strip() or len(name) > 80 or "\n" in name or "\r" in name:
            raise ConfigurationError("Discord issue thread_name must contain 1-80 characters on one line")
    return value


def _default_state(issue: int) -> dict[str, Any]:
    return {"schema_version": 1, "issue": issue}


def load_state(path: Path, issue: int) -> dict[str, Any]:
    if not os.path.lexists(path):
        return _default_state(issue)
    try:
        value = _read_object(path, "Discord publisher state")
    except ConfigurationError as exc:
        raise StateError(str(exc)) from exc
    allowed = {"schema_version", "issue", "issue_instance_id", "pending_thread",
               "thread_lifecycle", "thread", "delivery", "pending_delivery"}
    if set(value) - allowed or value.get("schema_version") != 1 or value.get("issue") != issue:
        raise StateError("Discord publisher state has unsupported fields, schema_version, or issue")
    instance_id = value.get("issue_instance_id")
    if instance_id is not None and (not isinstance(instance_id, str) or not re.fullmatch(r"[0-9a-f]{32}", instance_id)):
        raise StateError("Discord publisher state has invalid issue_instance_id")
    pending_thread = value.get("pending_thread")
    if pending_thread is not None:
        if (not isinstance(pending_thread, dict) or set(pending_thread) != {"channel_id", "name"}
                or not isinstance(pending_thread.get("name"), str)
                or not 1 <= len(pending_thread["name"]) <= 100):
            raise StateError("Discord publisher state has invalid pending_thread")
        try:
            _snowflake(pending_thread.get("channel_id"), "channel id")
        except ConfigurationError as exc:
            raise StateError(str(exc)) from exc
    if value.get("thread_lifecycle") not in (None, "not-created"):
        raise StateError("Discord publisher state has invalid thread_lifecycle")
    thread = value.get("thread")
    if thread is not None:
        if (not isinstance(thread, dict) or set(thread) != {"id", "channel_id", "name", "archived", "locked", "confirmed_at"}
                or not isinstance(thread.get("name"), str) or type(thread.get("archived")) is not bool
                or type(thread.get("locked")) is not bool or not isinstance(thread.get("confirmed_at"), str)):
            raise StateError("Discord publisher state has invalid thread metadata")
        try:
            _snowflake(thread.get("id"), "thread id")
            _snowflake(thread.get("channel_id"), "channel id")
        except ConfigurationError as exc:
            raise StateError(str(exc)) from exc
    delivery = value.get("delivery")
    if delivery is not None:
        if (not isinstance(delivery, dict) or set(delivery) != {"last_sequence", "last_event_id", "last_message_id"}
                or not isinstance(delivery.get("last_sequence"), int) or delivery["last_sequence"] < 1
                or not isinstance(delivery.get("last_event_id"), str) or not delivery["last_event_id"]):
            raise StateError("Discord publisher state has invalid delivery cursor")
        try:
            _snowflake(delivery.get("last_message_id"), "message id")
        except ConfigurationError as exc:
            raise StateError(str(exc)) from exc
    pending = value.get("pending_delivery")
    if pending is not None:
        if (not isinstance(pending, dict) or set(pending) != {"sequence", "event_id", "delivery_key"}
                or not isinstance(pending.get("sequence"), int) or pending["sequence"] < 1
                or not isinstance(pending.get("event_id"), str) or not pending["event_id"]
                or not isinstance(pending.get("delivery_key"), str)
                or not re.fullmatch(r"ai-evo:event:[0-9a-f]{64}", pending["delivery_key"])):
            raise StateError("Discord publisher state has invalid pending delivery")
    return value


def atomic_write_json(path: Path, value: dict[str, Any]) -> None:
    parent = path.parent
    if parent.is_symlink() or not parent.is_dir():
        raise StateError("Discord issue directory must be a real directory")
    descriptor, temporary = tempfile.mkstemp(dir=parent, prefix=f".{path.name}-")
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        directory_fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


@dataclass
class _EventCache:
    device: int
    inode: int
    offset: int = 0
    modified_ns: int = 0
    pending: bytes = b""
    events: list[dict[str, Any]] = field(default_factory=list)


class EventReader:
    """Incrementally read newline-confirmed JSONL records, retaining an incomplete tail."""

    def __init__(self) -> None:
        self._cache: dict[Path, _EventCache] = {}

    def read(self, path: Path, issue: int) -> list[dict[str, Any]]:
        try:
            metadata = path.lstat()
        except FileNotFoundError:
            self._cache.pop(path, None)
            return []
        if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISREG(metadata.st_mode):
            raise StateError("activity events must be a regular file, not a symbolic link")
        cache = self._cache.get(path)
        reset = (cache is None or (cache.device, cache.inode) != (metadata.st_dev, metadata.st_ino)
                 or metadata.st_size < cache.offset
                 or (metadata.st_size == cache.offset and metadata.st_mtime_ns != cache.modified_ns))
        if reset:
            cache = _EventCache(metadata.st_dev, metadata.st_ino)
            self._cache[path] = cache
        if metadata.st_size == cache.offset:
            return list(cache.events)
        try:
            with path.open("rb") as stream:
                stream.seek(cache.offset)
                added = stream.read()
        except OSError as exc:
            raise StateError(f"cannot read activity events: {exc}") from exc
        cache.offset = metadata.st_size
        cache.modified_ns = metadata.st_mtime_ns
        data = cache.pending + added
        parts = data.splitlines(keepends=True)
        cache.pending = b""
        if parts and not parts[-1].endswith((b"\n", b"\r")):
            cache.pending = parts.pop()
        for raw in parts:
            raw = raw.rstrip(b"\r\n")
            if not raw:
                raise StateError("activity events contain an empty record")
            try:
                event = json.loads(raw.decode("utf-8"))
            except (UnicodeError, json.JSONDecodeError) as exc:
                raise StateError(f"activity events contain invalid JSON: {exc}") from exc
            self._validate(event, issue, len(cache.events) + 1)
            cache.events.append(event)
        return list(cache.events)

    @staticmethod
    def _validate(event: Any, issue: int, expected_sequence: int) -> None:
        if not isinstance(event, dict) or event.get("schema_version") != 1:
            raise StateError("activity event has invalid schema_version")
        if event.get("sequence") != expected_sequence or event.get("issue") != issue:
            raise StateError("activity event sequence or issue is inconsistent")
        for name in ("event_id", "recorded_at", "session", "activity", "status"):
            if not isinstance(event.get(name), str) or not event[name]:
                raise StateError(f"activity event has invalid {name}")
        if not isinstance(event.get("recipe"), str) or (
            not event["recipe"] and
            (not isinstance(event.get("command"), str) or not event["command"])
        ):
            raise StateError("activity event has invalid recipe")
        if event["status"] not in EVENT_STATUSES or event.get("command") is not None and not isinstance(event["command"], str):
            raise StateError("activity event has invalid status or command")


def delivery_key(event: dict[str, Any]) -> str:
    material = f"1\0{event['issue']}\0{event['session']}\0{event['event_id']}".encode("utf-8")
    return "ai-evo:event:" + hashlib.sha256(material).hexdigest()


def _inline(value: Any, limit: int) -> str:
    text = " ".join(str(value or "-").split()).replace("`", "'")
    return text[:limit]


def format_event(event: dict[str, Any], marker: str) -> str:
    status = _inline(event["status"], 20)
    lines = [
        f"**Issue #{event['issue']} · {status}**",
        _inline(event["activity"], 500),
    ]
    if event["recipe"]:
        lines.append(f"Recipe: `{_inline(event['recipe'], 180)}`")
    if event.get("command"):
        lines.append(f"Command: `{_inline(event['command'], 180)}`")
    lines.extend((
        f"Session: `{_inline(event['session'], 260)}`",
        f"Recorded: `{_inline(event['recorded_at'], 40)}`",
        f"`{marker}`",
    ))
    rendered = "\n".join(lines)
    if len(rendered) > 2000:
        rendered = rendered[:1900] + f"\n`{marker}`"
    return rendered


def _thread_name(config: dict[str, Any], issue: int, instance_id: str) -> str:
    base = config.get("thread_name", f"Issue #{issue}").strip()
    suffix = f" [{instance_id[:8]}]"
    return base[:100 - len(suffix)] + suffix


def _thread_record(value: dict[str, Any]) -> dict[str, Any]:
    try:
        thread_id = _snowflake(value.get("id"), "thread id")
        channel_id = _snowflake(value.get("parent_id"), "parent channel id")
    except ConfigurationError as exc:
        raise StateError(str(exc)) from exc
    name = value.get("name")
    archived, locked = value.get("archived"), value.get("locked")
    if not isinstance(name, str) or type(archived) is not bool or type(locked) is not bool:
        raise StateError("Discord client returned invalid thread state")
    return {"id": thread_id, "channel_id": channel_id, "name": name, "archived": archived,
            "locked": locked, "confirmed_at": timestamp()}


def _discover(root: Path) -> list[tuple[int, Path, bool]]:
    result: list[tuple[int, Path, bool]] = []
    seen: set[int] = set()
    for parent, active in ((root, True), (root / "archive", False)):
        if not os.path.lexists(parent):
            continue
        if parent.is_symlink() or not parent.is_dir():
            raise ConfigurationError("worklog archive must be a real directory")
        for path in parent.iterdir():
            match = ISSUE_DIRECTORY.fullmatch(path.name)
            if not match:
                continue
            if path.is_symlink() or not path.is_dir():
                raise ConfigurationError(f"issue worklog must be a real directory: {path}")
            issue = int(match.group(1))
            if issue in seen:
                raise ConfigurationError(f"issue-{issue} exists in both active and archived worklogs")
            seen.add(issue)
            result.append((issue, path, active))
    return sorted(result, key=lambda item: (item[0], not item[2]))


class DiscordPublisher:
    def __init__(self, work_root: Path, client: DiscordClient, *, reader: EventReader | None = None):
        self.root = work_root.resolve(strict=True)
        self.client = client
        self.reader = reader or EventReader()

    @staticmethod
    def _new_report() -> dict[str, Any]:
        return {"schema_version": 1, "checked": 0, "sent": 0, "reconciled": 0,
                "threads_created": 0, "threads_reused": 0, "threads_closed": 0,
                "threads_reopened": 0, "skipped": 0, "errors": [], "actions": []}

    def process_once(self) -> dict[str, Any]:
        report = self._new_report()
        for issue, path, active in _discover(self.root):
            report["checked"] += 1
            try:
                self._process_issue(issue, path, active, report)
            except (PublisherError, DiscordClientError, OSError, ValueError) as exc:
                report["errors"].append({"issue": issue, "location": "active" if active else "archive",
                                         "error": str(exc)})
        return report

    def _process_issue(self, issue: int, issue_path: Path, active: bool, report: dict[str, Any]) -> None:
        discord_dir = issue_path / "discord"
        if os.path.lexists(discord_dir) and (discord_dir.is_symlink() or not discord_dir.is_dir()):
            raise ConfigurationError("Discord issue directory must be a real directory")
        config = load_issue_config(discord_dir / "config.json") if discord_dir.is_dir() else None
        state_path = discord_dir / "state.json"
        state_exists = os.path.lexists(state_path)
        if active:
            if config is None or config["enabled"] is not True:
                report["skipped"] += 1
                return
            state = load_state(state_path, issue)
            self._process_active(issue, issue_path, config, state_path, state, report)
            return
        if not state_exists:
            report["skipped"] += 1
            return
        state = load_state(state_path, issue)
        self._process_archived(issue, state_path, state, report)

    def _ensure_identity(self, issue: int, state_path: Path, state: dict[str, Any]) -> None:
        if "issue_instance_id" not in state:
            state["issue_instance_id"] = uuid.uuid4().hex
            atomic_write_json(state_path, state)

    def _find_unique(self, channel_id: str, name: str) -> dict[str, Any] | None:
        matches = self.client.find_threads(channel_id, name)
        if len(matches) > 1:
            raise StateError(f"multiple Discord threads match the stable name {name!r}")
        return matches[0] if matches else None

    def _ensure_active_thread(self, issue: int, issue_path: Path, config: dict[str, Any],
                              state_path: Path, state: dict[str, Any], report: dict[str, Any]) -> dict[str, Any]:
        self._ensure_identity(issue, state_path, state)
        thread = state.get("thread")
        if thread is None:
            name = _thread_name(config, issue, state["issue_instance_id"])
            intended = {"channel_id": config["channel_id"], "name": name}
            if "pending_thread" in state and state["pending_thread"] != intended:
                raise StateError("Discord thread creation configuration changed; explicit recovery is required")
            if "pending_thread" not in state:
                state["pending_thread"] = intended
                state.pop("thread_lifecycle", None)
                atomic_write_json(state_path, state)
            found = self._find_unique(intended["channel_id"], intended["name"])
            if found is None:
                if not issue_path.is_dir() or issue_path.parent != self.root:
                    raise StateError("issue was archived before Discord thread creation")
                found = self.client.create_thread(intended["channel_id"], intended["name"])
                report["threads_created"] += 1
                action = "thread-created"
            else:
                report["threads_reused"] += 1
                action = "thread-reused"
            state["thread"] = _thread_record(found)
            state.pop("pending_thread", None)
            atomic_write_json(state_path, state)
            report["actions"].append({"issue": issue, "action": action})
            thread = state["thread"]
        if thread["channel_id"] != config["channel_id"]:
            raise StateError("configured Discord channel differs from the associated thread; explicit recovery is required")
        if thread["archived"] or thread["locked"]:
            opened = self.client.set_thread_state(thread["id"], archived=False, locked=False)
            state["thread"] = _thread_record(opened)
            atomic_write_json(state_path, state)
            report["threads_reopened"] += 1
            report["actions"].append({"issue": issue, "action": "thread-reopened"})
        return state["thread"]

    def _process_archived(self, issue: int, state_path: Path, state: dict[str, Any],
                          report: dict[str, Any]) -> None:
        thread = state.get("thread")
        pending_thread = state.get("pending_thread")
        if thread is None and pending_thread is not None:
            found = self._find_unique(pending_thread["channel_id"], pending_thread["name"])
            if found is not None:
                state["thread"] = _thread_record(found)
                state.pop("pending_thread", None)
                atomic_write_json(state_path, state)
                thread = state["thread"]
                report["threads_reused"] += 1
            else:
                state.pop("pending_thread", None)
                state["thread_lifecycle"] = "not-created"
                atomic_write_json(state_path, state)
                report["skipped"] += 1
                return
        if thread is None:
            report["skipped"] += 1
            return
        if thread["archived"] and thread["locked"]:
            report["skipped"] += 1
            return
        closed = self.client.set_thread_state(thread["id"], archived=True, locked=True)
        record = _thread_record(closed)
        if not record["archived"] or not record["locked"]:
            raise StateError("Discord did not confirm archived + locked thread state")
        state["thread"] = record
        atomic_write_json(state_path, state)
        report["threads_closed"] += 1
        report["actions"].append({"issue": issue, "action": "thread-closed"})

    @staticmethod
    def _validate_cursor(events: list[dict[str, Any]], state: dict[str, Any]) -> int:
        delivery = state.get("delivery")
        if delivery is None:
            return 0
        sequence = delivery["last_sequence"]
        if sequence > len(events) or events[sequence - 1]["event_id"] != delivery["last_event_id"]:
            raise StateError("delivery cursor does not match the activity feed")
        return sequence

    def _confirm(self, state_path: Path, state: dict[str, Any], event: dict[str, Any], message_id: str) -> None:
        try:
            message_id = _snowflake(message_id, "message id")
        except ConfigurationError as exc:
            raise StateError(str(exc)) from exc
        state["delivery"] = {"last_sequence": event["sequence"], "last_event_id": event["event_id"],
                             "last_message_id": message_id}
        state.pop("pending_delivery", None)
        atomic_write_json(state_path, state)

    def _process_active(self, issue: int, issue_path: Path, config: dict[str, Any], state_path: Path,
                        state: dict[str, Any], report: dict[str, Any]) -> None:
        thread = self._ensure_active_thread(issue, issue_path, config, state_path, state, report)
        events = self.reader.read(issue_path / "activity" / "events.jsonl", issue)
        cursor = self._validate_cursor(events, state)
        while cursor < len(events):
            event = events[cursor]
            expected_key = delivery_key(event)
            pending = state.get("pending_delivery")
            if pending is not None:
                if (pending["sequence"] != event["sequence"] or pending["event_id"] != event["event_id"]
                        or pending["delivery_key"] != expected_key):
                    raise StateError("pending delivery does not match the next activity event")
                after = state.get("delivery", {}).get("last_message_id")
                message_id = self.client.find_message(thread["id"], expected_key, after)
                if message_id is not None:
                    self._confirm(state_path, state, event, message_id)
                    report["reconciled"] += 1
                    cursor += 1
                    continue
            else:
                state["pending_delivery"] = {"sequence": event["sequence"], "event_id": event["event_id"],
                                             "delivery_key": expected_key}
                atomic_write_json(state_path, state)
            if not issue_path.is_dir() or issue_path.parent != self.root:
                return
            try:
                message_id = self.client.send_message(thread["id"], format_event(event, expected_key))
            except DiscordClientError:
                try:
                    remote = self.client.get_thread(thread["id"])
                    if remote.get("archived") or remote.get("locked"):
                        opened = self.client.set_thread_state(thread["id"], archived=False, locked=False)
                        state["thread"] = _thread_record(opened)
                        atomic_write_json(state_path, state)
                        report["threads_reopened"] += 1
                        report["actions"].append({"issue": issue, "action": "thread-reopened-after-send-failure"})
                except DiscordClientError:
                    pass
                raise
            self._confirm(state_path, state, event, message_id)
            report["sent"] += 1
            cursor += 1


def can_delete_archived(root: Path, issue: int) -> tuple[bool, str]:
    if issue < 1:
        raise ValueError("issue must be positive")
    path = root / "archive" / f"issue-{issue}"
    if path.is_symlink() or not path.is_dir():
        return False, "archived issue worklog does not exist"
    discord_dir = path / "discord"
    state_path = discord_dir / "state.json"
    if not os.path.lexists(state_path):
        return True, "no Discord thread was recorded"
    state = load_state(state_path, issue)
    thread = state.get("thread")
    if thread is None:
        if state.get("pending_thread"):
            return False, "Discord thread creation is not reconciled"
        return True, "no Discord thread was created"
    if thread["archived"] and thread["locked"]:
        return True, "Discord thread closure is confirmed"
    return False, "Discord thread is not confirmed archived and locked"


def validate_local_workspace(root: Path) -> dict[str, Any]:
    errors: list[dict[str, Any]] = []
    needs_secrets = False
    checked = 0
    reader = EventReader()
    for issue, path, active in _discover(root):
        checked += 1
        try:
            discord_dir = path / "discord"
            if os.path.lexists(discord_dir) and (discord_dir.is_symlink() or not discord_dir.is_dir()):
                raise ConfigurationError("Discord issue directory must be a real directory")
            config = load_issue_config(discord_dir / "config.json") if discord_dir.is_dir() else None
            state_path = discord_dir / "state.json"
            state = load_state(state_path, issue) if os.path.lexists(state_path) else _default_state(issue)
            needs_secrets = needs_secrets or bool(config and config.get("enabled")) or bool(state.get("thread"))
            if active and config and config.get("enabled"):
                events = reader.read(path / "activity" / "events.jsonl", issue)
                DiscordPublisher._validate_cursor(events, state)
        except PublisherError as exc:
            errors.append({"issue": issue, "location": "active" if active else "archive", "error": str(exc)})
    if needs_secrets:
        try:
            load_secrets(root)
        except (ConfigurationError, FileNotFoundError) as exc:
            errors.append({"location": "global", "error": str(exc)})
    return {"schema_version": 1, "checked": checked, "needs_secrets": needs_secrets, "errors": errors}


@contextmanager
def publisher_lock(root: Path) -> Iterator[None]:
    directory = root / "discord"
    if directory.is_symlink() or not directory.is_dir():
        raise ConfigurationError("Discord secrets directory must be a real directory")
    descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ConfigurationError("another Discord publisher is already running") from exc
        yield
    finally:
        os.close(descriptor)
