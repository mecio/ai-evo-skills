"""Publish local issue activity to Discord without coupling recipe execution to Discord."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import stat
import subprocess
import tempfile
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Protocol

from .activity import validate_pull_request_url, worklog_root
from .discord_client import DiscordClientError
from .conversation_models import ConversationError
from .worklog_paths import WorklogLayoutError, discover_issue_worklogs, locate_issue_worklog
from .connector_paths import discord_directory
from .connector_identities import connector_identities_present, load_connector_identities


MANAGED_THREAD_NAME = re.compile(
    r"^Issue #([1-9][0-9]*)(?:$|(?: · .+)? \[[0-9a-f]{8}\]$)"
)
SNOWFLAKE = re.compile(r"^[1-9][0-9]{16,19}$")
EVENT_STATUSES = {"started", "completed", "failed", "waiting", "progress"}
STATUS_SYMBOLS = {
    "started": ("🔵", "🟦"),
    "progress": ("🟡", "🟨"),
    "completed": ("🟢", "🟩"),
    "failed": ("🔴", "🟥"),
    "waiting": ("🟣", "🟪"),
}
IssueMilestone = tuple[bool, str | None]


@dataclass(frozen=True)
class IssueMetadata:
    repository: str
    milestone: str | None
    title: str | None = None
    body: str | None = None


class PublisherError(RuntimeError):
    """Invalid local publisher state or an unavailable remote dependency."""


class ConfigurationError(PublisherError):
    pass


class StateError(PublisherError):
    pass


class DiscordClient(Protocol):
    def list_threads(self, channel_id: str) -> list[dict[str, Any]]: ...
    def find_threads(self, channel_id: str, name: str) -> list[dict[str, Any]]: ...
    def create_thread(self, channel_id: str, name: str, starter: str) -> dict[str, Any]: ...
    def get_thread(self, thread_id: str) -> dict[str, Any]: ...
    def set_thread_name(self, thread_id: str, name: str) -> dict[str, Any]: ...
    def set_thread_state(self, thread_id: str, *, archived: bool, locked: bool) -> dict[str, Any]: ...
    def delete_thread(self, thread_id: str) -> bool: ...
    def send_message(self, thread_id: str, content: str) -> str: ...
    def find_message(self, thread_id: str, marker: str, after_message_id: str | None) -> str | None: ...


class IssueTitleResolver(Protocol):
    def __call__(self, issue: int) -> str: ...


class IssueDescriptionResolver(Protocol):
    def __call__(self, issue: int) -> str: ...


class GitHubIssueTitleResolver:
    """Read an issue title from the GitHub repository containing the project checkout."""

    def __init__(self, project: Path, *, timeout: float = 30.0):
        self.project = project.resolve(strict=True)
        self.timeout = timeout

    def __call__(self, issue: int) -> str:
        environment = {key: value for key, value in os.environ.items()
                       if key not in {"GH_REPO", "GH_DEBUG", "DEBUG"}}
        environment.update(GH_HOST="github.com", GH_PROMPT_DISABLED="1", GH_PAGER="cat", PAGER="cat",
                           GH_NO_UPDATE_NOTIFIER="1", GH_NO_EXTENSION_UPDATE_NOTIFIER="1",
                           GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0")
        try:
            result = subprocess.run(
                ["gh", "issue", "view", str(issue), "--json", "title"],
                cwd=self.project, env=environment, capture_output=True, text=True,
                timeout=self.timeout, check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise StateError("cannot read GitHub issue title; check gh and repository access") from exc
        if result.returncode != 0 or len(result.stdout) > 16 * 1024:
            raise StateError("cannot read GitHub issue title; check gh authentication and repository access")
        try:
            value = json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            raise StateError("GitHub returned an invalid issue title response") from exc
        if not isinstance(value, dict) or set(value) != {"title"}:
            raise StateError("GitHub returned an invalid issue title response")
        return _issue_title(value.get("title"))


class GitHubIssueDescriptionResolver:
    """Read an issue description from the GitHub repository containing the project checkout."""

    def __init__(self, project: Path, *, timeout: float = 30.0):
        self.project = project.resolve(strict=True)
        self.timeout = timeout

    def __call__(self, issue: int) -> str:
        environment = {key: value for key, value in os.environ.items()
                       if key not in {"GH_REPO", "GH_DEBUG", "DEBUG"}}
        environment.update(GH_HOST="github.com", GH_PROMPT_DISABLED="1", GH_PAGER="cat", PAGER="cat",
                           GH_NO_UPDATE_NOTIFIER="1", GH_NO_EXTENSION_UPDATE_NOTIFIER="1",
                           GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0")
        try:
            result = subprocess.run(
                ["gh", "issue", "view", str(issue), "--json", "body"],
                cwd=self.project, env=environment, capture_output=True, text=True,
                timeout=self.timeout, check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise StateError("cannot read GitHub issue description; check gh and repository access") from exc
        if result.returncode != 0 or len(result.stdout) > 128 * 1024:
            raise StateError("cannot read GitHub issue description; check gh authentication and repository access")
        try:
            value = json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            raise StateError("GitHub returned an invalid issue description response") from exc
        if not isinstance(value, dict) or set(value) != {"body"}:
            raise StateError("GitHub returned an invalid issue description response")
        return _issue_description(value.get("body"))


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


def _issue_title(value: Any) -> str:
    if not isinstance(value, str):
        raise StateError("GitHub issue title is invalid")
    title = " ".join(value.split())
    if not title or len(title) > 1024:
        raise StateError("GitHub issue title is invalid")
    return title


def _issue_description(value: Any) -> str:
    if not isinstance(value, str) or len(value) > 64 * 1024:
        raise StateError("GitHub issue description is invalid")
    return value.replace("\r\n", "\n").replace("\r", "\n").strip()


def _metadata_text(value: Any, label: str, limit: int) -> str:
    if not isinstance(value, str):
        raise StateError(f"issue metadata {label} must be a string")
    text = " ".join(value.split())
    if not text or len(text) > limit:
        raise StateError(f"issue metadata {label} is invalid")
    return text


def load_issue_metadata(issue_path: Path, issue: int) -> IssueMetadata | None:
    """Read the locally cached GitHub identity and optional issue content."""
    path = issue_path / "issue-metadata.json"
    if not os.path.lexists(path):
        return None
    try:
        value = _read_object(path, "issue metadata")
    except FileNotFoundError:
        return None
    except ConfigurationError as exc:
        raise StateError(str(exc)) from exc
    if value.get("schema_version") != 1 or value.get("issue") != issue or "milestone" not in value:
        raise StateError("issue metadata has invalid schema_version, issue, or milestone")
    repository = _metadata_text(value.get("repository"), "repository", 200)
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
        raise StateError("issue metadata repository must use owner/name")
    milestone = value["milestone"]
    if milestone is not None:
        milestone = _metadata_text(milestone, "milestone", 1024)
    title = value.get("title")
    if title is not None:
        title = _issue_title(title)
    body = value.get("body")
    if body is not None:
        body = _issue_description(body)
    return IssueMetadata(repository=repository, milestone=milestone, title=title, body=body)


def load_issue_milestone(issue_path: Path, issue: int) -> IssueMilestone:
    """Read optional GitHub milestone metadata from a resolved issue root."""
    metadata = load_issue_metadata(issue_path, issue)
    return (False, None) if metadata is None else (True, metadata.milestone)


def load_secrets(root: Path) -> dict[str, Any]:
    directory = discord_directory(root)
    if directory.parent.name == "connectors":
        parent = directory.parent
        if (parent.is_symlink() or not parent.is_dir() or parent.stat().st_mode & 0o077):
            raise ConfigurationError("connector directory must be private and real")
        if parent.parent.name == "integrations":
            integration = parent.parent
            if (integration.is_symlink() or not integration.is_dir()
                    or integration.stat().st_mode & 0o077):
                raise ConfigurationError("integration directory must be private and real")
    if directory.is_symlink() or not directory.is_dir():
        raise ConfigurationError("Discord secrets directory must be a real directory")
    if directory.stat().st_mode & 0o077:
        raise ConfigurationError("Discord secrets directory permissions are too broad; use mode 0700")
    path = directory / "secrets.json"
    value = _read_object(path, "Discord secrets")
    validate_secrets_value(value)
    mode = path.stat().st_mode & 0o777
    if mode & 0o077:
        raise ConfigurationError("Discord secrets permissions are too broad; use mode 0600")
    return value


def validate_secrets_value(value: dict[str, Any]) -> None:
    if set(value) != {"schema_version", "bot_token"} or value.get("schema_version") != 1:
        raise ConfigurationError("Discord secrets must contain only schema_version 1 and bot_token")
    _token(value.get("bot_token"))


def load_global_config(path: Path) -> dict[str, Any] | None:
    if not os.path.lexists(path):
        return None
    value = _read_object(path, "Discord publisher configuration")
    validate_global_config_value(value)
    return value


def validate_global_config_value(value: dict[str, Any]) -> None:
    allowed = {"schema_version", "enabled", "channel_id", "activity_muted"}
    if set(value) - allowed or value.get("schema_version") != 1:
        raise ConfigurationError("Discord publisher configuration has unsupported fields or schema_version")
    if type(value.get("enabled")) is not bool:
        raise ConfigurationError("Discord publisher configuration enabled must be boolean")
    if type(value.get("activity_muted", False)) is not bool:
        raise ConfigurationError("Discord publisher configuration activity_muted must be boolean")
    _snowflake(value.get("channel_id"), "channel id")


def _default_state(issue: int) -> dict[str, Any]:
    return {"schema_version": 1, "issue": issue}


def load_state(path: Path, issue: int) -> dict[str, Any]:
    if not os.path.lexists(path):
        return _default_state(issue)
    try:
        value = _read_object(path, "Discord publisher state")
    except ConfigurationError as exc:
        raise StateError(str(exc)) from exc
    allowed = {"schema_version", "issue", "issue_title", "issue_description", "intro_thread_id",
               "issue_instance_id", "pending_thread",
               "thread_lifecycle", "thread", "delivery", "pending_delivery", "skipped_activity"}
    if set(value) - allowed or value.get("schema_version") != 1 or value.get("issue") != issue:
        raise StateError("Discord publisher state has unsupported fields, schema_version, or issue")
    if "issue_title" in value and _issue_title(value["issue_title"]) != value["issue_title"]:
        raise StateError("Discord publisher state has invalid issue_title")
    if "issue_description" in value and _issue_description(value["issue_description"]) != value["issue_description"]:
        raise StateError("Discord publisher state has invalid issue_description")
    if "intro_thread_id" in value:
        try:
            _snowflake(value["intro_thread_id"], "intro thread id")
        except ConfigurationError as exc:
            raise StateError(str(exc)) from exc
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
    if value.get("thread_lifecycle") not in (None, "not-created", "deleted"):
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
    skipped = value.get("skipped_activity")
    if skipped is not None and (
        not isinstance(skipped, dict) or set(skipped) != {"last_sequence", "last_event_id"}
        or type(skipped.get("last_sequence")) is not int or skipped["last_sequence"] < 1
        or not isinstance(skipped.get("last_event_id"), str) or not skipped["last_event_id"]
    ):
        raise StateError("Discord publisher state has invalid skipped activity cursor")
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
        if event.get("outcome_status") is not None and (
                not isinstance(event["outcome_status"], str)
                or event["outcome_status"] not in {
                    "completed", "adopted", "incomplete", "input-required", "blocked"}):
            raise StateError("activity event has invalid outcome_status")
        try:
            validate_pull_request_url(event.get("pull_request_url"))
        except ValueError as exc:
            raise StateError(str(exc)) from exc


def delivery_key(event: dict[str, Any]) -> str:
    material = f"1\0{event['issue']}\0{event['session']}\0{event['event_id']}".encode("utf-8")
    return "ai-evo:event:" + hashlib.sha256(material).hexdigest()


def _inline(value: Any, limit: int) -> str:
    text = " ".join(str(value or "-").split()).replace("`", "'")
    return text[:limit]


def _bold_inline(value: Any, limit: int) -> str:
    text = _inline(value, limit * 2).replace("\\", "\\\\").replace("*", "\\*")
    return text[:limit]


def _issue_intro(issue: int, title: str, description: str,
                 metadata: IssueMetadata | None) -> list[str]:
    lines = [f"## Issue #{issue} · {_bold_inline(title, 300)}"]
    lines.append(description.strip() or "_No description._")
    lines.append(f"Issue: `#{issue}`")
    if metadata is not None:
        lines.append(f"Repository: `{_inline(metadata.repository, 200)}`")
        lines.append(f"GitHub: https://github.com/{metadata.repository}/issues/{issue}")
        lines.append("Milestone: none" if metadata.milestone is None
                     else f"Milestone: `{_inline(metadata.milestone, 300)}`")
    return lines


def format_issue_starter(issue: int, title: str, description: str,
                         metadata: IssueMetadata | None) -> str:
    lines = _issue_intro(issue, title, description, metadata)
    lines.append("Choose the conversation language with !language en|it (default: en).")
    lines.append("Choose the issue checkout with !context, then !context <id> before starting work.")
    prefix = lines[0] + "\n\n"
    suffix = "\n\n" + "\n".join(lines[2:])
    available = max(0, 2000 - len(prefix) - len(suffix))
    rendered_description = lines[1]
    if len(rendered_description) > available:
        rendered_description = rendered_description[:available - 1].rstrip() + "…"
    return prefix + rendered_description + suffix


def format_event(event: dict[str, Any], marker: str,
                 milestone: IssueMilestone = (False, None)) -> str:
    status = _inline(event["status"], 20)
    is_recipe_transition = (
        bool(event["recipe"]) and event.get("command") is None
        and event["activity"] == event["recipe"]
        and event["event_id"].endswith((":recipe:start", ":recipe:complete", ":recipe:failed", ":recipe:waiting"))
    )
    symbol = STATUS_SYMBOLS[event["status"]][int(is_recipe_transition)]
    activity = _bold_inline(event["activity"], 500)
    event_lines = [
        f"{symbol} Issue #{event['issue']} · **{activity}** · {status}",
    ]
    if event.get("outcome_status"):
        event_lines.append(f"Outcome: `{_inline(event['outcome_status'], 40)}`")
    if event.get("pull_request_url"):
        event_lines.append(f"Pull request: {event['pull_request_url']}")
    milestone_present, milestone_title = milestone
    if milestone_present:
        if milestone_title is None:
            event_lines.append("Milestone: none")
        else:
            event_lines.append(f"Milestone: `{_inline(milestone_title, 500)}`")
    if event["recipe"]:
        event_lines.append(f"Recipe: `{_inline(event['recipe'], 180)}`")
    if event.get("command"):
        event_lines.append(f"Command: `{_inline(event['command'], 180)}`")
    event_lines.extend((
        f"Session: `{_inline(event['session'], 260)}`",
        f"Recorded: `{_inline(event['recorded_at'], 40)}`",
    ))
    suffix = f"\n`{marker}`"
    available = 2000 - len(suffix)
    if available < 1:
        raise ValueError("delivery marker is too long")
    event_body = "\n".join(event_lines)
    body = event_body
    if len(body) > available:
        body = body[:available].rstrip()
    return body + suffix


def _thread_name(issue: int, title: str, instance_id: str) -> str:
    prefix = f"Issue #{issue} · "
    suffix = f" [{instance_id[:8]}]"
    title = _issue_title(title)
    available = 100 - len(prefix) - len(suffix)
    if len(title) > available:
        clipped = title[:available - 1].rstrip()
        word_boundary = clipped.rsplit(" ", 1)[0].rstrip() if " " in clipped else clipped
        if len(word_boundary) >= available // 2:
            clipped = word_boundary
        title = clipped + "…"
    return prefix + title + suffix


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
    try:
        return [(item.issue, item.path, item.active) for item in discover_issue_worklogs(root)]
    except WorklogLayoutError as exc:
        raise ConfigurationError(str(exc)) from exc


class DiscordPublisher:
    def __init__(self, work_root: Path, client: DiscordClient, *, title_resolver: IssueTitleResolver,
                 description_resolver: IssueDescriptionResolver | None = None,
                 reader: EventReader | None = None):
        self.root = work_root.resolve(strict=True)
        self.client = client
        self.title_resolver = title_resolver
        self.description_resolver = description_resolver or (lambda _issue: "")
        self.reader = reader or EventReader()
        self._archived_discovery_candidates: frozenset[int] | None = None

    @staticmethod
    def _new_report() -> dict[str, Any]:
        return {"schema_version": 1, "checked": 0, "sent": 0, "reconciled": 0,
                "threads_created": 0, "threads_reused": 0, "threads_adopted": 0,
                "threads_closed": 0, "threads_deleted": 0,
                "threads_reopened": 0, "threads_renamed": 0, "skipped": 0, "activity_skipped": 0,
                "errors": [], "actions": []}

    def process_once(self, *, only_issue: int | None = None) -> dict[str, Any]:
        report = self._new_report()
        if only_issue is not None and only_issue < 1:
            raise ValueError("issue must be positive")
        try:
            config = load_global_config(discord_directory(self.root) / "config.json")
        except (ConfigurationError, OSError) as exc:
            report["errors"].append({"location": "global", "error": str(exc)})
            config = None
        discovered = _discover(self.root)
        if only_issue is not None:
            discovered = [item for item in discovered if item[0] == only_issue]
            if not discovered:
                report["errors"].append({"issue": only_issue, "error": "issue worklog does not exist"})
                return report
        if config is not None:
            self._reconcile_untracked_archived(discovered, config["channel_id"], report)
        for issue, path, active in discovered:
            report["checked"] += 1
            try:
                self._process_issue(issue, path, active, config, report)
            except (PublisherError, DiscordClientError, OSError, ValueError) as exc:
                report["errors"].append({"issue": issue, "location": "active" if active else "archive",
                                         "error": str(exc)})
        return report

    def _reconcile_untracked_archived(self, discovered: list[tuple[int, Path, bool]],
                                      channel_id: str, report: dict[str, Any]) -> None:
        """Recover a unique managed thread for archived worklogs predating local state."""
        candidates: list[tuple[int, Path, dict[str, Any]]] = []
        for issue, path, active in discovered:
            if active:
                continue
            state_path = path / "discord" / "state.json"
            if not os.path.lexists(state_path):
                candidates.append((issue, path, _default_state(issue)))
                continue
            try:
                state = load_state(state_path, issue)
            except StateError:
                continue  # Normal issue processing reports the state error.
            if state.get("thread") is None and state.get("thread_lifecycle") == "not-created":
                candidates.append((issue, path, state))
        candidate_ids = frozenset(issue for issue, _path, _state in candidates)
        if candidate_ids == self._archived_discovery_candidates:
            return
        if not candidates:
            self._archived_discovery_candidates = candidate_ids
            return
        try:
            remote_threads = self.client.list_threads(channel_id)
        except (DiscordClientError, OSError, ValueError) as exc:
            report["errors"].append({"location": "thread-discovery", "error": str(exc)})
            return
        by_issue: dict[int, list[dict[str, Any]]] = {}
        for thread in remote_threads:
            name = thread.get("name")
            match = MANAGED_THREAD_NAME.fullmatch(name) if isinstance(name, str) else None
            if match:
                by_issue.setdefault(int(match.group(1)), []).append(thread)
        remaining: set[int] = set()
        for issue, issue_path, state in candidates:
            try:
                if not issue_path.is_dir() or not issue_path.is_relative_to(self.root / "archive"):
                    raise StateError("archived issue moved during Discord thread discovery")
                matches = by_issue.get(issue, [])
                if len(matches) > 1:
                    raise StateError(
                        f"multiple managed Discord threads match archived issue #{issue}; explicit recovery is required"
                    )
                discord_dir = issue_path / "discord"
                if os.path.lexists(discord_dir) and (discord_dir.is_symlink() or not discord_dir.is_dir()):
                    raise ConfigurationError("Discord issue directory must be a real directory")
                if not discord_dir.exists():
                    discord_dir.mkdir(mode=0o700)
                if matches:
                    state["thread"] = _thread_record(matches[0])
                    state.pop("thread_lifecycle", None)
                else:
                    state["thread_lifecycle"] = "not-created"
                    remaining.add(issue)
                atomic_write_json(discord_dir / "state.json", state)
                if matches:
                    report["threads_adopted"] += 1
                    report["actions"].append({"issue": issue, "action": "thread-adopted"})
            except (PublisherError, OSError, ValueError) as exc:
                remaining.add(issue)
                report["errors"].append({"issue": issue, "location": "archive", "error": str(exc)})
        self._archived_discovery_candidates = frozenset(remaining)

    def _process_issue(self, issue: int, issue_path: Path, active: bool,
                       config: dict[str, Any] | None, report: dict[str, Any]) -> None:
        discord_dir = issue_path / "discord"
        if os.path.lexists(discord_dir) and (discord_dir.is_symlink() or not discord_dir.is_dir()):
            raise ConfigurationError("Discord issue directory must be a real directory")
        state_path = discord_dir / "state.json"
        state_exists = os.path.lexists(state_path)
        if active:
            if config is not None and config.get("activity_muted") is True:
                state = load_state(state_path, issue)
                skipped = self._skip_activity(issue, issue_path, state_path, state, self.reader)
                report["activity_skipped"] += skipped
                report["skipped"] += 1
                return
            if config is None or config["enabled"] is not True:
                report["skipped"] += 1
                return
            if not discord_dir.exists():
                discord_dir.mkdir(mode=0o700)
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

    def _ensure_issue_title(self, issue: int, state_path: Path, state: dict[str, Any],
                            metadata: IssueMetadata | None = None) -> str:
        if "issue_title" not in state:
            state["issue_title"] = (
                metadata.title if metadata and metadata.title else _issue_title(self.title_resolver(issue))
            )
            atomic_write_json(state_path, state)
        return state["issue_title"]

    def _ensure_issue_description(self, issue: int, state_path: Path, state: dict[str, Any],
                                  metadata: IssueMetadata | None) -> str:
        if "issue_description" not in state:
            value = metadata.body if metadata and metadata.body is not None else self.description_resolver(issue)
            state["issue_description"] = _issue_description(value)
            atomic_write_json(state_path, state)
        return state["issue_description"]

    def _find_unique(self, channel_id: str, name: str) -> dict[str, Any] | None:
        matches = self.client.find_threads(channel_id, name)
        if len(matches) > 1:
            raise StateError(f"multiple Discord threads match the stable name {name!r}")
        return matches[0] if matches else None

    def _ensure_active_thread(self, issue: int, issue_path: Path, config: dict[str, Any],
                              state_path: Path, state: dict[str, Any], report: dict[str, Any],
                              metadata: IssueMetadata | None = None) -> dict[str, Any]:
        self._ensure_identity(issue, state_path, state)
        title = self._ensure_issue_title(issue, state_path, state, metadata)
        name = _thread_name(issue, title, state["issue_instance_id"])
        thread = state.get("thread")
        if thread is None:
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
                description = self._ensure_issue_description(issue, state_path, state, metadata)
                starter = format_issue_starter(issue, title, description, metadata)
                found = self.client.create_thread(intended["channel_id"], intended["name"], starter)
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
            thread = state["thread"]
        if thread["name"] != name:
            renamed = self.client.set_thread_name(thread["id"], name)
            state["thread"] = _thread_record(renamed)
            if state["thread"]["name"] != name:
                raise StateError("Discord did not confirm the issue thread title")
            atomic_write_json(state_path, state)
            report["threads_renamed"] += 1
            report["actions"].append({"issue": issue, "action": "thread-renamed"})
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
        deleted = self.client.delete_thread(thread["id"])
        state.pop("thread", None)
        state.pop("pending_thread", None)
        state.pop("pending_delivery", None)
        state["thread_lifecycle"] = "deleted"
        atomic_write_json(state_path, state)
        if deleted:
            report["threads_deleted"] += 1
            action = "thread-deleted"
        else:
            report["reconciled"] += 1
            action = "thread-deletion-reconciled"
        report["actions"].append({"issue": issue, "action": action})

    @staticmethod
    def _validate_cursor(events: list[dict[str, Any]], state: dict[str, Any]) -> int:
        delivery = state.get("delivery")
        skipped = state.get("skipped_activity")
        for label, cursor in (("delivery", delivery), ("skipped activity", skipped)):
            if cursor is not None:
                sequence = cursor["last_sequence"]
                if sequence > len(events) or events[sequence - 1]["event_id"] != cursor["last_event_id"]:
                    raise StateError(f"{label} cursor does not match the activity feed")
        return max(delivery["last_sequence"] if delivery else 0,
                   skipped["last_sequence"] if skipped else 0)

    @staticmethod
    def _skip_activity(issue: int, issue_path: Path, state_path: Path,
                       state: dict[str, Any], reader: EventReader) -> int:
        events = reader.read(issue_path / "activity" / "events.jsonl", issue)
        cursor = DiscordPublisher._validate_cursor(events, state)
        if cursor == len(events):
            return 0
        if not state_path.parent.exists():
            state_path.parent.mkdir(mode=0o700)
        state["skipped_activity"] = {"last_sequence": len(events),
                                     "last_event_id": events[-1]["event_id"]}
        state.pop("pending_delivery", None)
        atomic_write_json(state_path, state)
        return len(events) - cursor

    def _confirm(self, state_path: Path, state: dict[str, Any], event: dict[str, Any], message_id: str) -> None:
        try:
            message_id = _snowflake(message_id, "message id")
        except ConfigurationError as exc:
            raise StateError(str(exc)) from exc
        state["delivery"] = {"last_sequence": event["sequence"], "last_event_id": event["event_id"],
                             "last_message_id": message_id}
        if state.get("skipped_activity", {}).get("last_sequence", 0) < event["sequence"]:
            state.pop("skipped_activity", None)
        state.pop("pending_delivery", None)
        atomic_write_json(state_path, state)

    def _process_active(self, issue: int, issue_path: Path, config: dict[str, Any], state_path: Path,
                        state: dict[str, Any], report: dict[str, Any]) -> None:
        metadata = load_issue_metadata(issue_path, issue)
        thread = self._ensure_active_thread(issue, issue_path, config, state_path, state, report, metadata)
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
                message_id = self.client.send_message(
                    thread["id"], format_event(event, expected_key),
                )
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
    paths = [path for found, path, active in _discover(root) if found == issue and not active]
    if not paths:
        return False, "archived issue worklog does not exist"
    path = paths[0]
    discord_dir = path / "discord"
    state_path = discord_dir / "state.json"
    if not os.path.lexists(state_path):
        if load_global_config(discord_directory(root) / "config.json") is not None:
            return False, "Discord thread discovery has not been reconciled"
        return True, "no Discord thread was recorded"
    state = load_state(state_path, issue)
    thread = state.get("thread")
    if thread is None:
        if state.get("pending_thread"):
            return False, "Discord thread creation is not reconciled"
        if state.get("thread_lifecycle") == "deleted":
            return True, "Discord thread deletion is confirmed"
        return True, "no Discord thread was created"
    return False, "Discord thread deletion is not confirmed"


def validate_local_workspace(root: Path) -> dict[str, Any]:
    errors: list[dict[str, Any]] = []
    if os.path.lexists(root / "connectors") and os.path.lexists(root / "integrations/connectors"):
        errors.append({"location": "global", "error": "both old and new connector directories exist"})
    if os.path.lexists(root / "discord") and (os.path.lexists(root / "connectors/discord")
                                                  or os.path.lexists(root / "integrations/connectors/discord")):
        errors.append({"location": "global", "error": "both old and new Discord connector directories exist"})
    if os.path.lexists(root / "claude-activity") and os.path.lexists(root / "integrations/sessions/claude"):
        errors.append({"location": "global", "error": "both old and new Claude session directories exist"})
    if connector_identities_present(root):
        try:
            load_connector_identities(root)
        except ConversationError as exc:
            errors.append({"location": "global", "error": str(exc)})
    encrypted = discord_directory(root) / "config.json.enc"
    if os.path.lexists(encrypted) and not os.path.lexists(discord_directory(root) / "config.json"):
        errors.append({"location": "global", "error": "encrypted Discord configuration needs config decrypt"})
    try:
        config = load_global_config(discord_directory(root) / "config.json")
    except (ConfigurationError, OSError) as exc:
        errors.append({"location": "global", "error": str(exc)})
        config = None
    needs_secrets = bool(config and config["enabled"])
    checked = 0
    reader = EventReader()
    for issue, path, active in _discover(root):
        checked += 1
        try:
            discord_dir = path / "discord"
            if os.path.lexists(discord_dir) and (discord_dir.is_symlink() or not discord_dir.is_dir()):
                raise ConfigurationError("Discord issue directory must be a real directory")
            state_path = discord_dir / "state.json"
            state = load_state(state_path, issue) if os.path.lexists(state_path) else _default_state(issue)
            needs_secrets = needs_secrets or bool(state.get("thread"))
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


def activity_mute_status(root: Path) -> dict[str, Any]:
    config = load_global_config(discord_directory(root) / "config.json")
    if config is None:
        raise ConfigurationError("Discord publisher configuration is missing")
    return {"schema_version": 1, "activity_muted": config.get("activity_muted", False)}


def activity_delivery_status(root: Path, issue: int, event_id: str,
                             session: str | None = None) -> dict[str, Any]:
    """Report local evidence; never infer Discord delivery from configuration alone."""
    if type(issue) is not int or issue < 1 or not isinstance(event_id, str) or not event_id:
        raise ValueError("issue and event id are required")
    root = root.resolve(strict=True)
    try:
        location = locate_issue_worklog(root, issue)
    except WorklogLayoutError as exc:
        raise StateError(str(exc)) from exc
    path = location.path if location is not None else root / f"issue-{issue}"
    events = EventReader().read(path / "activity" / "events.jsonl", issue) if path.is_dir() else []
    matches = [item for item in events if item["event_id"] == event_id
               and (session is None or item["session"] == session)]
    if len(matches) > 1:
        raise StateError("event id is ambiguous; provide --session")
    event = matches[0] if matches else None
    config = load_global_config(discord_directory(root) / "config.json")
    discord_dir = discord_directory(root)
    lock_held = False
    if discord_dir.is_dir() and not discord_dir.is_symlink():
        fd = os.open(discord_dir, os.O_RDONLY | os.O_DIRECTORY)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                lock_held = True
        finally:
            os.close(fd)
    state = load_state(path / "discord" / "state.json", issue) if path.is_dir() else _default_state(issue)
    DiscordPublisher._validate_cursor(events, state)
    delivery, skipped = state.get("delivery"), state.get("skipped_activity")
    outcome = "not_recorded"
    if event is not None:
        seq = event["sequence"]
        if delivery and seq == delivery["last_sequence"]:
            outcome = "confirmed"
        elif skipped and seq <= skipped["last_sequence"]:
            outcome = "skipped_or_unknown"
        elif delivery and seq < delivery["last_sequence"]:
            outcome = "not_individually_confirmed"
        elif state.get("pending_delivery", {}).get("sequence") == seq:
            outcome = "pending_confirmation"
        else:
            outcome = "local_only"
    return {"schema_version": 1, "issue": issue, "event_id": event_id,
            "local_event": event is not None, "sequence": event["sequence"] if event else None,
            "publisher_configured": bool(config and config["enabled"]),
            "publisher_lock_held": lock_held,
            "activity_muted": config.get("activity_muted", False) if config else None,
            "delivery": outcome,
            "message_id": delivery["last_message_id"] if event and delivery
            and event["sequence"] == delivery["last_sequence"] else None}


def set_activity_mute(root: Path, muted: bool) -> dict[str, Any]:
    """Change the global activity switch without sending or losing local events."""
    with activity_control_lock(root):
        with activity_feed_lock(root):
            return _set_activity_mute_locked(root, muted)


def _set_activity_mute_locked(root: Path, muted: bool) -> dict[str, Any]:
    if type(muted) is not bool:
        raise ValueError("activity mute value must be boolean")
    config_path = discord_directory(root) / "config.json"
    config = load_global_config(config_path)
    if config is None:
        raise ConfigurationError("Discord publisher configuration is missing")
    current = config.get("activity_muted", False)
    if muted:
        config["activity_muted"] = True
        atomic_write_json(config_path, config)
    elif not current:
        return {"schema_version": 1, "activity_muted": False, "activity_skipped": 0}

    reader = EventReader()
    skipped = 0
    for issue, path, active in _discover(root):
        discord_dir = path / "discord"
        if os.path.lexists(discord_dir) and (discord_dir.is_symlink() or not discord_dir.is_dir()):
            raise ConfigurationError("Discord issue directory must be a real directory")
        state_path = discord_dir / "state.json"
        if not active and not os.path.lexists(state_path):
            continue
        state = load_state(state_path, issue)
        skipped += DiscordPublisher._skip_activity(issue, path, state_path, state, reader)

    if not muted:
        config["activity_muted"] = False
        atomic_write_json(config_path, config)
    return {"schema_version": 1, "activity_muted": muted, "activity_skipped": skipped}


@contextmanager
def activity_control_lock(root: Path) -> Iterator[None]:
    """Serialize a publisher pass with changes to the global activity switch."""
    directory = discord_directory(root)
    if directory.is_symlink() or not directory.is_dir():
        raise ConfigurationError("Discord configuration directory must be a real directory")
    descriptor = os.open(directory / ".activity-control.lock",
                         os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise ConfigurationError("Discord activity control lock must be a regular file")
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        os.close(descriptor)


@contextmanager
def activity_feed_lock(root: Path) -> Iterator[None]:
    """Pause local event appends for the short mute/unmute cursor update."""
    descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        os.close(descriptor)


@contextmanager
def publisher_lock(root: Path) -> Iterator[None]:
    directory = discord_directory(root)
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
