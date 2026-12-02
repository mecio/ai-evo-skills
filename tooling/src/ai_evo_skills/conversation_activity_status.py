"""Read-only activity evidence for an issue conversation status reply."""
from __future__ import annotations

from pathlib import Path

from .discord_publisher import EventReader, PublisherError


def _label(value: str) -> str:
    return " ".join(value.split())[:120]


def workflow_status(root: Path, issue: int, language: str) -> str:
    """Describe recorded workflow activity without inferring process liveness."""
    english = language == "en"
    try:
        events = EventReader().read(root / f"issue-{issue}" / "activity" / "events.jsonl", issue)
    except (PublisherError, OSError, ValueError):
        return ("Issue workflow: activity feed unavailable; check the local worklog. "
                "AI process state is unverified." if english else
                "Workflow issue: feed activity non leggibile; controlla il worklog locale. "
                "Stato del processo AI non verificato.")
    if not events:
        return ("Issue workflow: no recorded activity. AI process state is unverified." if english else
                "Workflow issue: nessuna attività registrata. Stato del processo AI non verificato.")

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

    latest = events[-1]
    status_labels = ({"started": "started", "completed": "completed", "failed": "failed",
                      "waiting": "waiting", "progress": "progress"} if english else
                     {"started": "avviato", "completed": "completato", "failed": "fallito",
                      "waiting": "in attesa", "progress": "avanzamento"})
    last = (f"Last recorded activity: {_label(latest['activity'])} "
            f"({status_labels[latest['status']]}, {latest['recorded_at']})." if english else
            f"Ultima attività registrata: {_label(latest['activity'])} "
            f"({status_labels[latest['status']]}, {latest['recorded_at']}).")
    open_event = max(open_steps.values(), key=lambda event: event["sequence"], default=None)
    if open_event is None:
        open_event = max(open_recipes.values(), key=lambda event: event["sequence"], default=None)
    if open_event is not None:
        pending = (f" Step without a recorded outcome: {_label(open_event['activity'])}." if english else
                   f" Passaggio senza esito registrato: {_label(open_event['activity'])}.")
    else:
        pending = ""
    if last_note is not None and last_note["sequence"] != latest["sequence"]:
        note = (f" Last recorded note: {_label(last_note['activity'])} "
                f"({status_labels[last_note['status']]}, {last_note['recorded_at']})." if english else
                f" Ultima nota registrata: {_label(last_note['activity'])} "
                f"({status_labels[last_note['status']]}, {last_note['recorded_at']}).")
    else:
        note = ""
    liveness = (" AI process state is unverified." if english else
                " Stato del processo AI non verificato.")
    return ("Issue workflow: " if english else "Workflow issue: ") + last + pending + note + liveness
