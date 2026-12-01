"""Provider-neutral, versioned messages for issue conversations."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime
import hashlib
import json
from typing import Any


class ConversationError(ValueError):
    """An inbound message or local conversation record is invalid."""


def _identifier(value: object, label: str) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= 128 or value.strip() != value:
        raise ConversationError(f"invalid {label}")
    if any(ord(char) < 33 or ord(char) == 127 for char in value):
        raise ConversationError(f"invalid {label}")
    return value


def _time(value: object) -> str:
    if not isinstance(value, str) or len(value) > 64:
        raise ConversationError("invalid received_at")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ConversationError("invalid received_at") from exc
    if parsed.tzinfo is None:
        raise ConversationError("received_at must include a timezone")
    return value


@dataclass(frozen=True)
class ChannelRef:
    adapter: str
    conversation_id: str
    workspace_id: str | None = None
    parent_id: str | None = None
    schema_version: int = 1

    def __post_init__(self) -> None:
        if type(self.schema_version) is not int or self.schema_version != 1:
            raise ConversationError("unsupported channel reference version")
        _identifier(self.adapter, "adapter")
        _identifier(self.conversation_id, "conversation_id")
        for label in ("workspace_id", "parent_id"):
            value = getattr(self, label)
            if value is not None:
                _identifier(value, label)

    @property
    def channel_key(self) -> str:
        # One Discord thread belongs to one issue; CLI is the other channel.
        return self.adapter


@dataclass(frozen=True)
class InboundMessage:
    channel: ChannelRef
    message_id: str
    external_user_id: str
    text: str
    received_at: str
    reply_to: str | None = None
    attachments: tuple[dict[str, Any], ...] = ()
    schema_version: int = 1
    language: str = "en"

    def __post_init__(self) -> None:
        if type(self.schema_version) is not int or self.schema_version != 1:
            raise ConversationError("unsupported inbound message version")
        if self.language not in {"en", "it"}:
            raise ConversationError("unsupported conversation language")
        _identifier(self.message_id, "message_id")
        _identifier(self.external_user_id, "external_user_id")
        _time(self.received_at)
        if self.reply_to is not None:
            _identifier(self.reply_to, "reply_to")
        if not isinstance(self.text, str) or len(self.text) > 16_000 or "\x00" in self.text:
            raise ConversationError("invalid inbound text")
        if self.attachments:
            raise ConversationError("attachments are not supported")

    @property
    def event_id(self) -> str:
        raw = json.dumps([self.channel.adapter, self.channel.conversation_id, self.message_id],
                         ensure_ascii=False, separators=(",", ":"))
        return "inbound:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


OUTBOUND_KINDS = frozenset({
    "activity", "assistant_response", "input_request", "approval_request", "workflow_result",
    "pull_request_created", "command_result", "error", "handoff_request", "handoff_result",
})


@dataclass(frozen=True)
class OutboundMessage:
    channel: ChannelRef
    kind: str
    text: str
    correlation_id: str
    idempotency_key: str
    links: tuple[str, ...] = ()
    actions: tuple[dict[str, Any], ...] = ()
    schema_version: int = 1

    def __post_init__(self) -> None:
        if (type(self.schema_version) is not int or self.schema_version != 1
                or not isinstance(self.kind, str) or self.kind not in OUTBOUND_KINDS):
            raise ConversationError("invalid outbound message kind or version")
        if not isinstance(self.text, str) or not self.text or len(self.text) > 64_000:
            raise ConversationError("invalid outbound text")
        _identifier(self.correlation_id, "correlation_id")
        _identifier(self.idempotency_key, "idempotency_key")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
