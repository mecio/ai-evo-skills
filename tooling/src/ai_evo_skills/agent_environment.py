"""Environment isolation for short-lived conversation-origin AI processes."""
from __future__ import annotations

from collections.abc import Mapping


CODEX_TRANSIENT = frozenset({
    "CODEX_CI", "CODEX_SANDBOX_NETWORK_DISABLED", "CODEX_SESSION_ID",
    "CODEX_THREAD_ID", "CODEX_TOOL_CALL_ID",
})


def agent_subprocess_environment(provider: str, source: Mapping[str, str]) -> dict[str, str]:
    result = dict(source)
    result.pop("AI_EVO_EXECUTION_SCOPE", None)
    if provider == "codex":
        for name in CODEX_TRANSIENT:
            result.pop(name, None)
    return result
