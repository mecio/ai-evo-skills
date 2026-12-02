"""Local identity mapping and issue-scoped authorization for external channels."""
from __future__ import annotations

import json
import re
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .conversation_models import ConversationError


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ConversationError("duplicate identity or issue metadata field")
        result[key] = value
    return result


LOGIN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?\Z")
DEVELOPER_ID = re.compile(r"[a-z][a-z0-9-]{0,63}\Z")
REPOSITORY = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")


@dataclass(frozen=True)
class Developer:
    developer_id: str
    display_name: str
    github_login: str
    git_emails: tuple[str, ...]
    git_names: tuple[str, ...]
    external_accounts: tuple[tuple[str, str], ...]
    role: str
    enabled: bool
    can_create_issue: bool
    repository_allowlist: tuple[str, ...]

    def may_access(self, repository: str) -> bool:
        return self.enabled and repository in self.repository_allowlist


def _list_of_strings(value: object, label: str) -> tuple[str, ...]:
    if not isinstance(value, list) or any(not isinstance(item, str) or not item or item.strip() != item
                                          for item in value):
        raise ConversationError(f"invalid {label}")
    if len(set(value)) != len(value):
        raise ConversationError(f"duplicate {label}")
    return tuple(value)


def _record(value: object) -> Developer:
    if not isinstance(value, dict) or set(value) != {
        "developer_id", "display_name", "github_login", "git_emails", "git_names",
        "external_accounts", "role", "enabled", "can_create_issue", "repository_allowlist",
    }:
        raise ConversationError("invalid identity record fields")
    developer_id, login = value["developer_id"], value["github_login"]
    if not isinstance(developer_id, str) or not DEVELOPER_ID.fullmatch(developer_id):
        raise ConversationError("invalid developer_id")
    if (not isinstance(login, str) or len(login) > 39 or not LOGIN.fullmatch(login)
            or not isinstance(value["display_name"], str) or not value["display_name"].strip()):
        raise ConversationError("invalid identity name or GitHub login")
    if (not isinstance(value["role"], str) or value["role"] not in {"developer", "observer"}
            or type(value["enabled"]) is not bool or type(value["can_create_issue"]) is not bool):
        raise ConversationError("invalid identity role or flags")
    emails = _list_of_strings(value["git_emails"], "git_emails")
    names = _list_of_strings(value["git_names"], "git_names")
    repositories = _list_of_strings(value["repository_allowlist"], "repository_allowlist")
    if not repositories or any(not REPOSITORY.fullmatch(item) for item in repositories):
        raise ConversationError("invalid repository_allowlist")
    accounts = value["external_accounts"]
    if not isinstance(accounts, list) or not accounts:
        raise ConversationError("external_accounts must be nonempty")
    parsed: list[tuple[str, str]] = []
    for account in accounts:
        if not isinstance(account, dict) or set(account) != {"adapter", "external_user_id"}:
            raise ConversationError("invalid external account")
        adapter, external_id = account["adapter"], account["external_user_id"]
        if (not isinstance(adapter, str) or not re.fullmatch(r"[a-z][a-z0-9-]{0,31}", adapter)
                or not isinstance(external_id, str) or not 1 <= len(external_id) <= 128
                or external_id.strip() != external_id):
            raise ConversationError("invalid external account")
        parsed.append((adapter, external_id))
    if len(set(parsed)) != len(parsed):
        raise ConversationError("duplicate external account")
    return Developer(developer_id, value["display_name"], login, emails, names, tuple(parsed), value["role"],
                     value["enabled"], value["can_create_issue"], repositories)


class IdentityDirectory:
    def __init__(self, developers: tuple[Developer, ...]):
        self.developers = developers
        self.by_account: dict[tuple[str, str], Developer] = {}
        self.by_github: dict[str, Developer] = {}
        self.by_git_email: dict[str, Developer] = {}
        self.by_developer: dict[str, Developer] = {}
        seen_ids: set[str] = set()
        for developer in developers:
            login = developer.github_login.casefold()
            if developer.developer_id in seen_ids or login in self.by_github:
                raise ConversationError("duplicate developer or GitHub login")
            seen_ids.add(developer.developer_id)
            self.by_developer[developer.developer_id] = developer
            self.by_github[login] = developer
            for account in developer.external_accounts:
                if account in self.by_account:
                    raise ConversationError("external account maps to multiple developers")
                self.by_account[account] = developer
            for email in developer.git_emails:
                normalized = email.casefold()
                if normalized in self.by_git_email:
                    raise ConversationError("Git email maps to multiple developers")
                self.by_git_email[normalized] = developer

    @classmethod
    def load(cls, path: Path) -> "IdentityDirectory":
        if path.name == "identities.json" and path.parent.name == "conversations":
            from .connector_identities import connector_identities_present, load_connector_identities
            root = path.parent.parent
            if connector_identities_present(root):
                return load_connector_identities(root)
        directory = path.parent
        try:
            parent_mode = directory.lstat().st_mode
            metadata = path.lstat()
            if not stat.S_ISDIR(parent_mode) or stat.S_ISLNK(parent_mode) or parent_mode & 0o077:
                raise ConversationError("identity directory must be private and real")
            if not stat.S_ISREG(metadata.st_mode) or metadata.st_mode & 0o077 or metadata.st_size > 128 * 1024:
                raise ConversationError("identity file must be private, regular and small")
            value: Any = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_object)
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise ConversationError("cannot read identity file") from exc
        if (not isinstance(value, dict) or set(value) != {"schema_version", "identities"}
                or type(value["schema_version"]) is not int or value["schema_version"] != 1):
            raise ConversationError("invalid identity file schema")
        identities = value["identities"]
        if not isinstance(identities, list):
            raise ConversationError("identities must be a list")
        return cls(tuple(_record(item) for item in identities))

    def resolve(self, adapter: str, external_user_id: str, repository: str) -> Developer:
        developer = (self.by_git_email.get(external_user_id.casefold()) if adapter == "cli"
                     else self.by_account.get((adapter, external_user_id)))
        if developer is None:
            raise ConversationError("unknown account")
        if not developer.enabled:
            raise ConversationError("disabled account")
        if repository not in developer.repository_allowlist:
            raise ConversationError("repository not allowed")
        return developer

    def assignee(self, developer: Developer, metadata: dict[str, Any]) -> bool:
        if developer.role != "developer":
            return False
        raw = metadata.get("assignees")
        if raw is None:
            return False  # Legacy metadata requires an explicit manual migration.
        if not isinstance(raw, list) or any(not isinstance(item, str) or not LOGIN.fullmatch(item) for item in raw):
            raise ConversationError("invalid local Assignee metadata")
        if len({item.casefold() for item in raw}) != len(raw):
            raise ConversationError("duplicate local Assignee")
        return developer.github_login.casefold() in {item.casefold() for item in raw}

    @staticmethod
    def can_create(developer: Developer) -> bool:
        return developer.role == "developer" and developer.can_create_issue and developer.enabled


def read_issue_assignees(issue_path: Path, issue: int, repository: str | None = None) -> dict[str, Any]:
    """Read the project's one-time GitHub snapshot, including manual local edits.

    The legacy absence of the field is intentionally distinct from an empty
    list, although both deny issue control.
    """
    path = issue_path / "issue-metadata.json"
    try:
        metadata = path.lstat()
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > 128 * 1024:
            raise ConversationError("issue metadata must be a regular file")
        value = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_object)
    except FileNotFoundError as exc:
        raise ConversationError("issue metadata is missing") from exc
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ConversationError("cannot read issue metadata") from exc
    if (not isinstance(value, dict) or type(value.get("schema_version")) is not int or value.get("schema_version") != 1
            or value.get("issue") != issue or not isinstance(value.get("repository"), str)
            or not REPOSITORY.fullmatch(value["repository"])
            or repository is not None and value["repository"] != repository):
        raise ConversationError("issue metadata does not match this issue and repository")
    assignees = value.get("assignees")
    if assignees is not None:
        if (not isinstance(assignees, list)
                or any(not isinstance(item, str) or len(item) > 39 or not LOGIN.fullmatch(item)
                       for item in assignees)
                or len({item.casefold() for item in assignees}) != len(assignees)):
            raise ConversationError("invalid local Assignee metadata")
    return value
