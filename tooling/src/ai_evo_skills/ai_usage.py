"""Read an authenticated AI provider's current allowance without starting an AI turn."""
from __future__ import annotations

import json
import re
import selectors
import shutil
import subprocess
import time
from datetime import datetime, timezone
from typing import Any


def codex_rate_limits(timeout: float = 6.0) -> dict[str, Any] | None:
    """Query the installed Codex app-server for the current account rate limits."""
    executable = shutil.which("codex")
    if executable is None:
        return None
    try:
        process = subprocess.Popen(
            [executable, "app-server", "--stdio"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
        )
    except OSError:
        return None
    assert process.stdin is not None and process.stdout is not None
    selector = selectors.DefaultSelector()
    deadline = time.monotonic() + timeout
    try:
        selector.register(process.stdout, selectors.EVENT_READ)
        process.stdin.write(json.dumps({
            "id": 1, "method": "initialize", "params": {
                "clientInfo": {"name": "ai-evo-skills", "version": "1"},
                "capabilities": {"experimentalApi": True},
            },
        }) + "\n")
        process.stdin.flush()
        requested = False
        while time.monotonic() < deadline:
            if not selector.select(max(0.0, deadline - time.monotonic())):
                break
            line = process.stdout.readline()
            if not line:
                break
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(message, dict):
                continue
            if message.get("id") == 1 and not requested:
                process.stdin.write(json.dumps({
                    "id": 2, "method": "account/rateLimits/read", "params": {
                        "skipResetCreditsDetail": True,
                        "supportsLunaReserveFallback": False,
                    },
                }) + "\n")
                process.stdin.flush()
                requested = True
            elif message.get("id") == 2 and isinstance(message.get("result"), dict):
                return message["result"]
        return None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    finally:
        selector.close()
        if process.poll() is None:
            process.terminate()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=2)
        process.stdin.close()
        process.stdout.close()


def usage_status(adapter: str, *, italian: bool) -> str:
    """Describe the remaining allowance only when the provider exposes a real value."""
    if adapter == "claude":
        return claude_usage_status(italian=italian)
    if adapter != "codex":
        return ("Residuo d'uso non disponibile per questo adapter."
                if italian else "Remaining usage is unavailable for this adapter.")
    snapshot = codex_rate_limits()
    limits = snapshot.get("rateLimits") if isinstance(snapshot, dict) else None
    primary = limits.get("primary") if isinstance(limits, dict) else None
    used = primary.get("usedPercent") if isinstance(primary, dict) else None
    if isinstance(used, bool) or not isinstance(used, (int, float)) or not 0 <= used <= 100:
        return ("Codex: residuo d'uso non disponibile dall'account o dal CLI installato."
                if italian else "Codex: remaining usage is unavailable from the account or installed CLI.")
    remaining = 100 - used
    result = (f"Codex: {remaining:g}% di utilizzo rimanente"
              if italian else f"Codex: {remaining:g}% usage remaining")
    reset = primary.get("resetsAt")
    if type(reset) is int:
        try:
            at = datetime.fromtimestamp(reset, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        except (OverflowError, OSError, ValueError):
            pass
        else:
            result += f" · {'si rinnova' if italian else 'resets'} {at}"
    return result


_CLAUDE_LIMIT = re.compile(
    r"^Current ([^:\n]+):\s*(\d{1,3}(?:\.\d+)?)% used"
    r"(?:\s*·\s*resets (.+))?$", re.I)


def claude_usage_status(*, italian: bool) -> str:
    """Read Claude's local /usage command and retain only allowance lines."""
    unavailable = ("Claude: residuo d'uso non disponibile dal CLI installato."
                   if italian else "Claude: remaining usage is unavailable from the installed CLI.")
    executable = shutil.which("claude")
    if executable is None:
        return unavailable
    try:
        process = subprocess.run(
            [executable, "-p", "/usage", "--output-format", "json"],
            capture_output=True, text=True, timeout=15, check=False,
        )
        if process.returncode:
            return unavailable
        data = json.loads(process.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return unavailable
    if (not isinstance(data, dict) or data.get("local_command") != "usage"
            or data.get("is_error") is not False or not isinstance(data.get("result"), str)):
        return unavailable
    lines = []
    for raw in data["result"].splitlines():
        match = _CLAUDE_LIMIT.fullmatch(raw.strip())
        if match is None:
            continue
        label, used_text, reset = match.groups()
        used = float(used_text)
        if used > 100:
            continue
        remaining = 100 - used
        if italian:
            name = {"session": "sessione corrente", "week (all models)":
                    "settimana corrente (tutti i modelli)"}.get(label.casefold(), label)
            line = f"{name}: {remaining:g}% rimanente"
        else:
            line = f"{label}: {remaining:g}% remaining"
        if reset:
            line += f" · {'si rinnova' if italian else 'resets'} {reset}"
        lines.append(line)
        if len(lines) == 6:
            break
    return "Claude:\n" + "\n".join(lines) if lines else unavailable
