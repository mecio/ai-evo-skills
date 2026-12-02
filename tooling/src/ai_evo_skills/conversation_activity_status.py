"""Read-only activity evidence for an issue conversation status reply."""
from __future__ import annotations

from pathlib import Path

from .discord_publisher import EventReader, PublisherError


def _label(value: str) -> str:
    normalized = " ".join(value.split())
    return normalized if len(normalized) <= 120 else normalized[:119].rstrip() + "…"


def workflow_status(root: Path, issue: int, language: str) -> str:
    """Describe recorded workflow activity without inferring process liveness."""
    english = language == "en"
    try:
        events = EventReader().read(root / f"issue-{issue}" / "activity" / "events.jsonl", issue)
    except (PublisherError, OSError, ValueError):
        return ("- 🔴 Workflow: activity feed unavailable; check the local worklog.\n"
                "- ⚪ AI process: unverified." if english else
                "- 🔴 Workflow: feed activity non leggibile; controlla il worklog locale.\n"
                "- ⚪ Processo AI: non verificato.")
    if not events:
        return ("- ⚪ Workflow: no recorded activity.\n- ⚪ AI process: unverified." if english else
                "- ⚪ Workflow: nessuna attività registrata.\n- ⚪ Processo AI: non verificato.")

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
    icons = {"started": "🔵", "progress": "🟡", "completed": "🟢",
             "failed": "🔴", "waiting": "🟣"}
    last = (f"- {icons[latest['status']]} Latest event: {_label(latest['activity'])} — "
            f"{status_labels[latest['status']]} at {_label(latest['recorded_at'])}." if english else
            f"- {icons[latest['status']]} Ultimo evento: {_label(latest['activity'])} — "
            f"{status_labels[latest['status']]} alle {_label(latest['recorded_at'])}.")
    open_event = max(open_steps.values(), key=lambda event: event["sequence"], default=None)
    if open_event is None:
        open_event = max(open_recipes.values(), key=lambda event: event["sequence"], default=None)
    if open_event is not None:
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
    return workflow + "\n" + last + note + "\n" + liveness
