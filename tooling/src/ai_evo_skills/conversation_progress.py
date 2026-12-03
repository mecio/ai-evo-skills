"""Bounded, read-only progress details from issue-scoped durable records."""
from __future__ import annotations

import re
from pathlib import Path

from .conversation_activity_status import _label, _small_object


def _turn_process(active: dict | None) -> str:
    if not isinstance(active, dict):
        return "none"
    pid, ticks = active.get("pid"), active.get("start_ticks")
    if type(pid) is not int or type(ticks) is not int or pid < 1 or ticks < 1:
        return "unverified"
    try:
        fields = Path(f"/proc/{pid}/stat").read_bytes().rsplit(b")", 1)[1].split()
        if int(fields[19]) == ticks and fields[0] not in {b"Z", b"X"}:
            return f"active:{pid}"
    except FileNotFoundError:
        return "not-live"
    except (OSError, ValueError, IndexError):
        return "unverified"
    return "not-live"


def detailed_progress(issue_root: Path, issue: int, active_work: dict | None,
                      language: str) -> str:
    """Explain what local records prove, without guessing worker or Git state."""
    english = language == "en"
    lines = [f"Issue #{issue} — {'progress details' if english else 'avanzamento dettagliato'}."]
    process = _turn_process(active_work)
    if process.startswith("active:"):
        pid = process.partition(":")[2]
        started = active_work.get("started_at") if isinstance(active_work, dict) else None
        lines.append(f"- {'Turn process' if english else 'Processo del turno'}: "
                     f"{'active' if english else 'attivo'} (PID {pid})"
                     + (f" {'since' if english else 'dal'} {_label(started)}" if isinstance(started, str) else "")
                     + ".")
    else:
        descriptions = ({"none": "no active turn recorded", "unverified": "active turn recorded; process unverified",
                         "not-live": "recorded turn process is no longer live"} if english else
                        {"none": "nessun turno attivo registrato", "unverified": "turno attivo registrato; processo non verificato",
                         "not-live": "il processo registrato del turno non è più attivo"})
        lines.append(f"- {'Turn process' if english else 'Processo del turno'}: {descriptions[process]}.")
    if issue_root.is_symlink():
        lines.append("- Supervisor: records unavailable.")
        return "\n".join(lines)
    supervisor = issue_root / "supervisor"
    if supervisor.is_symlink() or (supervisor / "runs").is_symlink():
        lines.append("- Supervisor: records unavailable.")
        return "\n".join(lines)
    state = _small_object(supervisor / "state.json")
    run_id = state.get("current_assignment") if state else None
    if (not state or state.get("schema_version") != 1 or state.get("issue") != issue
            or not isinstance(run_id, str) or re.fullmatch(r"run-[0-9]{3,}", run_id) is None):
        lines.append("- Supervisor: " + ("no consistent run recorded." if english else "nessun run coerente registrato."))
        return "\n".join(lines)
    run_root = supervisor / "runs" / run_id
    if run_root.is_symlink():
        lines.append("- Supervisor: records unavailable.")
        return "\n".join(lines)
    assignment = _small_object(run_root / "assignment.json")
    run = _small_object(run_root / "run.json")
    status = state.get("status")
    if (not assignment or not run or status not in {"active", "interrupted", "released", "completed"}
            or assignment.get("schema_version") != 1 or assignment.get("issue") != issue
            or assignment.get("assignment_id") != run_id or assignment.get("status") != status
            or run.get("schema_version") != 1 or run.get("assignment_id") != run_id
            or run.get("status") != status):
        lines.append("- Supervisor: " + ("run records inconsistent." if english else "record del run incoerenti."))
        return "\n".join(lines)
    labels = ({"active": "active", "interrupted": "interrupted", "released": "released",
               "completed": "completed"} if english else
              {"active": "attivo", "interrupted": "interrotto", "released": "rilasciato",
               "completed": "completato"})
    profile = assignment.get("profile")
    profile_text = f"; {_label(profile)}" if isinstance(profile, str) else ""
    lines.append(f"- Supervisor: {run_id} {labels[status]}{profile_text}.")
    timestamp = assignment.get({"active": "assigned_at", "released": "released_at",
                                "completed": "completed_at", "interrupted": "interrupted_at"}[status])
    if isinstance(timestamp, str):
        lines.append(f"- {'Run timestamp' if english else 'Orario del run'}: {_label(timestamp)}.")
    count = run.get("events")
    if type(count) is int and 0 < count <= 999:
        last = _small_object(run_root / f"{count:03d}-event.json")
        event = last.get("event") if last and last.get("schema_version") == 1 else None
        if isinstance(event, dict):
            recipe = event.get("recipe")
            if event.get("type") == "decision" and isinstance(event.get("decision"), dict):
                recipe = event["decision"].get("recipe")
            if isinstance(recipe, str) and recipe:
                lines.append(f"- Recipe: {_label(recipe)}.")
            kind = event.get("type")
            result = event.get("status") if kind == "recipe-result" else event.get("outcome")
            if isinstance(kind, str):
                detail = f"; {_label(result)}" if isinstance(result, str) else ""
                when = last.get("recorded_at")
                at = f" ({_label(when)})" if isinstance(when, str) else ""
                lines.append(f"- {'Latest supervisor event' if english else 'Ultimo evento supervisor'}: "
                             f"{_label(kind)}{detail}{at}.")
    try:
        attempts = sorted((item for item in issue_root.iterdir()
                           if item.is_dir() and not item.is_symlink()
                           and re.fullmatch(r"attempt-[0-9]{2,}", item.name)),
                          key=lambda item: int(item.name.split("-")[1]))
    except OSError:
        attempts = []
    checkpoint = (_small_object(attempts[-1] / "04-implementation-recovery.json")
                  if attempts else None)
    if (checkpoint and checkpoint.get("schema_version") == 1
            and checkpoint.get("kind") == "implementation-recovery"
            and checkpoint.get("issue") == issue and checkpoint.get("attempt") == attempts[-1].name
            and checkpoint.get("status") == "incomplete"):
        phase = checkpoint.get("completed_phase")
        next_phase = checkpoint.get("remaining_phase")
        previous = checkpoint.get("previous_assignment_id")
        if all(isinstance(value, str) for value in (phase, next_phase, previous)):
            lines.append((f"- Recovery checkpoint: {_label(phase)} completed; "
                          f"next {_label(next_phase)}; recorded by {_label(previous)}." if english else
                          f"- Checkpoint recovery: {_label(phase)} completata; "
                          f"prossima {_label(next_phase)}; registrato da {_label(previous)}."))
    else:
        begin = _small_object(run_root / "implementation-recovery-begin.json")
        if begin and begin.get("kind") == "implementation-recovery-begin":
            lines.append("- Recovery: begin receipt recorded; no incomplete checkpoint found."
                         if english else "- Recovery: ricevuta di avvio registrata; nessun checkpoint incompleto trovato.")
        else:
            lines.append("- Recovery: no incomplete checkpoint recorded."
                         if english else "- Recovery: nessun checkpoint incompleto registrato.")
    lines.append("- " + ("Worker and current Git state: not verified by these records." if english else
                         "Worker e stato Git attuale: non verificati da questi record."))
    return "\n".join(lines)
