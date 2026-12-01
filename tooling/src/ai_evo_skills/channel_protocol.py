"""Provider-neutral outbound port for issue conversations."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from .conversation_models import OutboundMessage


@dataclass(frozen=True)
class DeliveryReceipt:
    message_ids: tuple[str, ...]


class ConversationSink(Protocol):
    adapter_id: str

    def send(self, message: OutboundMessage) -> DeliveryReceipt: ...
