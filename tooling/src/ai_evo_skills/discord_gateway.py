"""Optional Discord Gateway receiver with REST recovery after reconnects."""
from __future__ import annotations

import asyncio
import re
from dataclasses import replace
from pathlib import Path
from typing import Any

from .agent_runner import CatalogAgentRunner
from .conversation_binding import resolve_discord_thread
from .conversation_models import ChannelRef, ConversationError, OutboundMessage
from .conversation_service import ConversationService
from .conversation_activity_status import completed_recipe_after_release
from .conversation_skill_catalog import project_skill_names
from .conversation_store import IssueConversationStore
from .conversation_store import _private_directory, _read_json, _write_json
from .discord_channel import (DiscordConversationSink, PROJECT_TOOLBAR_COMMANDS, ISSUE_TOOLBAR_COMMANDS, ISSUE_TOOLBAR_NAVIGATION, PROJECT_IMPORT_ACTION,
                              discord_command_text, is_user_message, normalize_discord_message)
from .discord_client import DiscordClientError, DiscordRestClient
from .discord_publisher import PublisherError, StateError, load_state
from .worklog_paths import discover_issue_worklogs
from .remote_effects import RemoteEffectGate
from .issue_creation import IssueCreationService
from .conversation_identity import IdentityDirectory, read_issue_assignees
from .conversation_language import translate
from .conversation_router import clear_work_request, parse_command
from .project_conversation import _assigned_issues_request
from .project_issue_import import ProjectIssueImportService


def _is_direct_skill_request(text: str) -> bool:
    try:
        command = parse_command(text)
    except ConversationError:
        return False
    return command is not None and command.name == "project-skill"


def _decision_interaction_raw(interaction: Any, *, parent_id: str,
                              bot_user_id: str | None,
                              project_thread_id: str | None = None) -> dict[str, Any] | None:
    data = getattr(interaction, "data", None)
    custom_id = data.get("custom_id") if isinstance(data, dict) else None
    if not isinstance(custom_id, str) or not custom_id.startswith("ai-evo:command:!"):
        return None
    source = getattr(interaction, "message", None)
    channel = getattr(interaction, "channel", None)
    if (bot_user_id is None or source is None or channel is None
            or str(getattr(getattr(source, "author", None), "id", "")) != bot_user_id
            or (str(getattr(channel, "parent_id", "")) != parent_id
                and str(getattr(channel, "id", "")) != parent_id)):
        return None
    command = custom_id[len("ai-evo:command:"):]
    creation_command = bool(re.fullmatch(r"!(?:reconcile-issue|confirm-(?:draft|create) [0-9a-f]{64})", command))
    creation_channel = str(channel.id) in {parent_id, project_thread_id}
    if creation_command and not creation_channel:
        return None
    if str(channel.id)==parent_id and not (creation_command or re.fullmatch(
            r"!confirm-catalog [0-9a-f]{32} [a-z][a-z0-9_-]{0,31}",command)):
        return None
    if not (re.fullmatch(
            r"!(?:(?:choose|clarify) [0-9a-f]{16} [a-z][a-z0-9_-]{0,31}|discuss-choice [0-9a-f]{16}|reconcile-issue|confirm-(?:draft|create) [0-9a-f]{64}|switch-ai(?:-core|-catalog)? (?:codex|claude)|(?:approve|revoke) [0-9a-f]{24}|approve-plan [0-9a-f]{64}|confirm-catalog [0-9a-f]{32} [a-z][a-z0-9_-]{0,31}|confirm-wip [0-9a-f]{32} (?:yes|no)|run supervised-(?:local|branch-only|draft-prs)|revise-plan(?: (?:confirm|choices (?:context|execution_mode|workspace_mode|base_branch) [1-9][0-9]{0,3}|(?:pick|confirm-pick) [0-9a-f]{16} (?:context|execution_mode|workspace_mode|base_branch) [1-9][0-9]{0,4} [0-9a-f]{12}))?)",
            command) or (command in PROJECT_TOOLBAR_COMMANDS or PROJECT_IMPORT_ACTION.fullmatch(command)) and str(channel.id) == project_thread_id
            or (command in ISSUE_TOOLBAR_COMMANDS or command in ISSUE_TOOLBAR_NAVIGATION
                or re.fullmatch(r"!resolve-error [0-9a-f]{24} (?:preview|yes|no)", command)
                or re.fullmatch(r"!choose-context [0-9a-f]{32} [1-9][0-9]{0,3}", command)) and str(channel.id) != project_thread_id):
        return None
    return {"_interaction": True,
            "guild_id": str(getattr(interaction.guild, "id", "")),
            "channel_id": str(channel.id), "id": str(interaction.id),
            "author": {"id": str(interaction.user.id), "bot": interaction.user.bot},
            "content": command, "timestamp": interaction.created_at.isoformat(),
            "attachments": [], "webhook_id": None}


class DiscordGatewayBridge:
    def __init__(self, worklog_root: Path, parent_id: str, guild_id: str,
                 rest: DiscordRestClient, service: ConversationService, *, workers: int = 1):
        if workers != 1:
            raise ConversationError("the Gateway bridge uses one ordered worker per thread")
        self.worklog_root = worklog_root
        self.parent_id = parent_id
        self.guild_id = guild_id
        self.rest = rest
        self.service = service
        self.sink = DiscordConversationSink(rest)
        if isinstance(getattr(service, "agent", None), CatalogAgentRunner):
            service.agent.on_usage_exhausted = self._notify_usage_exhausted
        self.queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=1000)
        # Project commands must not wait for a long-running numbered-issue turn.
        # Keep their own ordered lane so creation dialogue and context changes stay sequential.
        self.project_queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=1000)
        # A long turn in one issue must not hold messages for another issue.
        self.issue_queues: dict[str, asyncio.Queue[dict[str, Any]]] = {}
        self.issue_workers: dict[str, asyncio.Task[None]] = {}
        self._issue_workers_enabled = False
        self.bot_user_id: str | None = None
        self._announced: set[str] = set()
        self.creation = (IssueCreationService(worklog_root, service.identities_path,
                                              service.config, service.agent,
                                              getattr(service, "contexts", None))
                         if getattr(getattr(service, "config", None), "project_repository", None)
                         else None)
        repository = getattr(getattr(service, "config", None), "project_repository", None)
        self.issue_import = (ProjectIssueImportService(worklog_root, repository,
                                                      service.identities_path, parent_id, rest)
                             if repository else None)
        self.parent_cursor_path = worklog_root / "conversations" / "creation" / "parent-cursor.json"

    def _notify_usage_exhausted(self, adapter: str, turn_id: str) -> None:
        """Report a verified native AI usage limit in the project thread."""
        from .project_conversation import ProjectConversationStore

        project_thread = getattr(self.service.config, "project_thread_id", None)
        if not project_thread:
            return
        channel = ChannelRef("discord", project_thread, self.guild_id, self.parent_id)
        language = ProjectConversationStore(self.worklog_root).language(channel)
        body = (f"Limite d'uso dell'IA raggiunto per {adapter}. Le richieste IA potrebbero fallire "
                "finché il limite non si rinnova; controlla la disponibilità del provider."
                if language == "it" else
                f"AI usage limit reached for {adapter}. AI requests may fail until the limit resets; "
                "check availability with the provider.")
        key = f"ai-usage-exhausted:{adapter}:{turn_id}"
        self.sink.send(OutboundMessage(channel, "error", body, key, key))

    def unknown_project_skill(self, text: str) -> bool:
        """Check whether an apparent direct skill name is absent from the catalog."""
        command = parse_command(text)
        if command is None or command.name != "project-skill":
            return False
        contexts = getattr(self.service, "contexts", None)
        if contexts is None:
            return True
        name = command.argument or ""
        try:
            return not any(name in project_skill_names(contexts.project, kind, name)
                           for kind in ("recipe", "cmd"))
        except (ConversationError, OSError):
            return False  # Catalog failure is reported by the ordered worker.

    async def _answer_unknown_project_skill(self, raw: dict[str, Any], text: str) -> bool:
        if not _is_direct_skill_request(text):
            return False
        if not await asyncio.to_thread(self.unknown_project_skill, text):
            return False
        try:
            await asyncio.to_thread(self.process_raw, raw, advance_cursor=False)
        except (ConversationError, DiscordClientError, OSError):
            pass  # The ordered worker retries delivery without starting a skill.
        return True

    def queue_snapshot(self, channel_id: str) -> dict[str, Any]:
        """Capture pending messages on the event loop, without exposing message text."""
        pending = tuple(self.queue._queue) + tuple(
            item for queue in self.issue_queues.values() for item in queue._queue)
        same_thread = [item for item in pending if item.get("channel_id") == channel_id]
        labels = []
        for item in same_thread[:5]:
            content = item.get("content")
            try:
                command = parse_command(discord_command_text(content)) if isinstance(content, str) else None
            except ConversationError:
                command = None
            labels.append(command.name if command is not None else "message")
        return {"total": len(pending) + self.project_queue.qsize(),
                "issue": len(same_thread), "next": labels}

    def _parent_cursor(self) -> str | None:
        value = _read_json(self.parent_cursor_path)
        if value is None:
            return None
        if set(value) != {"schema_version", "message_id"} or value["schema_version"] != 1:
            raise ConversationError("invalid Discord parent cursor")
        return value["message_id"]

    def _advance_parent_cursor(self, message_id: str) -> None:
        _private_directory(self.parent_cursor_path.parent)
        previous = self._parent_cursor()
        if previous is None or int(message_id) > int(previous):
            _write_json(self.parent_cursor_path, {"schema_version": 1, "message_id": message_id})

    def run_acknowledgement(self, raw: dict[str, Any]) -> OutboundMessage | None:
        """Acknowledge a supervised request before the ordered worker starts its AI turn."""
        if self.bot_user_id is None or raw.get("channel_id") == self.parent_id:
            return None
        try:
            message = normalize_discord_message(raw, parent_id=self.parent_id,
                                                guild_id=self.guild_id, bot_user_id=self.bot_user_id)
            if (message is None or message.text not in {"/rebase-branch", "/run", "/resume", "/plan-info", "/plan-progress"}
                    and not message.text.startswith("/run ")
                    and not _is_direct_skill_request(message.text)):
                return None
            binding = resolve_discord_thread(self.worklog_root, self.parent_id, raw["channel_id"])
            language = IssueConversationStore(self.worklog_root, binding.issue).language(message.channel)
        except (ConversationError, OSError):
            return None
        rebase = message.text == "/rebase-branch"
        resume = message.text == "/resume"
        skill = not rebase and not resume and message.text != "/run" and not message.text.startswith("/run ")
        label = "rebase" if rebase else "resume" if resume else "skill" if skill else "run"
        body = ("Richiesta di rebase e ripubblicazione del branch ricevuta. Verifico autorizzazioni e contesto; "
                "seguirà l'esito del turno o un errore." if rebase else
                "Richiesta di ripresa ricevuta. Verifico l'assegnazione interrotta e il contesto; "
                "seguirà l'esito del turno o un errore." if resume else
                "Richiesta di esecuzione della skill ricevuta. Verifico autorizzazioni e contesto; "
                "seguirà l'esito del turno o un errore." if skill else
                "Richiesta di lavorazione ricevuta. Verifico autorizzazioni e contesto; "
                "seguirà l'esito del turno o un errore.")
        return OutboundMessage(
            message.channel, "command_result",
            translate(body, language),
            f"{label}-received:{message.event_id}", f"{label}-received:{message.event_id}")

    def message_acknowledgement(self, raw: dict[str, Any]) -> OutboundMessage | None:
        """Acknowledge free text before an informational or ordered turn starts."""
        if self.bot_user_id is None or raw.get("channel_id") == self.parent_id:
            return None
        try:
            message = normalize_discord_message(raw, parent_id=self.parent_id,
                                                guild_id=self.guild_id, bot_user_id=self.bot_user_id)
            if message is None or parse_command(message.text) is not None:
                return None
            binding = resolve_discord_thread(self.worklog_root, self.parent_id, raw["channel_id"])
            language = IssueConversationStore(self.worklog_root, binding.issue).language(message.channel)
        except (ConversationError, OSError):
            return None
        body = "Messaggio ricevuto. Verifico il contesto e ti risponderò; se c'è un turno in corso, la risposta seguirà la coda."
        return OutboundMessage(message.channel, "command_result", translate(body, language),
                               f"message-received:{message.event_id}",
                               f"message-received:{message.event_id}")

    def project_issues_acknowledgement(self, raw: dict[str, Any]) -> OutboundMessage | None:
        """Acknowledge a project issue lookup before the ordered worker calls GitHub."""
        from .project_conversation import ProjectConversationStore

        config = getattr(self.service, "config", None)
        if (self.bot_user_id is None or config is None
                or raw.get("channel_id") != config.project_thread_id):
            return None
        try:
            message = normalize_discord_message(raw, parent_id=self.parent_id,
                                                guild_id=self.guild_id, bot_user_id=self.bot_user_id)
            if message is None or not _assigned_issues_request(message.text.strip()):
                return None
            IdentityDirectory.load(self.service.identities_path).resolve(
                "discord", message.external_user_id, config.project_repository)
            language = ProjectConversationStore(self.worklog_root).language(message.channel)
        except (ConversationError, OSError):
            return None
        body = ("Richiesta ricevuta: sto recuperando da GitHub le issue aperte assegnate a te. "
                "Ti invierò l'elenco o un errore appena la ricerca termina." if language == "it" else
                "Request received: fetching your open assigned issues from GitHub. "
                "I'll send the list or an error when the lookup finishes.")
        key = f"project-issues-received:{message.event_id}"
        return OutboundMessage(message.channel, "command_result", body, key, key)

    def process_raw(self, raw: dict[str, Any], *, advance_cursor: bool = True,
                    inquiry_only: bool = False,
                    queue_snapshot: dict[str, Any] | None = None) -> None:
        if self.bot_user_id is None:
            raise ConversationError("Discord bot identity is unavailable")
        if raw.get("guild_id") != self.guild_id or not isinstance(raw.get("channel_id"), str):
            return
        if raw["channel_id"] == self.parent_id:
            if self.creation is None:
                return
            previous = self._parent_cursor()
            if previous is not None and int(raw["id"]) <= int(previous):
                return
            try:
                message = normalize_discord_message(raw, parent_id=self.parent_id,
                                                    guild_id=self.guild_id, bot_user_id=self.bot_user_id,
                                                    allow_parent=True)
            except ConversationError:
                if advance_cursor:
                    self._advance_parent_cursor(raw["id"])
                return
            if message is not None:
                for response in self.creation.handle(message):
                    self.sink.send(response)
            if advance_cursor:
                self._advance_parent_cursor(raw["id"])
            return
        if raw["channel_id"] == getattr(getattr(self.service, "config", None), "project_thread_id", None):
            from .project_conversation import ProjectBinding, ProjectConversationStore
            remote = self.rest.get_thread(raw["channel_id"])
            if remote["parent_id"] != self.parent_id or remote["archived"] or remote["locked"]:
                return
            message = normalize_discord_message(raw, parent_id=self.parent_id,
                                                guild_id=self.guild_id, bot_user_id=self.bot_user_id)
            if message is not None:
                project_store = ProjectConversationStore(self.worklog_root)
                message = replace(message, language=project_store.language(message.channel))
                creation_responses = (
                    self.creation.handle(message)
                    if self.creation is not None
                    and self.creation.handles_project_repository()
                    and not message.text.startswith(("/switch-ai-core", "/switch-ai-catalog", "/switch-ai"))
                    else [])
                try:
                    import_responses = (self.issue_import.handle(message)
                                        if not creation_responses and self.issue_import is not None else [])
                except (ConversationError, PublisherError, OSError) as exc:
                    import_responses = [OutboundMessage(
                        message.channel, "error", str(exc), message.event_id + ":issue-import-error",
                        message.event_id + ":issue-import-error")]
                responses = (creation_responses or import_responses or
                             self.service.handle(ProjectBinding("discord", raw["channel_id"]), message))
                for response in responses:
                    self.sink.send(response)
            if advance_cursor:
                ProjectConversationStore(self.worklog_root).advance_inbound_cursor(
                    "discord", raw["channel_id"], raw["id"])
            return
        try:
            binding = resolve_discord_thread(self.worklog_root, self.parent_id,
                                             raw["channel_id"])
        except ConversationError:
            return  # Unmanaged or closed threads never start an AI command.
        remote_thread = self.rest.get_thread(raw["channel_id"])
        if (remote_thread["parent_id"] != self.parent_id or remote_thread["archived"]
                or remote_thread["locked"]):
            return
        store = IssueConversationStore(self.worklog_root, binding.issue)
        try:
            message = normalize_discord_message(raw, parent_id=self.parent_id,
                                                guild_id=self.guild_id, bot_user_id=self.bot_user_id)
        except ConversationError:
            if advance_cursor:
                store.advance_inbound_cursor("discord", raw["channel_id"], raw["id"])
            return
        if message is None:
            if advance_cursor:
                store.advance_inbound_cursor("discord", raw["channel_id"], raw["id"])
            return
        if inquiry_only:
            responses = self.service.handle(binding, message, inquiry_only=True)
        elif queue_snapshot is not None:
            responses = self.service.handle(binding, message, queue_snapshot=queue_snapshot)
        else:
            responses = self.service.handle(binding, message)
        for response in responses:
            self.sink.send(response)
        if advance_cursor:
            store.advance_inbound_cursor("discord", message.channel.conversation_id, message.message_id)

    def inquiry_during_work(self, raw: dict[str, Any]) -> bool:
        """Allow an informational AI turn while the ordered worker executes a recipe."""
        content = raw.get("content")
        if not isinstance(content, str):
            return False
        text = discord_command_text(content)
        try:
            if parse_command(text) is not None:
                return False
            binding = resolve_discord_thread(self.worklog_root, self.parent_id, raw["channel_id"])
            store = IssueConversationStore(self.worklog_root, binding.issue)
            if store.snapshot()["active_work"] is None or store.get_pending() is not None:
                return False
        except (ConversationError, OSError, KeyError):
            return False
        if clear_work_request(text) or re.search(r"\b(autorizzo|approvo|confermo|revoco|annullo|authorize|approve|revoke)\b", text, re.I):
            return False
        return bool("?" in text or re.match(
            r"^\s*(come|cosa|perché|quando|quanto|dove|sei|stato|a che punto|what|how|why|where|when|status)\b",
            text, re.I))

    def recover(self) -> list[dict[str, Any]]:
        """Return missed managed-thread messages without changing the durable cursor."""
        found: list[dict[str, Any]] = []
        if self.creation is not None:
            parent_cursor = self._parent_cursor()
            if parent_cursor is None:
                baseline = self.rest.messages_after(self.parent_id, None, max_messages=1)
                if baseline:
                    self._advance_parent_cursor(baseline[-1]["id"])
            else:
                while True:
                    batch = self.rest.messages_after(self.parent_id, parent_cursor, max_messages=1000)
                    for raw in batch:
                        found.append({**raw, "guild_id": raw.get("guild_id") or self.guild_id,
                                      "channel_id": self.parent_id})
                    if len(batch) < 1000:
                        break
                    parent_cursor = batch[-1]["id"]
        for thread in self.rest.list_threads(self.parent_id):
            if thread["archived"] or thread["locked"]:
                continue
            if thread["id"] == getattr(getattr(self.service, "config", None), "project_thread_id", None):
                from .project_conversation import ProjectConversationStore
                store = ProjectConversationStore(self.worklog_root)
                cursor = store.inbound_cursor("discord", thread["id"])
                if cursor is None:
                    baseline = self.rest.messages_after(thread["id"], None, max_messages=1)
                    if baseline:
                        store.advance_inbound_cursor("discord", thread["id"], baseline[-1]["id"])
                    continue
                while True:
                    batch = self.rest.messages_after(thread["id"], cursor, max_messages=1000)
                    found.extend({**raw, "guild_id": raw.get("guild_id") or self.guild_id,
                                  "channel_id": thread["id"]} for raw in batch)
                    if len(batch) < 1000:
                        break
                    cursor = batch[-1]["id"]
                continue
            try:
                binding = resolve_discord_thread(self.worklog_root, self.parent_id, thread["id"])
            except ConversationError:
                continue
            cursor = IssueConversationStore(self.worklog_root, binding.issue).inbound_cursor("discord", thread["id"])
            if cursor is None:
                baseline = self.rest.messages_after(thread["id"], None, max_messages=1)
                if baseline:
                    IssueConversationStore(self.worklog_root, binding.issue).advance_inbound_cursor(
                        "discord", thread["id"], baseline[-1]["id"])
                pages = []
            else:
                pages = []
                while True:
                    batch = self.rest.messages_after(thread["id"], cursor, max_messages=1000)
                    pages.append(batch)
                    if len(batch) < 1000:
                        break
                    cursor = batch[-1]["id"]
            for page in pages:
                for raw in page:
                    found.append({**raw, "guild_id": raw.get("guild_id") or self.guild_id,
                                  "channel_id": thread["id"]})
        return sorted(found, key=lambda item: int(item["id"]))

    async def _worker(self, queue: asyncio.Queue[dict[str, Any]] | None = None) -> None:
        queue = self.queue if queue is None else queue
        while True:
            raw = await queue.get()
            try:
                if raw.get("_auto_continuation"):
                    await asyncio.to_thread(self.process_auto_continuation, raw)
                elif raw.get("_interaction"):
                    await asyncio.to_thread(self.process_raw, raw, advance_cursor=False)
                else:
                    await asyncio.to_thread(self.process_raw, raw)
            except (ConversationError, DiscordClientError, StateError, OSError) as exc:
                # The cursor is not advanced on failure; REST recovery can retry.
                print(f"Discord conversation delivery failed: {str(exc)[:300]}")
            finally:
                queue.task_done()

    def recovered_continuations(self) -> list[dict[str, Any]]:
        """Schedule completed checkpoints in their issue worker lanes."""
        if self.bot_user_id is None:
            return []
        ready = []
        for worklog in discover_issue_worklogs(self.worklog_root):
            if not worklog.active:
                continue
            completed = completed_recipe_after_release(worklog.path, worklog.issue)
            if completed is None:
                continue
            published = load_state(worklog.path / "discord" / "state.json", worklog.issue)
            thread = published.get("thread")
            if (not isinstance(thread, dict) or thread.get("channel_id") != self.parent_id
                    or thread.get("archived") or thread.get("locked")):
                continue
            store = IssueConversationStore(self.worklog_root, worklog.issue)
            state = store.snapshot()
            if (state["owner_channel"] != "discord" or state["active_work"] is not None
                    or store.get_pending() is not None or store.cancel_request() is not None):
                continue
            key = f"auto-continuation:{worklog.issue}:{completed['session']}"
            if key not in self._announced:
                ready.append({"_auto_continuation": True, "_auto_key": key,
                              "issue": worklog.issue, "channel_id": thread["id"]})
        return ready

    def process_auto_continuation(self, raw: dict[str, Any]) -> None:
        binding = resolve_discord_thread(self.worklog_root, self.parent_id, raw["channel_id"])
        if binding.issue != raw["issue"]:
            return
        thread = self.rest.get_thread(raw["channel_id"])
        if thread["parent_id"] != self.parent_id or thread["archived"] or thread["locked"]:
            return
        channel = ChannelRef("discord", raw["channel_id"], self.guild_id, self.parent_id)
        response = self.service.continue_completed_recipe(binding, channel)
        if response is not None:
            self.sink.send(response)

    async def _enqueue(self, raw: dict[str, Any]) -> None:
        project_thread = getattr(getattr(self.service, "config", None), "project_thread_id", None)
        channel_id = raw.get("channel_id")
        if channel_id == project_thread:
            queue = self.project_queue
        elif self._issue_workers_enabled and isinstance(channel_id, str) and channel_id != self.parent_id:
            queue = self.issue_queues.setdefault(channel_id, asyncio.Queue(maxsize=1000))
            await queue.put(raw)
            worker = self.issue_workers.get(channel_id)
            if worker is None or worker.done():
                self.issue_workers[channel_id] = asyncio.create_task(self._worker(queue))
            return
        else:
            queue = self.queue
        await queue.put(raw)

    async def handle_decision_interaction(self, interaction: Any) -> None:
        raw = _decision_interaction_raw(interaction, parent_id=self.parent_id,
                                        bot_user_id=self.bot_user_id,
                                        project_thread_id=getattr(
                                            getattr(getattr(self, "service", None), "config", None),
                                            "project_thread_id", None))
        if raw is None:
            return
        toolbar = raw["content"] in PROJECT_TOOLBAR_COMMANDS | frozenset(ISSUE_TOOLBAR_COMMANDS) | ISSUE_TOOLBAR_NAVIGATION
        command = raw["content"]
        receipt = (f"Comando ricevuto: `{command}`. Lo elaboro in ordine di arrivo; l'esito comparirà in questo thread."
                   if toolbar else
                   f"Scelta ricevuta: `{command}`. La elaboro in ordine di arrivo; l'esito comparirà in questo thread. "
                   "Puoi usare !queue per controllare l'attesa.")
        await interaction.response.send_message(receipt, ephemeral=False)
        await self._enqueue(raw)

    def tick_handoffs(self) -> None:
        if self.bot_user_id is None:
            return
        for worklog in discover_issue_worklogs(self.worklog_root):
            if not worklog.active:
                continue
            published = load_state(worklog.path / "discord" / "state.json", worklog.issue)
            thread = published.get("thread")
            if (not isinstance(thread, dict) or thread.get("channel_id") != self.parent_id
                    or thread.get("archived") or thread.get("locked")):
                continue
            store = IssueConversationStore(self.worklog_root, worklog.issue)
            channel = ChannelRef("discord", thread["id"], self.guild_id, self.parent_id)
            language = store.language(channel)
            try:
                self.service.advance_handoff(worklog.issue)
            except ConversationError:
                continue  # Another issue's incomplete metadata must not suppress this issue's notifications.
            state = store.snapshot()
            challenge = state["challenge"]
            if challenge and challenge["owner_channel"] == "discord":
                key = f"challenge:{worklog.issue}:{challenge['request_id']}"
                if key not in self._announced:
                    self.sink.send(OutboundMessage(
                        channel, "handoff_request",
                        translate(f"È stato chiesto il cambio del canale di dialogo per issue #{worklog.issue}. "
                                  "Puoi rispondere /oppose entro 10 secondi; una lavorazione in corso termina prima del cambio.", language),
                        key, key))
                    self._announced.add(key)
            for event in state["handoff_events"]:
                if event["requester_channel"] != "discord":
                    continue
                key = f"handoff:{worklog.issue}:{event['request_id']}:{event['status']}"
                if key in self._announced:
                    continue
                result = ("Il bastone è passato a Discord." if event["status"] == "transferred" else
                          "La richiesta di cambio è stata annullata dal canale titolare."
                          if event["status"] == "cancelled" else
                          "La richiesta di cambio è stata annullata: l'attore non è più autorizzato.")
                self.sink.send(OutboundMessage(channel, "handoff_result", translate(result, language), key, key))
                self._announced.add(key)
            from .catalog_confirmation import pending as catalog_pending, present as catalog_present, text as catalog_text
            catalog_request = catalog_pending(self.worklog_root.parent, worklog.issue)
            if catalog_request and catalog_request.get('delivery_adapter') == 'discord' and state.get('owner_channel') == channel.channel_key:
                key = f"catalog-question:{worklog.issue}:{catalog_request['id']}"
                if key not in self._announced:
                    catalog_request = catalog_present(self.worklog_root.parent, worklog.issue, catalog_request['id'],
                                                      adapter='discord', session=channel.conversation_id)
                    self.sink.send(OutboundMessage(channel, 'input_request', catalog_text(catalog_request), key, key,
                        actions=tuple({'label': option['label'], 'command': f"!confirm-catalog {catalog_request['id']} {option['id']}"}
                                      for option in catalog_request['semantic']['options'])))
                    self._announced.add(key)
            pending = RemoteEffectGate(self.worklog_root.parent, self.worklog_root, worklog.issue).pending()
            if pending and pending["status"] == "pending":
                key = f"approval:{worklog.issue}:{pending['request_id']}"
                if key not in self._announced:
                    if 'presentation' in pending:
                        from .remote_effect_presentation import present
                        view = present(pending, language)
                        self.sink.send(OutboundMessage(channel, "approval_request", view['text'], key, key,
                            actions=({'label': view['approve_label'], 'command': f"!approve {pending['request_id']}"},
                                     {'label': view['decline_label'], 'command': f"!revoke {pending['request_id']}"})))
                    else:
                        self.sink.send(OutboundMessage(
                            channel, "approval_request",
                            translate(f"Conferma richiesta per issue #{worklog.issue}, {pending['attempt']}: "
                            f"{pending['effect']} su {pending['target']} "
                            f"(versione {pending['resource_version']}). "
                            f"Riferimento {pending['request_id']}. "
                            "Un Assignee può rispondere con una conferma esplicita che nomina effetto, issue e tentativo, "
                            "oppure /approve <riferimento>.", language), key, key,
                            actions=({"label": "Approva push" if pending["effect"] == "push_branch" else "Approva",
                                      "command": f"!approve {pending['request_id']}"},)))
                    self._announced.add(key)

    async def _ticker(self) -> None:
        cycles = 0
        while True:
            try:
                await asyncio.to_thread(self.tick_handoffs)
                for continuation in await asyncio.to_thread(self.recovered_continuations):
                    await self._enqueue(continuation)
                    self._announced.add(continuation["_auto_key"])
                cycles += 1
                if cycles % 30 == 0 and self.bot_user_id is not None:
                    for raw in await asyncio.to_thread(self.recover):
                        await self._enqueue(raw)
            except (ConversationError, DiscordClientError, StateError, OSError) as exc:
                print(f"Discord handoff notification failed: {str(exc)[:300]}")
            await asyncio.sleep(1)

    def run(self, token: str) -> None:
        try:
            import discord  # type: ignore[import-not-found]
        except ImportError as exc:
            raise ConversationError("Discord Gateway requires the optional discord.py package") from exc
        intents = discord.Intents.none()
        intents.guilds = True
        intents.guild_messages = True
        intents.message_content = True
        client = discord.Client(intents=intents)

        @client.event
        async def on_ready() -> None:
            if client.user is None:
                return
            self.bot_user_id = str(client.user.id)
            self.sink.bot_user_id = self.bot_user_id
            for raw in await asyncio.to_thread(self.recover):
                await self._enqueue(raw)

        @client.event
        async def on_resumed() -> None:
            for raw in await asyncio.to_thread(self.recover):
                await self._enqueue(raw)

        @client.event
        async def on_message(message: Any) -> None:
            channel = message.channel
            if (getattr(channel, "parent_id", None) != int(self.parent_id)
                    and int(getattr(channel, "id", 0)) != int(self.parent_id)):
                return
            raw = {
                "guild_id": str(getattr(message.guild, "id", "")),
                "channel_id": str(channel.id),
                "id": str(message.id),
                "author": {"id": str(message.author.id), "bot": message.author.bot},
                "type": message.type.value,
                "content": message.content,
                "timestamp": message.created_at.isoformat(),
                "attachments": [{"id": str(item.id)} for item in message.attachments],
                "webhook_id": str(message.webhook_id) if message.webhook_id else None,
            }
            if not is_user_message(raw):
                return
            command_text = discord_command_text(message.content)
            if raw["channel_id"] == getattr(getattr(self.service, "config", None), "project_thread_id", None):
                if _assigned_issues_request(command_text.strip()):
                    try:
                        acknowledgment = await asyncio.to_thread(self.project_issues_acknowledgement, raw)
                        if acknowledgment is not None:
                            await asyncio.to_thread(self.sink.send, acknowledgment)
                    except (ConversationError, DiscordClientError, OSError):
                        pass  # The project worker returns the final result or error.
                await self._enqueue(raw)
                return
            if command_text.endswith(" --help"):
                try:
                    await asyncio.to_thread(self.process_raw, raw, advance_cursor=False)
                except (ConversationError, DiscordClientError, OSError):
                    pass  # The ordered worker retries delivery.
            elif command_text == "/stop" and self.bot_user_id is not None:
                try:
                    binding = resolve_discord_thread(self.worklog_root, self.parent_id, raw["channel_id"])
                    normalized = normalize_discord_message(raw, parent_id=self.parent_id,
                                                           guild_id=self.guild_id, bot_user_id=self.bot_user_id)
                    if normalized is not None:
                        outcome = await asyncio.to_thread(self.service.signal_stop, binding, normalized)
                        if outcome == "cancellation-requested":
                            acknowledgment = OutboundMessage(
                                normalized.channel, "command_result",
                                translate("Interruzione richiesta. Attendo la riconciliazione prima di dichiarare il turno fermato.",
                                          IssueConversationStore(self.worklog_root, binding.issue).language(normalized.channel)),
                                f"stop:{normalized.event_id}", f"stop-ack:{normalized.event_id}")
                            await asyncio.to_thread(self.sink.send, acknowledgment)
                except (ConversationError, DiscordClientError, OSError):
                    pass  # The queued command returns the precise denial or recovery result.
            elif command_text == "/take":
                try:
                    binding = resolve_discord_thread(self.worklog_root, self.parent_id, raw["channel_id"])
                    metadata = read_issue_assignees(binding.issue_path, binding.issue)
                    identities = IdentityDirectory.load(self.service.identities_path)
                    developer = identities.resolve("discord", raw["author"]["id"], metadata["repository"])
                    if not identities.assignee(developer, metadata):
                        raise ConversationError("not an Assignee")
                    state = IssueConversationStore(self.worklog_root, binding.issue).snapshot()
                    if state["active_work"] is not None or not self.queue.empty():
                        acknowledgement = OutboundMessage(
                            ChannelRef("discord", raw["channel_id"], self.guild_id, self.parent_id),
                            "handoff_request",
                            translate("Richiesta di acquisizione ricevuta e in coda: è in corso una lavorazione "
                                      "o ci sono messaggi precedenti. Riceverai l'esito nell'ordine di arrivo.",
                                      IssueConversationStore(self.worklog_root, binding.issue).language(
                                          ChannelRef("discord", raw["channel_id"], self.guild_id, self.parent_id))),
                            f"take-queued:{raw['id']}", f"take-queued:{raw['id']}")
                        await asyncio.to_thread(self.sink.send, acknowledgement)
                except (ConversationError, DiscordClientError, OSError):
                    pass
            elif await self._answer_unknown_project_skill(raw, command_text):
                pass  # Answered now; ordered replay only advances the durable cursor.
            elif (command_text in {"/run", "/rebase-branch", "/resume", "/plan-info", "/plan-progress"}
                  or command_text.startswith("/run ")
                  or _is_direct_skill_request(command_text)):
                try:
                    acknowledgment = await asyncio.to_thread(self.run_acknowledgement, raw)
                    if acknowledgment is not None:
                        await asyncio.to_thread(self.sink.send, acknowledgment)
                except (ConversationError, DiscordClientError, OSError):
                    pass  # The ordered worker still returns the final result or error.
            elif (raw["channel_id"] == getattr(getattr(self.service, "config", None), "project_thread_id", None)
                  and _assigned_issues_request(command_text.strip())):
                try:
                    acknowledgment = await asyncio.to_thread(self.project_issues_acknowledgement, raw)
                    if acknowledgment is not None:
                        await asyncio.to_thread(self.sink.send, acknowledgment)
                except (ConversationError, DiscordClientError, OSError):
                    pass  # The ordered worker still returns the final result or error.
            elif not command_text.startswith("/"):
                try:
                    acknowledgment = await asyncio.to_thread(self.message_acknowledgement, raw)
                    if acknowledgment is not None:
                        await asyncio.to_thread(self.sink.send, acknowledgment)
                except (ConversationError, DiscordClientError, OSError):
                    pass  # The ordered worker still handles the message.
                if self.inquiry_during_work(raw):
                    try:
                        await asyncio.to_thread(self.process_raw, raw, advance_cursor=False,
                                                inquiry_only=True)
                    except (ConversationError, DiscordClientError, OSError):
                        pass  # The ordered worker retries delivery after the work turn.
            elif command_text == "/queue":
                try:
                    await asyncio.to_thread(self.process_raw, raw, advance_cursor=False,
                                            queue_snapshot=self.queue_snapshot(raw["channel_id"]))
                except (ConversationError, DiscordClientError, OSError):
                    pass  # The ordered worker retries without skipping older messages.
            elif (command_text in {"/status", "/progress", "/progressbar", "/oppose", "/help", "/toolbar", "/context",
                                   "/language en", "/language it"}
                  or command_text.startswith("/context ")
                  or command_text.startswith("/autopilot")
                  or command_text.startswith("/skill")
                  or command_text.startswith(("/approve ", "/revoke "))):
                try:
                    await asyncio.to_thread(self.process_raw, raw, advance_cursor=False)
                except (ConversationError, DiscordClientError, OSError):
                    pass  # The ordered worker retries without skipping older messages.
            await self._enqueue(raw)

        @client.event
        async def on_interaction(interaction: Any) -> None:
            await self.handle_decision_interaction(interaction)

        async def main() -> None:
            self._issue_workers_enabled = True
            worker = asyncio.create_task(self._worker())
            project_worker = asyncio.create_task(self._worker(self.project_queue))
            ticker = asyncio.create_task(self._ticker())
            try:
                await client.start(token)
            finally:
                self._issue_workers_enabled = False
                worker.cancel()
                project_worker.cancel()
                for issue_worker in self.issue_workers.values():
                    issue_worker.cancel()
                ticker.cancel()
                await asyncio.gather(worker, project_worker, ticker, *self.issue_workers.values(),
                                     return_exceptions=True)
                self.issue_workers.clear()
                await client.close()

        asyncio.run(main())
