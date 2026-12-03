"""Project discussion, independent of numbered issue worklogs and supervisors."""
from dataclasses import dataclass, replace
from pathlib import Path
import json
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
        if text.startswith("/language "):
            store.set_language(message.channel, text.split(maxsplit=1)[1])
            response = "Language updated."
        elif text in {"/help", "/status"}:
            response = (f"issue-project: project {config.project_repository}; AI: {config.ai_adapter}. "
                        "Read-only discussion. Commands: /context [id], /language en|it, "
                        "/skill recipe [name], /skill cmd [name], /help, /status. "
                        "Use a numbered issue conversation for workflow actions.")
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
