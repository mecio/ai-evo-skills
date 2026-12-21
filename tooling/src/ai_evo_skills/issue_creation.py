"""Durable, actor-scoped issue creation dialogue for a parent conversation."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import uuid
from pathlib import Path
from typing import Any

from .conversation_identity import IdentityDirectory, LOGIN
from .conversation_models import ConversationError, InboundMessage, OutboundMessage
from .conversation_store import _private_directory, _read_json, _write_json, redact_text
from .conversation_store import IssueConversationStore
from .worklog_paths import locate_issue_worklog
from .conversation_language import translate
from .conversation_context import ConversationContexts
from .project_recipe_bus import ProjectRecipeBus, PendingRecipeRoute


_APPROVE_TEXT = re.compile(r"\b(?:approvo|confermo|approve)\b.{0,80}\b(?:bozza|testo|titolo|descrizione|contenuto|draft)\b", re.IGNORECASE)
_CREATE_TEXT = re.compile(
    r"\b(?:autorizzo|confermo|approve)\b.{0,80}\b(?:creazione|creare|create)\b.{0,80}\bissue\b"
    r"|\b(?:crea|create)\b.{0,40}\bissue\b", re.IGNORECASE)
_NEGATION = re.compile(r"\b(?:non|no|nega|annulla|cancel)\b", re.IGNORECASE)
from .conversation_help import COMMAND_HELP, command_help


_TRIGGER = re.compile(r"(?:/new-issue\b|\b(?:crea|create|apr[io])\s+(?:una?\s+)?issue\b)", re.IGNORECASE)
_BARE_TRIGGER = re.compile(r"(?:/new-issue|(?:crea|create|apr[io])\s+(?:una?\s+)?issue)[.!?\s]*", re.IGNORECASE)
_STAGES = {"question", "draft-review", "creation-approval", "ready", "cancelled"}


class IssueCreationService:
    def __init__(self, worklog_root: Path, identities_path: Path, config: Any, agent: Any,
                 contexts: ConversationContexts | None = None):
        self.worklog_root = worklog_root
        self.root = worklog_root / "conversations" / "creation"
        self.identities_path = identities_path
        self.config = config
        self.agent = agent
        self.contexts = contexts
        self.bus = ProjectRecipeBus(agent)

    def handles_project_repository(self) -> bool:
        return bool(self.config.project_repository and self.bus.mapped_recipe("issue_creation"))

    def _recipe_turn(self, route: PendingRecipeRoute, phase: str, current: dict[str, Any],
                     draft_id: str, ai_adapter: str, artifacts: Path,
                     turn_id: str, **extra: str) -> dict[str, Any]:
        inputs = {"conversation_phase": phase, "command_executor": ai_adapter,
                  "problem_description": current["problem_description"],
                  "worklog_session_name": current["session_name"],
                  "worklog_session_input": json.dumps({"problem_description": current["problem_description"],
                                                       "conversation_draft_id": draft_id}, ensure_ascii=False),
                  "conversation_draft_id": draft_id, **extra}
        return self.bus.execute_pending(route, draft_id=draft_id, turn_id=turn_id,
                                        adapter=ai_adapter, inputs=inputs, artifacts=artifacts)

    def _reply(self, message: InboundMessage, text: str) -> OutboundMessage:
        key = hashlib.sha256(message.event_id.encode()).hexdigest()
        return OutboundMessage(message.channel, "assistant_response",
                               redact_text(translate(text, message.language)),
                               f"creation:{key}", f"creation-reply:{key}")

    def _validate_context(self, value: Any, stage: str) -> None:
        if (not isinstance(value, dict)
                or set(value) != {"schema_version", "stage", "facts", "title", "body",
                                     "assignees", "text_approved"}
                or value["schema_version"] != 1 or stage not in _STAGES or value["stage"] != stage
                or not isinstance(value["facts"], list)
                or any(not isinstance(item, str) or not item for item in value["facts"])
                or value["title"] is not None and (not isinstance(value["title"], str)
                                                     or not 1 <= len(value["title"]) <= 120)
                or value["body"] is not None and (not isinstance(value["body"], str) or not value["body"])
                or not isinstance(value["assignees"], list)
                or any(not isinstance(item, str) or len(item) > 39 or not LOGIN.fullmatch(item)
                       for item in value["assignees"])
                or len(set(value["assignees"])) != len(value["assignees"])
                or type(value["text_approved"]) is not bool):
            raise ConversationError("invalid issue creation context")
        if stage in {"draft-review", "creation-approval", "ready"} and (
                not value["title"] or not value["body"] or not value["assignees"]):
            raise ConversationError("issue draft needs title, body and Assignee")
        if value["text_approved"] != (stage in {"creation-approval", "ready"}):
            raise ConversationError("invalid issue draft approval stage")

    def _validate_step(self, result: Any, prior: dict[str, Any], message: str) -> None:
        if (not isinstance(result, dict)
                or set(result) != {"schema_version", "status", "response", "draft_context", "approved_draft"}
                or result["schema_version"] != 1 or result["status"] not in _STAGES
                or not isinstance(result["response"], str) or not result["response"].strip()):
            raise ConversationError("invalid issue design step output")
        stage = result["status"]
        context = result["draft_context"]
        self._validate_context(context, stage)
        if stage != "ready" and result["approved_draft"] is not None:
            raise ConversationError("issue creation was proposed too early")
        previous = prior.get("context") or {}
        old_stage = previous.get("stage")
        if stage == "creation-approval" and old_stage != "creation-approval":
            if (old_stage != "draft-review" or _NEGATION.search(message)
                    or not _APPROVE_TEXT.search(message)
                    or any(context[key] != previous[key] for key in ("title", "body", "assignees"))):
                raise ConversationError("issue text was not explicitly approved")
        if stage == "creation-approval" and old_stage == "creation-approval" and any(
                context[key] != previous[key] for key in ("title", "body", "assignees")):
            raise ConversationError("approved issue draft changed")
        if stage == "ready":
            if (old_stage != "creation-approval" or _NEGATION.search(message)
                    or not _CREATE_TEXT.search(message)):
                raise ConversationError("issue creation was not explicitly authorized")
            draft = result["approved_draft"]
            if (not isinstance(draft, dict)
                    or set(draft) != {"schema_version", "title", "body", "assignees",
                                     "creation_authorized"}
                    or draft["schema_version"] != 1 or draft["creation_authorized"] is not True
                    or any(draft[key] != previous[key] or context[key] != previous[key]
                           for key in ("title", "body", "assignees"))):
                raise ConversationError("authorized issue draft changed")

    def handle(self, message: InboundMessage) -> list[OutboundMessage]:
        repository = self.config.project_repository
        recipe_name = self.bus.mapped_recipe("issue_creation")
        if not repository or recipe_name is None:
            return ([self._reply(message, "La creazione issue non è configurata per questo canale.")]
                    if _TRIGGER.search(message.text) else [])
        identities = IdentityDirectory.load(self.identities_path)
        if (not _TRIGGER.search(message.text)
                and (message.channel.adapter, message.external_user_id) not in identities.by_account):
            return []
        try:
            developer = identities.resolve(message.channel.adapter, message.external_user_id, repository)
        except ConversationError:
            return ([self._reply(message, "Non sei autorizzato a creare issue da questo canale.")]
                    if _TRIGGER.search(message.text) else [])
        if not identities.can_create(developer):
            return ([self._reply(message, "Non sei autorizzato a creare issue da questo canale.")]
                    if _TRIGGER.search(message.text) else [])
        if message.text.endswith(" --help"):
            name = message.text.split()[0].removeprefix("/")
            if name in COMMAND_HELP:
                return [self._reply(message, command_help(
                    name, language=message.language,
                    prefix="!" if message.channel.adapter == "discord" else "/"))]
            return [self._reply(message, "Unknown command; use !help.")]
        _private_directory(self.root)
        legacy_key = hashlib.sha256(f"{repository}:{developer.developer_id}".encode()).hexdigest()[:32]
        key = hashlib.sha256(
            f"{repository}:{developer.developer_id}:{message.channel.channel_key}".encode()).hexdigest()[:32]
        path = self.root / f"{key}.json"
        legacy_path = self.root / f"{legacy_key}.json"
        if not path.exists() and legacy_path.exists():
            legacy = _read_json(legacy_path)
            if legacy is not None and legacy.get("status") in {"dialogue", "creating"}:
                raise ConversationError("legacy issue draft needs reconciliation before a new conversation")
        lock_path = self.root / f"{key}.lock"
        descriptor = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        with os.fdopen(descriptor, "a+") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            current = _read_json(path) or {"schema_version": 1, "repository": repository,
                                           "actor": developer.developer_id, "status": "idle",
                                           "draft_id": None, "session_name": None,
                                           "problem_description": None,
                                           "context": None, "last_event": None,
                                           "last_response": None, "result": None}
            if (set(current) not in ({"schema_version", "repository", "actor", "status", "context",
                                     "last_event", "last_response", "result"},
                                    {"schema_version", "repository", "actor", "status", "draft_id",
                                     "context", "last_event", "last_response", "result"},
                                    {"schema_version", "repository", "actor", "status", "draft_id",
                                     "session_name", "problem_description", "context",
                                     "last_event", "last_response", "result"})
                    or current.get("schema_version") != 1 or current.get("repository") != repository
                    or current.get("actor") != developer.developer_id
                    or current.get("status") not in {"idle", "dialogue", "creating", "created", "cancelled"}
                    or current["last_event"] is not None and not isinstance(current["last_event"], str)
                    or current["last_response"] is not None and not isinstance(current["last_response"], str)
                    or current["result"] is not None and not isinstance(current["result"], dict)):
                raise ConversationError("invalid issue creation state")
            if (current.get("session_name") is not None and
                    (not isinstance(current["session_name"], str) or
                     re.fullmatch(r"issue-pending-[1-9][0-9]*/attempt-01/00-design-attempt-01",
                                  current["session_name"]) is None)):
                raise ConversationError("invalid pending issue creation session")
            if (current.get("problem_description") is not None and
                    (not isinstance(current["problem_description"], str) or
                     not current["problem_description"])):
                raise ConversationError("invalid pending issue description")
            if current["context"] is not None:
                if not isinstance(current["context"], dict):
                    raise ConversationError("invalid issue creation context")
                self._validate_context(current["context"], current["context"].get("stage"))
            if current["status"] == "creating":
                return [self._reply(message, "La creazione precedente ha esito incerto. "
                                    "Verifica GitHub e riconcilia manualmente prima di iniziare un'altra issue.")]
            if current["last_event"] == message.event_id:
                return [self._reply(message, current["last_response"])] if current["last_response"] else []
            if current["status"] in {"idle", "created", "cancelled"}:
                if not _TRIGGER.search(message.text):
                    return []
                current = {"schema_version": 1, "repository": repository,
                           "actor": developer.developer_id, "status": "dialogue", "context": None,
                           "draft_id": uuid.uuid4().hex,
                           "session_name": f"issue-pending-{uuid.uuid4().int}/attempt-01/00-design-attempt-01",
                           "problem_description": message.text,
                           "last_event": None, "last_response": None, "result": None}
            if current.get("draft_id") is None:
                current["draft_id"] = uuid.uuid4().hex
            draft_id = current["draft_id"]
            if self.contexts is None:
                raise ConversationError("issue creation needs a selected context")
            if message.text == "/context" or message.text.startswith("/context "):
                requested = message.text[9:] if message.text.startswith("/context ") else None
                if requested is not None:
                    try:
                        binding = self.contexts.choose_draft(draft_id, requested,
                                                             developer.developer_id,
                                                             message.channel.channel_key, repository)
                    except ConversationError as exc:
                        response = str(exc)
                    else:
                        response = (f"Contesto bozza: {binding['context_id']}. Descrivi ora la issue."
                                    if message.language == "it" else
                                    f"Draft context: {binding['context_id']}. Describe the issue now.")
                else:
                    choices = ", ".join(item["context_id"] for item in self.contexts.candidates())
                    response = (f"Contesti disponibili: {choices or 'nessuno'}. Usa /context <id>."
                                if message.language == "it" else
                                f"Available contexts: {choices or 'none'}. Use /context <id>.")
                current["last_event"] = message.event_id
                current["last_response"] = response
                _write_json(path, current)
                return [self._reply(message, response)]
            binding = self.contexts.bound_draft(draft_id)
            if binding is None:
                choices = ", ".join(item["context_id"] for item in self.contexts.candidates())
                response = (f"Scegli il contesto della bozza: {choices or 'nessuno'}. Usa /context <id>."
                            if message.language == "it" else
                            f"Select the draft context: {choices or 'none'}. Use /context <id>.")
                current["last_event"] = message.event_id
                current["last_response"] = response
                _write_json(path, current)
                return [self._reply(message, response)]
            if binding["repository"] != repository:
                raise ConversationError("draft context belongs to another repository")
            route = PendingRecipeRoute("issue_creation", recipe_name,
                                       Path(binding["coordinator_root"]))
            if (_BARE_TRIGGER.fullmatch(current.get("problem_description") or "")
                    and message.text.strip() and not _TRIGGER.search(message.text)):
                # Bind the first substantive reply before the first recipe plan.
                current["problem_description"] = message.text
                _write_json(path, current)
            turn_id = uuid.uuid4().hex
            inputs = {"developer_message": message.text,
                      "draft_context": json.dumps(current["context"] or {}, ensure_ascii=False),
                      "response_language": message.language}
            artifacts = self.root / "artifacts" / key / turn_id
            from .conversation_store import project_ai_selection
            ai_adapter, _ = project_ai_selection(self.worklog_root, self.config.ai_adapter,
                                                 kind="catalog")
            if not current.get("session_name") or not current.get("problem_description"):
                raise ConversationError("legacy issue draft needs reconciliation before recipe execution")
            value = self._recipe_turn(route, "dialogue", current, draft_id, ai_adapter,
                                      artifacts, turn_id,
                                      developer_message=message.text,
                                      draft_context=inputs["draft_context"])
            self._validate_step(value, current, message.text)
            response = value["response"]
            current["context"] = value["draft_context"]
            current["status"] = "cancelled" if value["status"] == "cancelled" else "dialogue"
            if value["status"] == "ready":
                current["status"] = "creating"
                current["last_event"] = message.event_id
                current["last_response"] = "Creazione della issue avviata; attendo la verifica remota."
                _write_json(path, current)
                create_id = uuid.uuid4().hex
                output = self._recipe_turn(
                    route, "create", current, draft_id, ai_adapter,
                    self.root / "artifacts" / key / create_id, create_id,
                    issue_draft=json.dumps(value["approved_draft"], ensure_ascii=False))
                draft = value["approved_draft"]
                if (not isinstance(output, dict) or set(output) != {"schema_version", "number", "url", "title", "body"}
                        or output["schema_version"] != 1 or type(output["number"]) is not int
                        or output["number"] < 1 or not isinstance(output["url"], str)
                        or output["url"] != f"https://github.com/{repository}/issues/{output['number']}"
                        or output["title"] != draft["title"] or output["body"] != draft["body"]):
                    raise ConversationError("issue creation result is uncertain; manual reconciliation required")
                current["result"] = output
                current["status"] = "created"
                if self.contexts is not None:
                    self.contexts.promote_draft(current["draft_id"], output["number"],
                                                developer.developer_id, message.channel.channel_key)
                worklog = locate_issue_worklog(self.worklog_root, output["number"])
                if worklog is not None and worklog.active:
                    IssueConversationStore(self.worklog_root, output["number"]).initialize_owner(
                        message.channel.channel_key)
                response = f"Issue #{output['number']} creata e verificata: {output['url']}"
            current["last_event"] = message.event_id
            current["last_response"] = response
            _write_json(path, current)
            return [self._reply(message, response)]
