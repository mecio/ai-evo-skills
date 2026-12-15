"""Authenticated human WIP adoption through a project-owned local handoff."""
from pathlib import Path
import re
from .conversation_models import ConversationError
from .conversation_plan_validation import local_handoff_script, _call


def wip_adoption(project: Path, coordinator: Path, issue: int, digest: str = "", actor: str = "", *, origin: dict | None = None) -> dict:
    if digest and (not re.fullmatch(r"[0-9a-f]{64}", digest) or not actor.strip()):
        raise ConversationError("WIP confirmation requires an exact digest and authenticated actor")
    script = local_handoff_script(project, coordinator, "wip_adoption")
    arguments = ["approve" if digest else "inspect", "--issue", str(issue)]
    if digest: arguments += ["--expected-sha256", digest, "--actor", actor]
    if origin is not None:
        if (set(origin) != {"adapter", "session_id", "request_id"}
                or origin["adapter"] not in {"discord", "cli", "codex", "claude"}
                or any(not isinstance(value, str) or not value for value in origin.values())):
            raise ConversationError("invalid human confirmation origin")
        for key, value in origin.items(): arguments += ["--" + key.replace('_', '-'), value]
    value = _call(script, coordinator, arguments)
    if (type(value.get("schema_version")) is not int or value["schema_version"] != 1
            or type(value.get("issue")) is not int or value["issue"] != issue
            or type(value.get("attempt")) is not int or value["attempt"] < 1
            or not isinstance(value.get("request_sha256"), str)
            or not re.fullmatch(r"[0-9a-f]{64}", value["request_sha256"])):
        raise ConversationError("invalid WIP handoff coordinates")
    if digest:
        if (value.get("status") != "adopted" or value["request_sha256"] != digest
                or not isinstance(value.get("checkpoint"), str) or not value["checkpoint"]):
            raise ConversationError("WIP adoption receipt differs from the confirmation")
    elif (value.get("status") != "ready"
            or any(not isinstance(value.get(key), str) or not value[key]
                   for key in ("assignment_id", "branch", "worktree", "wip_sha256"))
            or not isinstance(value.get("files"), list) or not value["files"]
            or any(not isinstance(item, str) for item in value["files"])):
        raise ConversationError("invalid WIP preview")
    request = value.get('human_request')
    if request is not None and (not isinstance(request, dict) or request.get('kind') != 'wip-adoption'
            or request.get('issue') != issue or request.get('request_sha256') != value['request_sha256']
            or not isinstance(request.get('question'), str) or not request['question']
            or not isinstance(request.get('options'), list) or len(request['options']) != 2
            or {item.get('id') for item in request['options'] if isinstance(item, dict)} != {'yes', 'no'}
            or any(not isinstance(item, dict) or any(not isinstance(item.get(key), str) or not item[key]
                   for key in ('id', 'label', 'description')) for item in request['options'])):
        raise ConversationError('invalid structured catalog human request')
    return value
