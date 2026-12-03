"""Project discussion, independent of numbered issue worklogs and supervisors."""
from dataclasses import dataclass, replace
from pathlib import Path
import json
import os
import re
import shlex
import subprocess
import uuid

from .conversation_models import ConversationError
from .conversation_identity import IdentityDirectory
from .conversation_router import parse_command
from .conversation_store import IssueConversationStore, _private_directory, _read_json, _write_json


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
        return [service._reply(message, prior["kind"], prior["content"])] if prior else [
            service._reply(message, "error", "Previous project turn is incomplete; send a new message.")]
    try:
        text = message.text.strip()
        kind = "command_result"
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
        elif text.startswith("/language "):
            store.set_language(message.channel, text.split(maxsplit=1)[1])
            response = "Language updated."
        elif text == "/status":
            response = (f"issue-project: project {config.project_repository}; AI: {config.ai_adapter}. "
                        "Read-only discussion. Use /help for commands.")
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
                            f"- {prefix}help — Mostra questo elenco.")
                if binding.adapter == "discord":
                    response += ("\n- !new-issue — Avvia la creazione guidata; richiede approvazione "
                                 "della bozza e autorizzazione alla pubblicazione."
                                 "\n- !issue <numero> — Mostra i dettagli di una issue GitHub senza importarla."
                                 "\n- !import-issue <numero> — Importa una issue esistente e crea o "
                                 "recupera il suo thread Discord.")
            else:
                response = (f"issue-project · {config.project_repository}\n"
                            f"- {prefix}issues [tag ...] — Filter assigned issues by title and milestone.\n"
                            f"- {prefix}context [id] — List or select a checkout.\n"
                            f"- {prefix}skill recipe [name] — Search catalog recipes.\n"
                            f"- {prefix}skill cmd [name] — Search catalog commands.\n"
                            f"- {prefix}language en|it — Set the language.\n"
                            f"- {prefix}status — Show project status.\n"
                            f"- {prefix}help — Show this list.")
                if binding.adapter == "discord":
                    response += ("\n- !new-issue — Start guided issue creation; draft approval "
                                 "and publication authorization are required."
                                 "\n- !issue <number> — Show GitHub issue details without importing it."
                                 "\n- !import-issue <number> — Import an existing issue and create or "
                                 "recover its Discord thread.")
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
            model = service.model_routing.model("project_discussion")
            if model is not None:
                options["model"] = model
            result = service.agent.run(turn, config.project_chat_command, config.ai_adapter, {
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
    reply = service._reply(message, kind, response)
    store.append_outbound(binding.adapter, binding.conversation_id, event_id=response_id,
                          kind=reply.kind, content=reply.text)
    return [reply]
