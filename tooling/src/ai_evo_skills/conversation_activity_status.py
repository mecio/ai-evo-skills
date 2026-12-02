"""Read-only activity evidence for an issue conversation status reply."""
from __future__ import annotations

import json
import re
import stat
from pathlib import Path

from .discord_publisher import EventReader, PublisherError


def _label(value: str) -> str:
    normalized = " ".join(value.split())
    return normalized if len(normalized) <= 120 else normalized[:119].rstrip() + "…"


def _small_object(path: Path) -> dict | None:
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > 64 * 1024:
            return None
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else None
    except (OSError, ValueError, UnicodeError):
        return None


def _supervisor_status(root: Path, issue: int, language: str) -> tuple[str | None, str]:
    """Use the supervisor assignment and its diagnostic, never the activity feed, for interruption."""
    issue_root = root / f"issue-{issue}"
    supervisor_root = issue_root / "supervisor"
    if issue_root.is_symlink() or supervisor_root.is_symlink():
        return None, ""
    state = _small_object(supervisor_root / "state.json")
    if state is None or state.get("schema_version") != 1 or state.get("issue") != issue:
        return None, ""
    status = state.get("status")
    if status not in {"active", "interrupted", "released", "completed"}:
        return None, ""
    run_id = state.get("current_assignment")
    if not isinstance(run_id, str) or re.fullmatch(r"run-[0-9]{3,}", run_id) is None:
        return None, ""
    profile = state.get("profile")
    profile_label = f"; {profile}" if profile in {
        "supervised-local", "supervised-branch-only", "supervised-draft-prs"} else ""
    when = state.get("updated_at")
    english = language == "en"
    when_label = ((f" at {_label(when)}" if english else f" alle {_label(when)}")
                  if isinstance(when, str) and when else "")
    if status == "interrupted":
        run_root = supervisor_root / "runs" / run_id
        assignment = (_small_object(run_root / "assignment.json")
                      if not (run_root.parent.is_symlink() or run_root.is_symlink()) else None)
        turn_id = (assignment.get("turn_id") if assignment and assignment.get("schema_version") == 1
                   and assignment.get("issue") == issue else None)
        artifact_root = issue_root / "conversations" / "artifacts"
        diagnostic = (_small_object(artifact_root / turn_id / "diagnostic.json")
                      if isinstance(turn_id, str) and re.fullmatch(r"[0-9a-f]{32}", turn_id)
                      and not any(path.is_symlink() for path in (
                          artifact_root.parent, artifact_root, artifact_root / turn_id)) else None)
        timed_out = diagnostic is not None and diagnostic.get("code") == "execution-timeout"
        if english:
            reason = "execution timed out" if timed_out else "turn stopped or crashed"
            line = f"- 🔴 Supervisor: interrupted ({reason}){when_label}{profile_label}."
        else:
            reason = "timeout dell'esecuzione" if timed_out else "turno fermato o terminato in errore"
            line = f"- 🔴 Supervisor: interrotto ({reason}){when_label}{profile_label}."
        return status, line
    label = ({"active": "active", "released": "paused", "completed": "completed"} if english else
             {"active": "attivo", "released": "in pausa", "completed": "completato"})[status]
    icon = "🟡" if status == "active" else "🟣" if status == "released" else "🟢"
    return status, f"- {icon} Supervisor: {label}{when_label}{profile_label}."


def _activity_progress(events: list[dict]) -> tuple[dict | None, dict | None]:
    open_recipes: dict[str, dict] = {}
    open_steps: dict[tuple[str, str], dict] = {}
    last_note: dict | None = None
    for event in events:
        session, activity, status = event["session"], event["activity"], event["status"]
        event_id = event["event_id"]
        if event_id == f"{session}:recipe:start" and status == "started":
            open_recipes[session] = event
        elif event_id in {f"{session}:recipe:complete", f"{session}:recipe:failed"}:
            open_recipes.pop(session, None)
            for key in list(open_steps):
                if key[0] == session:
                    del open_steps[key]
        elif event_id == f"{session}:step:{activity}:started" and status == "started":
            open_steps[(session, activity)] = event
        elif event_id in {f"{session}:step:{activity}:completed", f"{session}:step:{activity}:failed"}:
            open_steps.pop((session, activity), None)
        else:
            last_note = event
    open_event = max(open_steps.values(), key=lambda event: event["sequence"], default=None)
    if open_event is None:
        open_event = max(open_recipes.values(), key=lambda event: event["sequence"], default=None)
    return open_event, last_note


def unfinished_activity(root: Path, issue: int) -> bool:
    """Whether the recorded activity has a step or recipe without a terminal event."""
    try:
        events = EventReader().read(root / f"issue-{issue}" / "activity" / "events.jsonl", issue)
    except (PublisherError, OSError, ValueError):
        return False
    return _activity_progress(events)[0] is not None


def workflow_status(root: Path, issue: int, language: str) -> str:
    """Describe recorded workflow activity without inferring process liveness."""
    english = language == "en"
    supervisor_state, supervisor_line = _supervisor_status(root, issue, language)
    try:
        events = EventReader().read(root / f"issue-{issue}" / "activity" / "events.jsonl", issue)
    except (PublisherError, OSError, ValueError):
        base = ("- 🔴 Workflow: activity feed unavailable; check the local worklog.\n"
                "- ⚪ AI process: unverified." if english else
                "- 🔴 Workflow: feed activity non leggibile; controlla il worklog locale.\n"
                "- ⚪ Processo AI: non verificato.")
        return base + ("\n" + supervisor_line if supervisor_line else "")
    if not events:
        base = ("- ⚪ Workflow: no recorded activity.\n- ⚪ AI process: unverified." if english else
                "- ⚪ Workflow: nessuna attività registrata.\n- ⚪ Processo AI: non verificato.")
        return base + ("\n" + supervisor_line if supervisor_line else "")

    open_event, last_note = _activity_progress(events)
    latest = events[-1]
    status_labels = ({"started": "started", "completed": "completed", "failed": "failed",
                      "waiting": "waiting", "progress": "progress"} if english else
                     {"started": "avviato", "completed": "completato", "failed": "fallito",
                      "waiting": "in attesa", "progress": "avanzamento"})
    icons = {"started": "🔵", "progress": "🟡", "completed": "🟢",
             "failed": "🔴", "waiting": "🟣"}
    last = (f"- {icons[latest['status']]} Latest event: {_label(latest['activity'])} — "
            f"{status_labels[latest['status']]} at {_label(latest['recorded_at'])}." if english else
            f"- {icons[latest['status']]} Ultimo evento: {_label(latest['activity'])} — "
            f"{status_labels[latest['status']]} alle {_label(latest['recorded_at'])}.")
    if open_event is not None:
        if supervisor_state == "interrupted":
            workflow = (f"- 🔴 Workflow: interrupted during {_label(open_event['activity'])}; "
                        "no outcome recorded." if english else
                        f"- 🔴 Workflow: interrotto durante {_label(open_event['activity'])}; "
                        "nessun esito registrato.")
        else:
            workflow = (f"- 🟡 Workflow: in progress (recorded) — {_label(open_event['activity'])}; "
                        "no outcome recorded." if english else
                        f"- 🟡 Workflow: in corso (stato registrato) — {_label(open_event['activity'])}; "
                        "nessun esito registrato.")
    else:
        workflow = ("- ⚪ Workflow: no step without a recorded outcome." if english else
                    "- ⚪ Workflow: nessun passaggio senza esito registrato.")
    if last_note is not None and last_note["sequence"] != latest["sequence"]:
        note = (f"\n- {icons[last_note['status']]} Last note (historical): {_label(last_note['activity'])} — "
                f"{status_labels[last_note['status']]} at {_label(last_note['recorded_at'])}." if english else
                f"\n- {icons[last_note['status']]} Ultima nota (storica): {_label(last_note['activity'])} — "
                f"{status_labels[last_note['status']]} alle {_label(last_note['recorded_at'])}.")
    else:
        note = ""
    liveness = ("- ⚪ AI process: unverified by activity records." if english else
                "- ⚪ Processo AI: non verificato dalle activity.")
    return workflow + "\n" + last + note + ("\n" + supervisor_line if supervisor_line else "") + "\n" + liveness
