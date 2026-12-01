"""Language selection for replies sent through conversation adapters."""
from __future__ import annotations

from . import conversation_language_en, conversation_language_it


def translate(text: str, language: str) -> str:
    if language == "it":
        return conversation_language_it.render(text)
    if language == "en":
        return conversation_language_en.render(text)
    raise ValueError("unsupported conversation language")
