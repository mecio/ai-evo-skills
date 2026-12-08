"""Bounded, read-only progress details from issue-scoped durable records."""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from .conversation_activity_status import (_label, _small_object, completed_recipe_after_release,
                                           completed_supervisor_summary)
from .conversation_models import ConversationError
from .conversation_plan_validation import inspect_plan_validation
from .conversation_progression import load_progression
from .recipe_progress import read_recipe_progress


def current_plan_validation(contexts, issue: int) -> dict | None:
    """Return current plan evidence when its project context can be verified."""
    if contexts is None:
        return None
    try:
        selected = contexts.bound_issue(issue, migrate=False)
        if selected is None:
            return None
        return inspect_plan_validation(contexts.project, Path(selected["coordinator_root"]), issue)
    except (ConversationError, OSError, KeyError, TypeError, ValueError):
        return None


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
    completed = completed_recipe_after_release(issue_root, issue)
    if completed is not None:
        lines.append((f"- Newer checkpoint: {_label(completed['recipe'])} completed at "
                      f"{_label(completed['recorded_at'])}; the supervisor event above is historical. "
                      "The continuation starts from the worklog checkpoint." if english else
                      f"- Checkpoint successivo: {_label(completed['recipe'])} completata alle "
                      f"{_label(completed['recorded_at'])}; l'evento supervisor sopra è storico. "
                      "La continuazione riparte dal checkpoint nel worklog."))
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


def station_progress(issue_root: Path, issue: int, language: str,
                     plan_validation: dict | None = None,
                     project: Path | None = None) -> str:
    """Estimate station coverage from the current attempt's completed sessions."""
    english = language == "en"
    title = f"Issue #{issue} — {'station progress' if english else 'avanzamento per stazioni'}"
    unavailable = "local records unavailable" if english else "record locali non disponibili"
    if project is None:
        raise ConversationError("project progression mapping is unavailable: project checkout is unknown")
    progression = load_progression(project)
    stations = progression["stations"]
    station_ids = [station["id"] for station in stations]
    order = {station_id: index for index, station_id in enumerate(station_ids)}
    recipe_stations = {name: station["id"] for station in stations for name in station["recipes"]}
    if issue_root.is_symlink() or (issue_root / "supervisor").is_symlink():
        return f"{title}: {unavailable}."
    supervisor = issue_root / "supervisor"
    state = _small_object(supervisor / "state.json")
    if not state or state.get("schema_version") != 1 or state.get("issue") != issue:
        return f"{title}: " + ("no supervisor goal recorded." if english else "nessun obiettivo del supervisor registrato.")
    profile = state.get("profile")
    if profile not in progression["profiles"]:
        return f"{title}: " + ("supervisor profile is not mapped in the project progression."
                               if english else "profilo supervisor non mappato nella progressione del progetto.")
    target = progression["profiles"][profile]["target"]
    run_id = state.get("current_assignment")
    if ((supervisor / "runs").is_symlink() or not isinstance(run_id, str)
            or re.fullmatch(r"run-[0-9]{3,}", run_id) is None):
        return f"{title}: {unavailable}."
    run_root = supervisor / "runs" / run_id
    if run_root.is_symlink():
        return f"{title}: {unavailable}."
    assignment = _small_object(run_root / "assignment.json")
    run = _small_object(run_root / "run.json")
    if (not assignment or not run or assignment.get("schema_version") != 1
            or assignment.get("issue") != issue or assignment.get("assignment_id") != run_id
            or assignment.get("profile") != profile or assignment.get("status") != state.get("status")
            or run.get("schema_version") != 1 or run.get("assignment_id") != run_id
            or run.get("status") != state.get("status")):
        return f"{title}: {unavailable}."
    try:
        attempts = sorted((entry for entry in issue_root.iterdir()
                           if entry.is_dir() and not entry.is_symlink()
                           and re.fullmatch(r"attempt-[0-9]{2,}", entry.name)),
                          key=lambda entry: int(entry.name[8:]))
    except OSError:
        attempts = []
    if not attempts:
        return f"{title}: " + ("no workflow attempt recorded." if english else "nessun tentativo di workflow registrato.")
    attempt = attempts[-1]
    completed: set[str] = set()
    mode_values: dict[str, dict] = {}
    completed_at: dict[str, datetime] = {}
    def timestamp(value: object) -> datetime | None:
        if not isinstance(value, str):
            return None
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed if parsed.tzinfo is not None else None
        except ValueError:
            return None

    def completed_session(entry: Path, expected_name: str) -> bool:
        session = _small_object(entry / "session.json")
        entries = session.get("entries") if session else None
        return bool(session and session.get("schema_version") == 1
                    and session.get("session_name") == expected_name
                    and session.get("status") == "completed"
                    and isinstance(entries, list) and entries
                    and isinstance(entries[-1], dict)
                    and entries[-1].get("complete") is True
                    and entries[-1].get("outcome") == "succeeded")

    try:
        sessions = (entry for entry in attempt.iterdir() if entry.is_dir() and not entry.is_symlink())
        for entry in sessions:
            station = next((item for item in stations
                            if entry.name.startswith(item["session_prefix"])
                            and re.fullmatch(r"[a-z0-9-]+-attempt-[0-9]{2,}", entry.name)), None)
            if station is None:
                continue
            stage = station["id"]
            if completed_session(entry, f"issue-{issue}/{attempt.name}/{entry.name}"):
                completed.add(stage)
                mode_values[stage] = {"session": entry}
                session = _small_object(entry / "session.json")
                updated_at = timestamp(session.get("updated_at") if session else None)
                if updated_at is not None and (stage not in completed_at or updated_at > completed_at[stage]):
                    completed_at[stage] = updated_at
        layer_root = attempt / "layers"
        if layer_root.is_dir() and not layer_root.is_symlink():
            for station in stations:
                source = station.get("layered_from")
                source_entry = mode_values.get(source["station"]) if source else None
                if not source_entry:
                    continue
                breakdown = _small_object(source_entry["session"] / source["artifact"].replace("{issue}", str(issue)))
                layers = breakdown.get("layers") if breakdown and breakdown.get("mode") == source["mode"] else None
                if (not isinstance(layers, list) or not layers
                        or not all(isinstance(layer, dict) and isinstance(layer.get("id"), str)
                                   and re.fullmatch(r"[A-Za-z0-9_-]+", layer["id"]) for layer in layers)):
                    continue
                layer_ids = [layer["id"] for layer in layers]
                if len(layer_ids) != len(set(layer_ids)):
                    continue
                all_layers_complete = True
                for layer_id in layer_ids:
                    layer_path = layer_root / layer_id
                    if (not layer_path.is_dir() or layer_path.is_symlink()
                            or not any(completed_session(
                                entry, f"issue-{issue}/{attempt.name}/layers/{layer_id}/{entry.name}")
                                for entry in layer_path.iterdir()
                                if entry.is_dir() and not entry.is_symlink()
                                and entry.name.startswith(station["session_prefix"])
                                and re.fullmatch(r"[a-z0-9-]+-attempt-[0-9]{2,}", entry.name))):
                        all_layers_complete = False
                        break
                if all_layers_complete:
                    completed.add(station["id"])
    except OSError:
        return f"{title}: {unavailable}."
    # A new correction or review can invalidate later receipts. The latest
    # supervisor decision is the current upper bound while the run is open.
    current = None
    current_recipe = None
    event_count = run.get("events")
    if type(event_count) is int and 0 < event_count <= 999 and state.get("status") != "completed":
        for number in range(event_count, 0, -1):
            receipt = _small_object(run_root / f"{number:03d}-event.json")
            event = receipt.get("event") if receipt and receipt.get("schema_version") == 1 else None
            if not isinstance(event, dict):
                continue
            if not isinstance(event.get("type"), str) and isinstance(event.get("event"), dict):
                event = event["event"]
            recipe = event.get("recipe")
            if event.get("type") == "decision" and isinstance(event.get("decision"), dict):
                recipe = event["decision"].get("recipe")
            elif event.get("type") == "next-phase-resolved" and isinstance(event.get("event"), dict):
                decision = event["event"].get("decision")
                if isinstance(decision, dict):
                    recipe = decision.get("recipe")
            if isinstance(recipe, str) and recipe in recipe_stations:
                candidate = recipe_stations[recipe]
                decision_at = timestamp(receipt.get("recorded_at"))
                superseded = decision_at is not None and any(
                    order[stage] >= order[candidate] and updated_at > decision_at
                    for stage, updated_at in completed_at.items())
                if not superseded:
                    current = candidate
                    current_recipe = recipe
                    if event.get("type") != "recipe-result" or event.get("status") != "succeeded":
                        completed = {stage for stage in completed if order[stage] < order[current]}
                break
    skipped: set[str] = set()
    for station in stations:
        stage = station["id"]
        rule = station.get("skip_when", {})
        if (rule.get("later_started") is True and stage not in completed
                and ((current is not None and order[current] > order[stage])
                     or any(order[item] > order[stage] for item in completed))):
            skipped.add(stage)
        if rule.get("completed") in completed and stage not in completed:
            skipped.add(stage)
        if "mode" in rule:
            source = rule["mode"]
            source_entry = mode_values.get(source["station"])
            if source_entry:
                artifact = _small_object(source_entry["session"] / source["artifact"].replace("{issue}", str(issue)))
                expected = source["equals"]
                if artifact and artifact.get("schema_version") == 1 and artifact.get(source["field"]) in (
                        expected if isinstance(expected, list) else [expected]):
                    skipped.add(stage)
    applicable = [stage for stage in station_ids[:order[target] + 1] if stage not in skipped]
    done = sum(stage in completed for stage in applicable)
    width = len(applicable)
    fraction = 0.0
    step_line = ""
    activity = (_small_object(issue_root / "activity/current.json")
                if not (issue_root / "activity").is_symlink() else None)
    if (current in applicable and current not in completed and current_recipe
            and activity and activity.get("issue") == issue
            and activity.get("recipe") == current_recipe
            and isinstance(activity.get("session"), str)):
        session_name = activity["session"]
        if session_name.startswith(f"issue-{issue}/{attempt.name}/"):
            receipt = read_recipe_progress(issue_root, session_name)
            if (receipt and receipt["issue"] == issue and receipt["recipe"] == current_recipe
                    and receipt["status"] in {"ready", "skipped", "failed", "complete"}):
                total_weight = receipt["total_weight"]
                if total_weight is not None and total_weight > 0:
                    raw_fraction = receipt["completed_weight"] / total_weight
                    fraction = min(0.99, raw_fraction)
                    stage_percent = round(100 * raw_fraction)
                    remaining = receipt["total_steps"] - receipt["completed_steps"]
                    heading = "Station" if english else "Stazione"
                    step_label = "steps" if english else "step"
                    left_label = "remaining" if english else "rimanenti"
                    step_line = (f"\n{heading} {current}: {stage_percent}% "
                                 f"({receipt['completed_steps']}/{receipt['total_steps']} {step_label}, "
                                 f"{remaining} {left_label})")
                    if receipt["current_command"]:
                        step_line += ("; current command: " if english else "; comando corrente: ")
                        step_line += receipt["current_command"]
                elif receipt["current_command"]:
                    step_line = (f"\nStation {current}: step total unresolved; current command: "
                                 if english else
                                 f"\nStazione {current}: numero di step da risolvere; comando corrente: ")
                    step_line += receipt["current_command"]
    if not step_line and current in applicable and current not in completed:
        step_line = (f"\nStation {current}: internal progress unavailable."
                     if english else f"\nStazione {current}: avanzamento interno non disponibile.")
    approved = (isinstance(plan_validation, dict)
                and plan_validation.get("issue") == issue
                and plan_validation.get("attempt") == int(attempt.name[8:])
                and isinstance(plan_validation.get("validation"), dict)
                and plan_validation["validation"].get("status") == "approved")
    percent = min(100 if done == width else 99,
                  round((done + fraction) * 100 / width) + int(approved))
    bar = "█" * done + "░" * (width - done)
    goal = progression["profiles"][profile]["label_en" if english else "label_it"]
    area_line = ""
    areas = progression.get("macro_areas", {})
    if areas:
        selected = (current if current in applicable and current not in completed else
                    next((stage for stage in applicable if stage not in completed), target))
        area_id = next(station["macro_area"] for station in stations if station["id"] == selected)
        area_label = areas[area_id]["label_en" if english else "label_it"]
        area_line = "\n" + ("Macro area: " if english else "Macroarea: ") + area_label
    labels = []
    for stage in station_ids[:order[target] + 1]:
        symbol = "✓" if stage in completed and stage not in skipped else "·" if stage in skipped else "▶" if stage == current else "○"
        labels.append(f"{stage}{symbol}")
    line = f"{title}: {goal} ({target})"
    line += area_line
    line += f"\n[{bar}] {done}/{width} ({percent}%)"
    line += step_line
    line += "\n" + "  ".join(labels)
    line += "\n" + ("✓ completed · skipped ▶ current ○ pending. Progress counts completed stations and available current recipe progress, plus 1 point for a validated plan; not a time estimate."
                    if english else "✓ completata · saltata ▶ corrente ○ da fare. La percentuale conta le stazioni concluse e l'avanzamento disponibile della recipe corrente, più 1 punto per il piano validato; non stima del tempo.")
    final = completed_supervisor_summary(issue_root.parent, issue)
    if final is not None:
        summary = final["summary"]
        line += (f"\nSupervisor: {final['run_id']} completed ({summary['status']})." if english else
                 f"\nSupervisor: {final['run_id']} completato ({summary['status']}).")
        stack_number = summary.get("github_stack_number")
        if type(stack_number) is int:
            numbers = " → ".join(f"#{pr['number']}" for pr in summary["pull_requests"])
            line += (f"\nGitHub stack #{stack_number}: draft PRs {numbers}." if english else
                     f"\nStack GitHub #{stack_number}: PR draft {numbers}.")
    return line
