"""Preview and register existing GitHub issues from the project Discord thread."""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

from .connector_paths import discord_directory
from .conversation_identity import IdentityDirectory
from .conversation_models import ConversationError, InboundMessage, OutboundMessage
from .conversation_store import _private_directory, _read_json, _write_json, redact_text
from .discord_publisher import (ConfigurationError, DiscordPublisher, load_global_config,
                                load_state, publisher_lock)
from .worklog_paths import locate_issue_worklog


_COMMAND = re.compile(r"/(issue|import-issue) ([1-9][0-9]{0,17})\Z")


def _github_issue(repository: str, number: int) -> dict[str, Any]:
    environment = {key: value for key, value in os.environ.items()
                   if key not in {"GH_REPO", "GH_DEBUG", "DEBUG"}}
    environment.update(GH_HOST="github.com", GH_PROMPT_DISABLED="1", GH_PAGER="cat", PAGER="cat",
                       GH_NO_UPDATE_NOTIFIER="1", GIT_TERMINAL_PROMPT="0")
    try:
        result = subprocess.run(
            ["gh", "issue", "view", str(number), "--repo", repository,
             "--json", "number,title,body,url,state,assignees,milestone"],
            capture_output=True, text=True, timeout=60, check=False, env=environment)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ConversationError("GitHub issue lookup is unavailable.") from exc
    if result.returncode or len(result.stdout) > 256_000:
        raise ConversationError("Cannot read that GitHub issue; check its number and repository access.")
    try:
        value = json.loads(result.stdout)
    except ValueError as exc:
        raise ConversationError("GitHub returned an invalid issue.") from exc
    if (not isinstance(value, dict) or type(value.get("number")) is not int
            or value["number"] != number or not isinstance(value.get("title"), str)
            or not value["title"].strip() or len(value["title"]) > 1024
            or not isinstance(value.get("body"), str) or len(value["body"]) > 64 * 1024
            or value.get("url") != f"https://github.com/{repository}/issues/{number}"
            or value.get("state") not in {"OPEN", "CLOSED"}
            or not isinstance(value.get("assignees"), list)
            or any(not isinstance(item, dict) or not isinstance(item.get("login"), str)
                   for item in value["assignees"])
            or value.get("milestone") is not None and
            (not isinstance(value["milestone"], dict)
             or not isinstance(value["milestone"].get("title"), str))):
        raise ConversationError("GitHub returned an invalid issue.")
    return value


class ProjectIssueImportService:
    def __init__(self, worklog_root: Path, repository: str, identities_path: Path,
                 parent_id: str, discord_client: Any):
        self.root = worklog_root
        self.repository = repository
        self.identities_path = identities_path
        self.parent_id = parent_id
        self.client = discord_client

    def _reply(self, message: InboundMessage, body: str) -> OutboundMessage:
        return OutboundMessage(message.channel, "command_result", redact_text(body),
                               message.event_id + ":issue-import", message.event_id + ":issue-import")

    def handle(self, message: InboundMessage) -> list[OutboundMessage]:
        match = _COMMAND.fullmatch(message.text)
        if match is None:
            return []
        action, raw_number = match.groups()
        number = int(raw_number)
        developer = IdentityDirectory.load(self.identities_path).resolve(
            message.channel.adapter, message.external_user_id, self.repository)
        if action == "import-issue" and developer.role != "developer":
            raise ConversationError("Only a mapped developer may import an issue.")
        issue = _github_issue(self.repository, number)
        title, body = issue["title"], issue["body"]
        assignees = [item["login"] for item in issue["assignees"]]
        if action == "issue":
            description = body.strip() or "(empty)"
            if len(description) > 3000:
                description = description[:3000] + "…"
            return [self._reply(message, f"#{number} {title} ({issue['state']})\n"
                                f"{issue['url']}\nAssignees: {', '.join(assignees) or 'none'}\n\n"
                                f"{description}\n\nUse !import-issue {number} to create its Discord thread.")]

        config = load_global_config(discord_directory(self.root) / "config.json")
        if config is None or not config["enabled"] or config["channel_id"] != self.parent_id:
            raise ConversationError("Discord publisher is not enabled for this parent channel.")
        worklog = locate_issue_worklog(self.root, number)
        if worklog is not None and not worklog.active:
            raise ConversationError("This issue has an archived worklog; restore it before importing.")
        if worklog is None:
            path = self.root / f"issue-{number}"
            _private_directory(path)
        else:
            path = worklog.path
        metadata_path = path / "issue-metadata.json"
        if not os.path.lexists(metadata_path):
            _write_json(metadata_path, {
                "schema_version": 1, "issue": number, "repository": self.repository,
                "title": title, "body": body, "assignees": assignees,
                "milestone": (issue["milestone"]["title"] if issue["milestone"] else None),
            })
        else:
            from .conversation_identity import read_issue_assignees
            read_issue_assignees(path, number, self.repository)
            existing = _read_json(metadata_path, repair_permissions=True)
            missing = {}
            if "milestone" not in existing:
                missing["milestone"] = issue["milestone"]["title"] if issue["milestone"] else None
            if "assignees" not in existing:
                missing["assignees"] = assignees
            if missing:
                _write_json(metadata_path, {**existing, **missing})

        publisher = DiscordPublisher(self.root, self.client, title_resolver=lambda _number: title,
                                     description_resolver=lambda _number: body)
        try:
            with publisher_lock(self.root):
                report = publisher.process_once(only_issue=number)
        except ConfigurationError as exc:
            if str(exc) != "another Discord publisher is already running":
                raise
            # The running publisher owns the lock and will discover the new worklog.
            return [self._reply(message, f"Issue #{number} registered. The running Discord publisher "
                                f"will create or recover its thread: {issue['url']}")]
        if report["errors"]:
            raise ConversationError(f"Issue #{number} registered, but Discord thread creation failed: "
                                    f"{report['errors'][0]['error']}")
        state = load_state(path / "discord" / "state.json", number)
        thread = state.get("thread")
        if thread is None:
            raise ConversationError(f"Issue #{number} registered, but no Discord thread was created.")
        return [self._reply(message, f"Issue #{number} linked to Discord thread "
                            f"https://discord.com/channels/{message.channel.workspace_id}/{thread['id']} "
                            f"— {issue['url']}")]
