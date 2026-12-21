"""Project discussion, independent of numbered issue worklogs and supervisors."""
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
import hashlib
import json
import os
import re
import shlex
import subprocess
import uuid

from .conversation_models import ConversationError
from .conversation_identity import IdentityDirectory
from .conversation_router import parse_command
from .conversation_skill_catalog import project_handoff_skill
from .conversation_store import (IssueConversationStore, _private_directory, _read_json, _write_json,
                                 project_ai_selection, set_project_ai_selection)
from .conversation_activity_status import _small_object
from .conversation_progress import _turn_process, current_plan_validation, station_progress
from .ai_usage import usage_status
from .conversation_model_routing import ModelRouting


@dataclass(frozen=True)
class ProjectBinding:
    adapter: str
    conversation_id: str
    scope: str = "project"


class ProjectConversationStore(IssueConversationStore):
    """Reuse transcript, language and cursor storage without issue control state."""
    def __init__(self, root: Path):
        self.worklog_root = root.resolve(strict=True)
        self.lock_dir = self.worklog_root / "conversations"
        self.project_dir = self.worklog_root / "issue-project"
        _private_directory(self.project_dir)
        self.state_dir = self.project_dir / "conversations"
        self.lock_path = self.lock_dir / "issue-project.lock"


def _issue_creation_recipe_available(service) -> bool:
    project = getattr(getattr(service, "agent", None), "project_root", None)
    if not isinstance(project, Path):
        return False
    try:
        kind, _ = project_handoff_skill(project, "issue_creation")
    except ConversationError:
        return False
    return kind == "recipe"


def _assigned_issues_request(text: str) -> bool:
    if text == "/issues" or text.startswith("/issues "):
        return True
    return bool(re.fullmatch(
        r"(?:elenca|mostra|lista)(?:mi)? le issue(?: github)? aperte (?:a me assegnate|assegnate a me)[.!?]?",
        text.casefold()))


def _issue_tags(text: str) -> tuple[str, ...]:
    if not text.startswith("/issues "):
        return ()
    lexer = shlex.shlex(text[len("/issues "):], posix=True)
    lexer.whitespace += ","
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        tags = tuple(lexer)
    except ValueError as exc:
        raise ConversationError("Invalid issue tags; check the quotation marks.") from exc
    if (not tags or len(tags) > 10 or any(
            not tag.strip() or len(tag) > 64 or any(ord(char) < 32 for char in tag)
            for tag in tags)):
        raise ConversationError("Use /issues with one to ten nonempty tags (64 characters each).")
    return tags


def _assigned_issues(repository: str, login: str, italian: bool,
                     tags: tuple[str, ...] = ()) -> str:
    env = {key: value for key, value in os.environ.items() if key not in {"GH_REPO", "GH_DEBUG", "DEBUG"}}
    env.update(GH_HOST="github.com", GH_PROMPT_DISABLED="1", GH_PAGER="cat", PAGER="cat",
               GH_NO_UPDATE_NOTIFIER="1", GIT_TERMINAL_PROMPT="0")
    try:
        result = subprocess.run(
            ["gh", "issue", "list", "--repo", repository, "--assignee", login,
             "--state", "open", "--limit", "1000", "--json", "number,title,url,milestone"],
            capture_output=True, text=True, timeout=60, check=False, env=env)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ConversationError("GitHub issue listing is unavailable; check gh authentication and connectivity.") from exc
    if result.returncode:
        raise ConversationError("GitHub issue listing failed; check gh authentication and repository access.")
    try:
        issues = json.loads(result.stdout)
        if not isinstance(issues, list) or any(
                not isinstance(item, dict) or not isinstance(item.get("number"), int)
                or not isinstance(item.get("title"), str) or not isinstance(item.get("url"), str)
                or item.get("milestone") is not None and (
                    not isinstance(item["milestone"], dict)
                    or not isinstance(item["milestone"].get("title"), str))
                for item in issues):
            raise ValueError("invalid issue list")
    except ValueError as exc:
        raise ConversationError("GitHub returned an invalid issue list.") from exc
    count = len(issues)
    if tags:
        folded = tuple(tag.casefold() for tag in tags)
        issues = [item for item in issues if all(
            tag in item["title"].casefold()
            or tag in (item.get("milestone") or {}).get("title", "").casefold()
            for tag in folded)]
    if not issues:
        line = (f"Nessuna issue aperta assegnata a @{login} in {repository}" if italian else
                f"No open issues assigned to @{login} in {repository}")
        line += (f" per i tag: {', '.join(tags)}." if italian else
                 f" matching tags: {', '.join(tags)}.") if tags else "."
        if count == 1000:
            line += " Limite di 1000 risultati raggiunto." if italian else " 1000-result limit reached."
        return line
    heading = (f"Issue aperte assegnate a @{login} in {repository}" if italian else
               f"Open issues assigned to @{login} in {repository}")
    heading += (f" per i tag: {', '.join(tags)}:" if italian else
                f" matching tags: {', '.join(tags)}:") if tags else ":"
    lines = [heading, *(f"- #{item['number']} {item['title']}"
                        + (f" [milestone: {item['milestone']['title']}]" if item.get("milestone") else "")
                        + f" — {item['url']}" for item in issues)]
    if count == 1000:
        lines.append("Limite di 1000 risultati raggiunto." if italian else "1000-result limit reached.")
    return "\n".join(lines)


def _submitted_after_released_run(issue_root: Path, issue: int, state: dict) -> bool:
    """Recognize a durable draft submit newer than the released assignment."""
    if state.get("status") != "released" or state.get("profile") != "supervised-draft-prs":
        return False
    try:
        released_at = datetime.fromisoformat(state["updated_at"].replace("Z", "+00:00"))
        attempts = sorted((path for path in issue_root.iterdir()
                           if path.is_dir() and not path.is_symlink()
                           and re.fullmatch(r"attempt-[0-9]{2,}", path.name)),
                          key=lambda path: int(path.name[8:]))
    except (OSError, KeyError, AttributeError, ValueError):
        return False
    if not attempts or released_at.tzinfo is None:
        return False
    attempt = attempts[-1]
    try:
        sessions = (path for path in attempt.iterdir() if path.is_dir() and not path.is_symlink()
                    and re.fullmatch(r"08-submit-attempt-[0-9]{2,}", path.name))
        for path in sessions:
            name = f"issue-{issue}/{attempt.name}/{path.name}"
            session = _small_object(path / "session.json")
            if (not session or session.get("schema_version") != 1
                    or session.get("session_name") != name or session.get("status") != "completed"):
                continue
            try:
                completed_at = datetime.fromisoformat(session["updated_at"].replace("Z", "+00:00"))
            except (KeyError, AttributeError, ValueError):
                continue
            if completed_at.tzinfo is None or completed_at <= released_at:
                continue
            entries = session.get("entries")
            final = entries[-1] if isinstance(entries, list) and entries else None
            filename = final.get("file") if isinstance(final, dict) else None
            if (not isinstance(final, dict) or final.get("complete") is not True
                    or final.get("outcome") != "succeeded" or not isinstance(filename, str)
                    or re.fullmatch(r"[A-Za-z0-9._-]+\.json", filename) is None):
                continue
            record = _small_object(path / filename)
            output = record.get("output") if record else None
            if (not record or record.get("schema_version") != 1 or record.get("complete") is not True
                    or record.get("outcome") != "succeeded" or not isinstance(output, str)
                    or hashlib.sha256(output.encode()).hexdigest() != final.get("output_sha256")):
                continue
            payload = json.loads(output)
            prs = payload.get("pull_requests") if isinstance(payload, dict) else None
            if (isinstance(payload, dict) and payload.get("status") == "submitted"
                    and isinstance(prs, list) and prs
                    and all(isinstance(pr, dict) and pr.get("draft") is True
                            and pr.get("verified") is True for pr in prs)):
                return True
    except (OSError, ValueError, UnicodeError):
        return False
    return False


def _project_activities(root: Path, repository: str, italian: bool, contexts=None) -> str:
    """Summarize file state and live turn processes for every local project issue."""
    rows = []
    for issue_root in root.glob("issue-[0-9]*"):
        if issue_root.is_symlink() or not issue_root.is_dir():
            continue
        match = re.fullmatch(r"issue-([0-9]+)", issue_root.name)
        if match is None:
            continue
        issue = int(match.group(1))
        metadata = _small_object(issue_root / "issue-metadata.json")
        if (not metadata or metadata.get("schema_version") != 1 or metadata.get("issue") != issue
                or metadata.get("repository") != repository):
            continue
        conversations = issue_root / "conversations"
        supervisor = issue_root / "supervisor"
        if conversations.is_symlink() or supervisor.is_symlink():
            continue
        control = _small_object(conversations / "control.json")
        active = control.get("active_work") if control and control.get("issue") == issue else None
        process = _turn_process(active)
        state = _small_object(supervisor / "state.json")
        run_id = (state.get("current_assignment") if state and state.get("schema_version") == 1
                  and state.get("issue") == issue else None)
        status = None
        if (isinstance(run_id, str) and re.fullmatch(r"run-[0-9]{3,}", run_id)
                and not (supervisor / "runs").is_symlink()
                and not (supervisor / "runs" / run_id).is_symlink()):
            run_root = supervisor / "runs" / run_id
            assignment = _small_object(run_root / "assignment.json")
            run = _small_object(run_root / "run.json")
            candidate = state.get("status")
            if (candidate in {"active", "interrupted", "released", "completed"}
                    and assignment and run and assignment.get("schema_version") == 1
                    and run.get("schema_version") == 1 and assignment.get("issue") == issue
                    and assignment.get("assignment_id") == run_id
                    and assignment.get("status") == candidate
                    and run.get("assignment_id") == run_id and run.get("status") == candidate):
                status = candidate
        progress = station_progress(issue_root, issue, "it" if italian else "en",
                                    current_plan_validation(contexts, issue),
                                    contexts.project if contexts is not None else root.parent)
        percent = re.search(r"\((\d+)%\)", progress)
        progress_label = percent.group(1) + "%" if percent else "—"
        area = re.search(r"(?m)^Macro(?: area|area): (.+)$", progress)
        area_label = f" · {area.group(1)}" if area else ""
        submitted = (status == "released" and progress_label == "100%" and state is not None
                     and _submitted_after_released_run(issue_root, issue, state))
        labels = ({"active": "attivo", "interrupted": "interrotto", "released": "in pausa",
                   "completed": "completato"} if italian else
                  {"active": "active", "interrupted": "interrupted", "released": "paused",
                   "completed": "completed"})
        file_status = labels.get(status, ("record incoerenti" if italian else "inconsistent records")
                                 if state else ("nessun run" if italian else "no run"))
        if submitted:
            file_status = (f"workflow completato ({run_id} rilasciato)" if italian else
                           f"workflow completed ({run_id} released)")
        elif status and run_id:
            file_status += f" ({run_id})"
        if process.startswith("active:"):
            pid_status = ("attivo" if italian else "active") + f" (PID {process.partition(':')[2]})"
        else:
            pid_status = ({"none": "nessun PID registrato", "unverified": "PID non verificabile",
                           "not-live": "PID non attivo"} if italian else
                          {"none": "no PID recorded", "unverified": "PID unverified",
                           "not-live": "PID not active"})[process]
        status_icon = ("🟢" if submitted else {"active": "🟡", "interrupted": "🔴", "released": "🟣",
                        "completed": "🟢"}.get(status)
                       or ("🔴" if state else "⚪"))
        rows.append((issue, f"{status_icon} #{issue} · {file_status} · {progress_label}{area_label} · {pid_status}"))
    if not rows:
        return (f"Nessuna issue locale per {repository}." if italian else
                f"No local issues for {repository}.")
    heading = (f"Issue locali di {repository} · stato file · avanzamento · PID IA ora:"
               if italian else f"Local issues for {repository} · file status · progress · AI PID now:")
    rows.sort(key=lambda row: row[0])
    lines = [heading, *(f"- {row}" for _, row in rows[:50])]
    if len(rows) > 50:
        lines.append(f"... {len(rows) - 50} altre issue." if italian else
                     f"... {len(rows) - 50} more issues.")
    lines.append("La percentuale conta le stazioni concluse e l'avanzamento disponibile della recipe corrente, più 1 punto per il piano validato; — indica che manca un obiettivo calcolabile."
                 if italian else "Progress counts completed stations and available current recipe progress, plus 1 point for a validated plan; — means no calculable goal is recorded.")
    return "\n".join(lines)


def handle_project(service, binding, message):
    if (binding.adapter != message.channel.adapter
            or binding.conversation_id != message.channel.conversation_id):
        raise ConversationError("message does not match project binding")
    config = service.config
    if not config.project_chat_command or service.contexts is None:
        raise ConversationError("project discussion is not configured")
    if binding.adapter == "discord" and binding.conversation_id != config.project_thread_id:
        raise ConversationError("unmanaged project thread")
    developer = IdentityDirectory.load(service.identities_path).resolve(
        message.channel.adapter, message.external_user_id, config.project_repository)
    store = ProjectConversationStore(service.worklog_root)
    message = replace(message, language=store.language(message.channel))
    response_id = message.event_id + ":response"
    if not store.append_inbound(message, developer.developer_id):
        prior = store.find_event(binding.adapter, binding.conversation_id, response_id)
        return [service._reply(message, prior["kind"], prior["content"],
                               actions=tuple(prior.get("actions", ())))] if prior else [
            service._reply(message, "error", "Previous project turn is incomplete; send a new message.")]
    try:
        text = message.text.strip()
        kind = "command_result"
        actions = ()
        if text == "/issues --help":
            prefix = "!" if binding.adapter == "discord" else "/"
            response = (f"{prefix}issues [tag ...] — " +
                        ("elenca le issue aperte assegnate a te. Ogni tag deve comparire nel titolo o nella "
                         "milestone; usa le virgolette per una frase. Non richiede /context."
                         if message.language == "it" else
                         "list open issues assigned to you. Every tag must appear in the title or milestone; "
                         "quote a phrase to keep it together. No /context is required."))
        elif text.endswith(" --help"):
            command = parse_command(text)
            reply = service._command_help(message, command.argument)
            kind, response = reply.kind, reply.text
        elif _assigned_issues_request(text):
            response = _assigned_issues(config.project_repository, developer.github_login,
                                        message.language == "it" or text.casefold().startswith(("elenca", "mostra", "lista")),
                                        _issue_tags(text))
        elif text == "/overview":
            response = _project_activities(service.worklog_root, config.project_repository,
                                           message.language == "it", service.contexts)
        elif text == "/usage":
            response = usage_status(project_ai_selection(service.worklog_root, config.ai_adapter)[0],
                                    italian=message.language == "it")
        elif (command := parse_command(text)) is not None and command.name in {
                "switch-ai", "switch-ai-core", "switch-ai-catalog"}:
            selection_kind = "catalog" if command.name == "switch-ai-catalog" else "core"
            current, _ = project_ai_selection(service.worklog_root, config.ai_adapter, kind=selection_kind)
            if command.argument is None and command.name != "switch-ai":
                response = (f"IA {selection_kind} predefinita per il progetto: {current}."
                            if message.language == "it" else
                            f"Current project default {selection_kind} AI: {current}.")
            else:
                selected = command.argument or ("claude" if current == "codex" else "codex")
                ModelRouting.load(service.worklog_root, selected)
                set_project_ai_selection(service.worklog_root, selected, kind=selection_kind)
                switch = "switch-ai-catalog" if selection_kind == "catalog" else "switch-ai-core"
                response = (f"IA {'del catalogo' if selection_kind == 'catalog' else 'del core'} per il progetto e tutte le issue: {selected}. I transcript restano disponibili."
                            if message.language == "it" else
                            f"{'Catalog' if selection_kind == 'catalog' else 'Core'} AI for the project and all issues: {selected}. Transcripts remain available.")
                if binding.adapter == "discord":
                    actions = tuple({"label": f"!{switch} {name}",
                                     "command": f"!{switch} {name}"} for name in ("codex", "claude"))
        elif text == "/language":
            from .conversation_response_templates import command_choice_response
            response, actions = command_choice_response("language", language=message.language,
                                                        adapter=message.channel.adapter)
        elif text.startswith("/language "):
            store.set_language(message.channel, text.split(maxsplit=1)[1])
            response = "Language updated."
        elif text == "/status":
            response = (f"issue-project: project {config.project_repository}; AI: "
                        f"{project_ai_selection(service.worklog_root, config.ai_adapter)[0]}; "
                        f"catalog AI: {project_ai_selection(service.worklog_root, config.ai_adapter, kind='catalog')[0]}. "
                        "Read-only discussion. Use /help for commands.")
        elif text == "/toolbar" and binding.adapter == "discord":
            italian = message.language == "it"
            commands = (
                "!issues", "!overview", "!usage", "!switch-ai-core", "!switch-ai-catalog", "!switch-ai-core codex", "!switch-ai-core claude", "!switch-ai-catalog codex", "!switch-ai-catalog claude",
                "!context", "!skill recipe", "!skill cmd", "!status", "!help",
                "!language it", "!language en",
            )
            if _issue_creation_recipe_available(service):
                commands += ("!new-issue", "!reconcile-issue")
            actions = tuple({"label": command, "command": command} for command in commands)
            response = ("Scegli un comando. Per cercare o importare una issue specifica, scrivi "
                        "`!issue <numero>` o `!import-issue <numero>` nel thread."
                        if italian else
                        "Choose a command. To view or import a specific issue, type "
                        "`!issue <number>` or `!import-issue <number>` in the thread.")
        elif text == "/help":
            prefix = "!" if binding.adapter == "discord" else "/"
            if message.language == "it":
                response = (f"issue-project · {config.project_repository}\n"
                            f"- {prefix}issues [tag ...] — Filtra le issue assegnate per titolo e milestone.\n"
                            f"- {prefix}context [id] — Elenca o seleziona un checkout.\n"
                            f"- {prefix}skill recipe [nome] — Cerca recipe nel catalogo.\n"
                            f"- {prefix}skill cmd [nome] — Cerca comandi nel catalogo.\n"
                            f"- {prefix}language en|it — Imposta la lingua.\n"
                            f"- {prefix}status — Mostra lo stato del progetto.\n"
                            f"- {prefix}overview — Mostra stato, avanzamento e PID IA delle issue.\n"
                            f"- {prefix}usage — Mostra la percentuale d'uso IA rimanente, se disponibile.\n"
                            f"- {prefix}switch-ai-core [codex|claude] — Cambia IA del dialogo e supervisor per tutte le issue.\n"
                            f"- {prefix}switch-ai-catalog [codex|claude] — Cambia IA predefinita del lavoro del catalogo per tutte le issue.\n"
                            f"- {prefix}help — Mostra questo elenco.")
                if binding.adapter == "discord":
                    response += ("\n- !toolbar — Mostra i comandi come pulsanti."
                                 "\n- !issue <numero> — Mostra i dettagli di una issue GitHub senza importarla."
                                 "\n- !import-issue <numero> — Importa una issue esistente e crea o "
                                 "recupera il suo thread Discord.")
                    if _issue_creation_recipe_available(service):
                        response += ("\n- !new-issue — Avvia la recipe di creazione; richiede "
                                     "approvazione della bozza e autorizzazione alla pubblicazione.")
                        response += "\n- !reconcile-issue — Rilegge journal e GitHub dopo una creazione incerta, senza ripetere il POST."
            else:
                response = (f"issue-project · {config.project_repository}\n"
                            f"- {prefix}issues [tag ...] — Filter assigned issues by title and milestone.\n"
                            f"- {prefix}context [id] — List or select a checkout.\n"
                            f"- {prefix}skill recipe [name] — Search catalog recipes.\n"
                            f"- {prefix}skill cmd [name] — Search catalog commands.\n"
                            f"- {prefix}language en|it — Set the language.\n"
                            f"- {prefix}status — Show project status.\n"
                            f"- {prefix}overview — Show issue status, progress and AI PID.\n"
                            f"- {prefix}usage — Show the remaining AI usage percentage, when available.\n"
                            f"- {prefix}switch-ai-core [codex|claude] — Switch conversation and supervisor AI for all issues.\n"
                            f"- {prefix}switch-ai-catalog [codex|claude] — Switch default catalog work AI for all issues.\n"
                            f"- {prefix}help — Show this list.")
                if binding.adapter == "discord":
                    response += ("\n- !toolbar — Show commands as buttons."
                                 "\n- !issue <number> — Show GitHub issue details without importing it."
                                 "\n- !import-issue <number> — Import an existing issue and create or "
                                 "recover its Discord thread.")
                    if _issue_creation_recipe_available(service):
                        response += ("\n- !new-issue — Start the issue-creation recipe; "
                                     "draft approval and publication authorization are required.")
                        response += "\n- !reconcile-issue — Recheck the journal and GitHub after uncertain creation, without another POST."
        elif text == "/skill" or text.startswith("/skill "):
            command = parse_command(text)
            reply = service._list_skills(message, command.argument)
            kind, response = reply.kind, reply.text
        elif text == "/context" or text.startswith("/context "):
            candidates = service.contexts.candidates()
            if text == "/context":
                response = json.dumps(candidates, ensure_ascii=False)
            else:
                selected = next((item for item in candidates if item["context_id"] == text.split(maxsplit=1)[1]), None)
                if selected is None:
                    raise ConversationError("unknown or ineligible project context")
                with store.locked():
                    _private_directory(store.state_dir)
                    _write_json(store.state_dir / "context.json", {
                        "scope": "project", "repository": config.project_repository, **selected})
                response = "Project context selected: " + selected["context_id"]
        elif text == "/new-issue" or text.startswith("/new-issue "):
            raise ConversationError("Issue creation is not configured for this project repository.")
        elif text.startswith("/"):
            raise ConversationError("Command unavailable in issue-project; use a numbered issue conversation.")
        else:
            selected = _read_json(store.state_dir / "context.json")
            if (selected is None or selected.get("scope") != "project"
                    or selected.get("repository") != config.project_repository
                    or not any(all(selected.get(key) == item[key] for key in item)
                               for item in service.contexts.candidates())):
                raise ConversationError("Select an eligible project checkout with /context <id>.")
            history = store.history(binding.adapter, binding.conversation_id, limit=12)
            context = [{"role": "developer" if e.get("direction") == "inbound" else "assistant",
                        "content": e.get("content", "")} for e in history]
            turn = uuid.uuid4().hex
            options = {"read_only": True, "project_root": Path(selected["coordinator_root"])}
            ai_adapter, _ = project_ai_selection(service.worklog_root, config.ai_adapter)
            routing = (service.model_routing if ai_adapter == config.ai_adapter else
                       ModelRouting.load(service.worklog_root, ai_adapter))
            model = routing.model("project_discussion")
            reasoning = routing.reasoning_level("project_discussion")
            if model is not None:
                options["model"] = model
            if reasoning is not None:
                options["reasoning"] = reasoning
            result = service.agent.run(turn, config.project_chat_command, ai_adapter, {
                "repository": config.project_repository, "developer_id": developer.developer_id,
                "developer_message": message.text, "conversation_context": json.dumps(context),
                "response_language": message.language}, store.state_dir / "artifacts" / turn,
                **options)
            value = result.value if hasattr(result, "value") else result
            if (not isinstance(value, dict) or value.get("status") not in {
                    "answered", "clarification-required", "out-of-project", "action-proposed"}
                    or not isinstance(value.get("response"), str) or not value["response"].strip()):
                raise ConversationError("invalid project discussion response")
            response = value["response"][:64000]
            kind = "assistant_response"
    except (ConversationError, OSError) as exc:
        kind, response = "error", str(exc)
    reply = service._reply(message, kind, response, actions=actions)
    store.append_outbound(binding.adapter, binding.conversation_id, event_id=response_id,
                          kind=reply.kind, content=reply.text, actions=reply.actions)
    return [reply]
