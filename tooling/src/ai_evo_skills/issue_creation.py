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


from .conversation_help import COMMAND_HELP, command_help


_TRIGGER = re.compile(r"(?:/new-issue\b|\b(?:crea|create|apr[io])\s+(?:una?\s+)?issue\b)", re.IGNORECASE)
_BARE_TRIGGER = re.compile(r"(?:/new-issue|(?:crea|create|apr[io])\s+(?:una?\s+)?issue)[.!?\s]*", re.IGNORECASE)
_STAGES = {"question", "draft-review", "creation-approval", "ready", "cancelled"}
_DRAFT_ACTION = re.compile(r"/confirm-draft ([0-9a-f]{64})\Z")
_CREATE_ACTION = re.compile(r"/confirm-create ([0-9a-f]{64})\Z")


def _draft_digest(context: dict[str, Any]) -> str:
    raw=json.dumps({key:context[key] for key in ('title','body','assignees')},
                   ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


def _approval_token(current: dict[str, Any]) -> str:
    if not all(isinstance(current.get(key),str) and current[key]
               for key in ('draft_id','repository','session_name')):
        raise ConversationError('issue confirmation has no bound draft session')
    raw=json.dumps({'draft_id':current['draft_id'],'repository':current['repository'],
                    'session_name':current['session_name'],
                    'draft_sha256':_draft_digest(current['context'])},
                   sort_keys=True,separators=(',',':'))
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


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
                     turn_id: str, *, post_step_guard: dict[str, Any] | None = None,
                     **extra: str) -> dict[str, Any]:
        inputs = {"conversation_phase": phase, "command_executor": ai_adapter,
                  "problem_description": current["problem_description"],
                  "worklog_session_name": current["session_name"],
                  "worklog_session_input": json.dumps({"problem_description": current["problem_description"],
                                                       "conversation_draft_id": draft_id}, ensure_ascii=False),
                  "conversation_draft_id": draft_id, **extra}
        return self.bus.execute_pending(route, draft_id=draft_id, turn_id=turn_id,
                                        adapter=ai_adapter, inputs=inputs, artifacts=artifacts,
                                        post_step_guard=post_step_guard)

    def _reply(self, message: InboundMessage, text: str,
               actions: tuple[dict[str, Any], ...] = ()) -> OutboundMessage:
        key = hashlib.sha256(message.event_id.encode()).hexdigest()
        return OutboundMessage(message.channel, "assistant_response",
                               redact_text(translate(text, message.language)),
                               f"creation:{key}", f"creation-reply:{key}", actions=actions)

    def _approval_actions(self, current: dict[str, Any]) -> tuple[dict[str, Any], ...]:
        context=current.get('context')
        if not context or context.get('stage') not in {'draft-review','creation-approval'}:
            return ()
        stage=context['stage']
        name='confirm-draft' if stage=='draft-review' else 'confirm-create'
        label='Approva questa bozza' if stage=='draft-review' else 'Autorizza creazione'
        return ({'label':label,'command':f'!{name} {_approval_token(current)}',
                 'style':1 if stage=='draft-review' else 3},)

    def _approval_response(self, message: InboundMessage, response: str,
                           current: dict[str, Any]) -> OutboundMessage:
        actions=self._approval_actions(current)
        if actions and message.channel.adapter=='discord':
            response += ('\n\nPer avanzare usa il pulsante «'+actions[0]['label']+
                         '»; il testo libero non autorizza questa fase.' if message.language=='it' else
                         '\n\nUse the “'+actions[0]['label']+
                         '” button to proceed; free-form text does not authorize this step.')
        elif actions:
            response += '\n\nPer confermare questa bozza esatta: '+actions[0]['command'].replace('!','/',1)
        return self._reply(message,response,actions if message.channel.adapter=='discord' else ())

    def _create_from_pending(self, message: InboundMessage, current: dict[str, Any],
                             developer: Any, path: Path, key: str, repository: str,
                             recipe_name: str) -> list[OutboundMessage]:
        """Resume the same recipe session; the catalog journal decides whether POST is legal."""
        if self.contexts is None or current.get('context', {}).get('stage') != 'ready':
            raise ConversationError('approved issue creation context is missing')
        draft_id=current['draft_id']
        binding=self.contexts.bound_draft(draft_id)
        if binding is None or binding['repository'] != repository:
            raise ConversationError('approved issue context is no longer bound')
        route=PendingRecipeRoute('issue_creation',recipe_name,Path(binding['coordinator_root']))
        from .conversation_store import project_ai_selection
        ai_adapter,_=project_ai_selection(self.worklog_root,self.config.ai_adapter,kind='catalog')
        draft={key:current['context'][key] for key in ('title','body','assignees')}
        draft.update(schema_version=1,creation_authorized=True)
        turn_id=uuid.uuid4().hex
        try:
            output=self._recipe_turn(route,'create',current,draft_id,ai_adapter,
                self.root/'artifacts'/key/turn_id,turn_id,
                issue_draft=json.dumps(draft,ensure_ascii=False))
        except (ConversationError,RuntimeError,ValueError) as exc:
            response=('La creazione non ha un esito verificato. Usa !reconcile-issue per '
                      'rileggere journal e GitHub senza ripetere il POST. Dettaglio: '+str(exc))
            actions=({'label':'Verifica creazione','command':'!reconcile-issue'},)
        else:
            actions=()
            if output.get('status')=='paused' and isinstance(output.get('step'),str):
                stop=output.get('output')
                if not isinstance(stop,dict):
                    raise ConversationError('invalid issue creation pause')
                if stop.get('status')=='input-required':
                    request=stop.get('human_request')
                    if not isinstance(request,dict) or request.get('issue')!=0:
                        raise ConversationError('invalid issue reconciliation request')
                    from .catalog_confirmation import present,text
                    shown=present(route.execution_root,0,request['id'],
                                  adapter=message.channel.adapter,
                                  session=message.channel.conversation_id,
                                  actor=developer.developer_id)
                    response=text(shown)
                    actions=tuple({'label':option['label'],
                        'command':f"!confirm-catalog {request['id']} {option['id']}"}
                        for option in shown['semantic']['options'])
                elif isinstance(stop.get('reason'),str) and stop['reason']:
                    response=stop['reason']+' Usa !reconcile-issue per ripetere la verifica.'
                    actions=({'label':'Rileggi GitHub','command':'!reconcile-issue'},)
                else:
                    raise ConversationError('unexpected issue creation pause')
            elif output.get('status')=='partial':
                number=output.get('number')
                if (set(output)!={'schema_version','status','number','url','session_name','reason'}
                    or output['schema_version']!=1 or type(number) is not int or number<1
                    or output['url']!=f"https://github.com/{repository}/issues/{number}"
                    or output['session_name']!=f"issue-{number}/attempt-01/00-design-attempt-01"
                    or not isinstance(output['reason'],str) or not output['reason']):
                    raise ConversationError('invalid partial issue creation result')
                response=(f"Issue #{number} creata e verificata: {output['url']}. "
                          f"Registrazione locale incompleta: {output['reason']}. "
                          'Usa !reconcile-issue per riprendere la stessa recipe senza ripetere il POST.')
                actions=({'label':'Riprendi registrazione','command':'!reconcile-issue'},)
                current['result']=output
            elif (not isinstance(output,dict)
                  or set(output)!={'schema_version','number','url','title','body'}
                  or output['schema_version']!=1 or type(output['number']) is not int
                  or output['number']<1 or output['url']!=f"https://github.com/{repository}/issues/{output['number']}"
                  or output['title']!=draft['title'] or output['body']!=draft['body']):
                raise ConversationError('issue creation result is uncertain; reconcile through the journal')
            else:
                current['result']=output;current['status']='created'
                self.contexts.promote_draft(draft_id,output['number'],developer.developer_id,
                                            message.channel.channel_key)
                worklog=locate_issue_worklog(self.worklog_root,output['number'])
                if worklog is not None and worklog.active:
                    IssueConversationStore(self.worklog_root,output['number']).initialize_owner(
                        message.channel.channel_key)
                response=f"Issue #{output['number']} creata e verificata: {output['url']}"
        current['last_event']=message.event_id;current['last_response']=response
        _write_json(path,current)
        return [self._reply(message,response,actions)]

    @staticmethod
    def _validate_context(value: Any, stage: str) -> None:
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

    @staticmethod
    def _validate_step(result: Any, prior: dict[str, Any], message: str) -> None:
        if (not isinstance(result, dict)
                or set(result) != {"schema_version", "status", "response", "draft_context", "approved_draft"}
                or result["schema_version"] != 1 or result["status"] not in _STAGES
                or not isinstance(result["response"], str) or not result["response"].strip()):
            raise ConversationError("invalid issue design step output")
        stage = result["status"]
        context = result["draft_context"]
        IssueCreationService._validate_context(context, stage)
        if stage != "ready" and result["approved_draft"] is not None:
            raise ConversationError("issue creation was proposed too early")
        previous = prior.get("context") or {}
        old_stage = previous.get("stage")
        draft_action=_DRAFT_ACTION.fullmatch(message)
        create_action=_CREATE_ACTION.fullmatch(message)
        if draft_action or create_action:
            expected='draft-review' if draft_action else 'creation-approval'
            if old_stage!=expected or (draft_action or create_action).group(1)!=_approval_token(prior):
                raise ConversationError('issue confirmation is stale or belongs to another draft stage')
        if stage == "creation-approval" and old_stage != "creation-approval":
            if (old_stage != "draft-review" or draft_action is None
                    or any(context[key] != previous[key] for key in ("title", "body", "assignees"))):
                raise ConversationError("approve the exact draft through its structured action")
        if stage == "creation-approval" and old_stage == "creation-approval" and any(
                context[key] != previous[key] for key in ("title", "body", "assignees")):
            raise ConversationError("approved issue draft changed")
        if stage == "ready":
            if old_stage != "creation-approval" or create_action is None:
                raise ConversationError("authorize creation through its separate structured action")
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
            if current["last_event"] == message.event_id:
                if not current['last_response']:
                    return []
                actions=()
                if current['status']=='creating':
                    if isinstance(current['result'],dict) and current['result'].get('status')=='partial':
                        actions=({'label':'Riprendi registrazione','command':'!reconcile-issue'},)
                    from .catalog_confirmation import pending
                    request=pending(self.worklog_root.parent,0)
                    origin=request.get('origin') if request else None
                    if (origin and origin.get('adapter')==message.channel.adapter
                            and origin.get('session')==message.channel.conversation_id
                            and origin.get('actor')==developer.developer_id):
                        actions=tuple({'label':option['label'],
                            'command':f"!confirm-catalog {request['id']} {option['id']}"}
                            for option in request['semantic']['options'])
                if current['status']=='dialogue':
                    actions=self._approval_actions(current)
                return [self._reply(message,current['last_response'],actions)]
            if current['status']=='creating':
                if message.text.startswith('/confirm-catalog '):
                    parts=message.text.split()
                    if len(parts)!=3:
                        raise ConversationError('invalid reconciliation answer')
                    from .catalog_confirmation import answer
                    answer(self.worklog_root.parent,0,parts[1],parts[2],
                           adapter=message.channel.adapter,
                           session=message.channel.conversation_id,
                           actor=developer.developer_id,received_at=message.received_at)
                elif message.text!='/reconcile-issue':
                    return [self._reply(message,'Creazione in verifica. Usa !reconcile-issue '
                                        'per rileggere journal e GitHub senza ripetere il POST.')]
                return self._create_from_pending(message,current,developer,path,key,repository,recipe_name)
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
            confirmation=_DRAFT_ACTION.fullmatch(message.text) or _CREATE_ACTION.fullmatch(message.text)
            if confirmation:
                expected='draft-review' if message.text.startswith('/confirm-draft ') else 'creation-approval'
                context=current.get('context')
                if (not context or context.get('stage')!=expected
                        or confirmation.group(1)!=_approval_token(current)):
                    raise ConversationError('issue confirmation is stale or belongs to another draft stage')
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
                                      post_step_guard={
                                          "kind": "issue-creation-dialogue", "area": "dialogue",
                                          "prior": {"context": current["context"],
                                                    "draft_id": draft_id,
                                                    "repository": repository,
                                                    "session_name": current["session_name"]},
                                          "message": message.text},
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
                return self._create_from_pending(message,current,developer,path,key,repository,recipe_name)
            current["last_event"] = message.event_id
            current["last_response"] = response
            _write_json(path, current)
            return [self._approval_response(message,response,current)]
