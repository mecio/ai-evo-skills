"""Discord transport for normalized issue conversation messages."""
from __future__ import annotations

import hashlib
import re
from typing import Any

from .channel_protocol import DeliveryReceipt
from .conversation_models import ChannelRef, ConversationError, InboundMessage, OutboundMessage
from .discord_client import DiscordRestClient
from .conversation_help import COMMAND_HELP


_COMMAND_NAMES = "|".join(re.escape(name) for name in (*COMMAND_HELP, "choose", "clarify", "discuss-choice", "confirm-wip", "confirm-catalog", "choose-context", "confirm-draft", "confirm-create"))
_COMMAND = re.compile(rf"^!\s*({_COMMAND_NAMES})(?=\s|$)")
_DISPLAY_COMMAND = re.compile(rf"(?<![A-Za-z0-9_])/({_COMMAND_NAMES})\b")
PROJECT_IMPORT_ACTION = re.compile(r"!import-issue [1-9][0-9]{0,17}\Z")
PROJECT_TOOLBAR_COMMANDS = frozenset({
    "!issues", "!overview", "!usage", "!switch-ai-core", "!switch-ai-catalog", "!switch-ai-core codex", "!switch-ai-core claude", "!switch-ai-catalog codex", "!switch-ai-catalog claude", "!context", "!skill recipe", "!skill cmd",
    "!status", "!new-issue", "!reconcile-issue", "!help", "!language it", "!language en",
})
ISSUE_TOOLBAR_CATEGORIES = {
    "status": ("Stato", "Status", ("!status", "!progress", "!progressbar", "!investigate-error")),
    "plan": ("Piano", "Plan", ("!plan-info", "!plan-progress", "!approve-plan", "!revise-plan", "!sync-base", "!context", "!refine")),
    "execution": ("Esecuzione", "Execution", ("!run", "!resume", "!stop", "!take", "!oppose", "!adopt-wip", "!rebase-branch", "!skill recipe", "!skill cmd")),
    "settings": ("Impostazioni", "Settings", ("!autopilot status", "!autopilot enable", "!autopilot disable", "!switch-ai-catalog", "!language it", "!language en", "!help")),
}
ISSUE_TOOLBAR_COMMANDS = tuple(command for _, _, commands in ISSUE_TOOLBAR_CATEGORIES.values() for command in commands)
ISSUE_TOOLBAR_NAVIGATION = frozenset({"!toolbar", *(f"!toolbar {category}" for category in ISSUE_TOOLBAR_CATEGORIES)})
_KIND_SYMBOL = {
    "activity": "🔵", "assistant_response": "🔵", "command_result": "🔵",
    "workflow_result": "🟦", "handoff_result": "🟦",
    "input_request": "🟣", "approval_request": "🟣", "handoff_request": "🟣",
    "pull_request_created": "🟢", "error": "🔴",
}


def discord_command_text(content: str) -> str:
    """Normalize Discord text commands without changing ordinary messages."""
    normalized = _COMMAND.sub(r"/\1", content, count=1)
    if normalized == content:
        normalized = re.sub(r"^!([a-z][a-z0-9-]{2,127})( --help)?$", r"/\1\2", content, count=1)
    return normalized


def _discord_command_display(content: str) -> str:
    return _DISPLAY_COMMAND.sub(r"!\1", content)


def is_user_message(raw: dict[str, Any]) -> bool:
    # Discord attributes pin notifications to the user who triggered them.
    return raw.get("type", 0) in (0, 19)  # DEFAULT and REPLY


def normalize_discord_message(raw: dict[str, Any], *, parent_id: str, guild_id: str,
                              bot_user_id: str, allow_parent: bool = False) -> InboundMessage | None:
    if not isinstance(raw, dict) or raw.get("guild_id") != guild_id:
        return None
    if not is_user_message(raw):
        return None
    if raw.get("channel_id") == parent_id and not allow_parent:
        return None
    author = raw.get("author")
    if not isinstance(author, dict) or author.get("bot") is True or author.get("id") == bot_user_id:
        return None
    if raw.get("webhook_id") is not None:
        return None
    attachments = raw.get("attachments", [])
    if attachments:
        raise ConversationError("Discord attachments are not supported")
    channel = ChannelRef("discord", str(raw.get("channel_id", "")),
                         workspace_id=guild_id, parent_id=parent_id)
    content = raw.get("content", "")
    return InboundMessage(channel, str(raw.get("id", "")), str(author.get("id", "")),
                          discord_command_text(content) if isinstance(content, str) else content,
                          raw.get("timestamp", ""),
                          reply_to=(str(raw["message_reference"]["message_id"])
                          if isinstance(raw.get("message_reference"), dict)
                          and raw["message_reference"].get("message_id") else None))


def render_parts(message: OutboundMessage) -> list[tuple[str, str]]:
    digest = hashlib.sha256(message.idempotency_key.encode("utf-8")).hexdigest()[:24]
    # Reserve enough space for the part index and a visible delivery marker.
    width = 1800
    text = _KIND_SYMBOL[message.kind] + " " + _discord_command_display(message.text) + (
        "\n" + "\n".join(message.links) if message.links else "")
    pieces: list[str] = []
    while text:
        if len(text) <= width:
            pieces.append(text)
            break
        cut = text.rfind("\n\n", 0, width)
        if cut >= width // 2:
            cut += 1
        else:
            cut = max(text.rfind("\n", 0, width), text.rfind(" ", 0, width))
        if cut < width // 2:
            cut = width
        pieces.append(text[:cut].rstrip())
        text = text[cut:].lstrip()
    rendered: list[tuple[str, str]] = []
    for index, piece in enumerate(pieces, 1):
        marker = f"[ai-evo:conversation:{digest}:{index}/{len(pieces)}]"
        prefix = f"({index}/{len(pieces)}) " if len(pieces) > 1 else ""
        content = prefix + piece + "\n" + marker
        if len(content) > 2000:
            raise ConversationError("Discord message part exceeds limit")
        rendered.append((content, marker))
    return rendered


class DiscordConversationSink:
    adapter_id = "discord"

    def __init__(self, client: DiscordRestClient, *, bot_user_id: str | None = None):
        self.client = client
        self.bot_user_id = bot_user_id

    def _find(self, channel_id: str, marker: str) -> str | None:
        if self.bot_user_id is None:
            return self.client.find_message(channel_id, marker, None)
        return self.client.find_message(channel_id, marker, None,
                                        expected_author_id=self.bot_user_id)

    def send(self, message: OutboundMessage) -> DeliveryReceipt:
        if message.channel.adapter != self.adapter_id:
            raise ConversationError("Discord sink received another channel")
        ids: list[str] = []
        parts = render_parts(message)
        components = None
        if message.actions:
            if len(message.actions) > 25:
                raise ConversationError("Discord supports at most 25 buttons")
            buttons = []
            for action in message.actions:
                label, command = action.get("label"), action.get("command")
                if (not isinstance(label, str) or not 1 <= len(label) <= 80
                        or not isinstance(command, str) or not (
                            re.fullmatch(
                                r"!(?:(?:choose|clarify) [0-9a-f]{16} [a-z][a-z0-9_-]{0,31}|discuss-choice [0-9a-f]{16})",
                                command) or re.fullmatch(
                                r"!revise-plan(?: (?:confirm|choices (?:context|execution_mode|workspace_mode|base_branch) [1-9][0-9]{0,3}|(?:pick|confirm-pick) [0-9a-f]{16} (?:context|execution_mode|workspace_mode|base_branch) [1-9][0-9]{0,4} [0-9a-f]{12}))?",
                                command) or re.fullmatch(r"!approve-plan [0-9a-f]{64}", command)
                                or re.fullmatch(r"!confirm-catalog [0-9a-f]{32} [a-z][a-z0-9_-]{0,31}", command)
                                or re.fullmatch(r"!confirm-(?:draft|create) [0-9a-f]{64}", command)
                                or command == "!reconcile-issue"
                                or re.fullmatch(r"!confirm-wip [0-9a-f]{32} (?:yes|no)", command)
                                or re.fullmatch(r"!run supervised-(?:local|branch-only|draft-prs)", command)
                                or re.fullmatch(r"!switch-ai-catalog (?:codex|claude)", command)
                                or re.fullmatch(r"!choose-context [0-9a-f]{32} [1-9][0-9]{0,3}", command)
                                or PROJECT_IMPORT_ACTION.fullmatch(command)
                                or re.fullmatch(r"!resolve-error [0-9a-f]{24} (?:preview|yes|no)", command)
                                or command in ISSUE_TOOLBAR_NAVIGATION
                                or command in PROJECT_TOOLBAR_COMMANDS or command in ISSUE_TOOLBAR_COMMANDS)):
                    raise ConversationError("invalid Discord decision action")
                style = action.get("style", 2 if command.startswith("!discuss-choice") else 1)
                if type(style) is not int or style not in (1, 2, 3, 4):
                    raise ConversationError("invalid Discord button style")
                buttons.append({"type": 2, "style": style,
                                "label": label, "custom_id": "ai-evo:command:" + command})
            components = [{"type": 1, "components": buttons[index:index + 5]}
                          for index in range(0, len(buttons), 5)]
        for index, (content, marker) in enumerate(parts):
            found = self._find(message.channel.conversation_id, marker)
            if found is None:
                try:
                    if components is not None and index == len(parts) - 1:
                        found = self.client.send_message(message.channel.conversation_id, content,
                                                         components=components)
                    else:
                        found = self.client.send_message(message.channel.conversation_id, content)
                except Exception:
                    # The POST may have succeeded before its response was lost.
                    found = self._find(message.channel.conversation_id, marker)
                    if found is None:
                        raise
            ids.append(found)
        return DeliveryReceipt(tuple(ids))
