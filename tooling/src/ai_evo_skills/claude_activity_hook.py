"""Best-effort Claude permission activity, bound to an explicit issue context."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from .activity import append, decode_context, make_context, worklog_root
from .integration_sessions import claude_sessions_directory, migrate_claude_sessions
from .connector_paths import _ensure_private_directory, ensure_private_connector_ignores


SESSION_ID = re.compile(r"[A-Za-z0-9_-]{1,100}\Z")
EVENTS = ("UserPromptSubmit", "PreToolUse", "PermissionRequest", "PostToolUse",
          "PostToolUseFailure", "PostToolBatch", "Notification", "ElicitationResult",
          "SessionStart", "Stop", "SessionEnd")
HOOK_COMMAND = '"${CLAUDE_PROJECT_DIR}/.ai-evo/bin/ai-evo-skills" work activity claude-hook'


def _project_root(cwd: Path) -> Path:
    for candidate in (cwd.resolve(), *cwd.resolve().parents):
        if (candidate / ".ai-evo").exists():
            return candidate
    raise ValueError("cannot find application worktree containing .ai-evo")


def install(cwd: Path) -> bool:
    """Add local Claude hooks while preserving existing project settings."""
    project = _project_root(cwd)
    directory = project / ".claude"
    if directory.is_symlink():
        raise ValueError("Claude settings directory cannot be a symlink")
    directory.mkdir(exist_ok=True)
    path = directory / "settings.local.json"
    if path.is_symlink():
        raise ValueError("Claude settings file cannot be a symlink")
    settings = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if not isinstance(settings, dict):
        raise ValueError("Claude settings must be a JSON object")
    hooks = settings.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise ValueError("Claude hooks must be a JSON object")
    changed = False
    for event in EVENTS:
        handlers = hooks.setdefault(event, [])
        if not isinstance(handlers, list):
            raise ValueError(f"Claude {event} hooks must be a list")
        if any(not isinstance(handler, dict) for handler in handlers):
            raise ValueError(f"Claude {event} hooks contain an invalid entry")
        if not any(handler.get("matcher") in (None, "*") and
                   any(isinstance(hook, dict) and hook.get("command") == HOOK_COMMAND
                       for hook in handler.get("hooks", []))
                   for handler in handlers):
            handlers.append({"hooks": [{"type": "command", "command": HOOK_COMMAND}]})
            changed = True
    if changed:
        _write(path, settings)
    return changed


def _directory(cwd: Path) -> Path:
    root = worklog_root(cwd).resolve(strict=True)
    migrate_claude_sessions(root)
    ensure_private_connector_ignores(root)
    directory = claude_sessions_directory(root)
    _ensure_private_directory(directory.parent.parent)
    _ensure_private_directory(directory.parent)
    _ensure_private_directory(directory)
    if (directory / ".lock").is_symlink():
        raise ValueError("Claude activity lock cannot be a symlink")
    (directory / ".lock").touch(mode=0o600, exist_ok=True)
    (directory / ".lock").chmod(0o600)
    return directory


def _same_worklog(cwd: Path, bound_cwd: str) -> bool:
    return worklog_root(cwd).resolve(strict=True) == worklog_root(Path(bound_cwd)).resolve(strict=True)


def _write(path: Path, value: dict[str, Any]) -> None:
    descriptor, temporary = tempfile.mkstemp(prefix=".session-", dir=path.parent)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=True, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _path(directory: Path, session_id: str) -> Path:
    if not isinstance(session_id, str) or not SESSION_ID.fullmatch(session_id):
        raise ValueError("invalid Claude session ID")
    return directory / f"{session_id}.json"


def bind(cwd: Path, session_id: str, context_token: str) -> None:
    """Bind one native Claude session to the activity context of a planned step."""
    context = decode_context(context_token)
    directory = _directory(cwd)
    path = _path(directory, session_id)
    with (directory / ".lock").open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if path.is_symlink():
            raise ValueError("Claude session binding cannot be a symlink")
        state = {"context": context_token, "cwd": str(_project_root(cwd)), "counter": 0, "pending": []}
        if path.exists():
            previous = json.loads(path.read_text(encoding="utf-8"))
            if previous.get("pending"):
                raise ValueError("cannot change Claude activity context while an approval is pending")
            state["counter"] = previous.get("counter", 0)
        _write(path, state)


def _identity(payload: dict[str, Any]) -> str:
    raw = json.dumps([payload.get("tool_name"), payload.get("tool_input")], sort_keys=True,
                     ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _context_from_plan_result(payload: dict[str, Any]) -> str | None:
    if payload.get("hook_event_name") != "PostToolUse" or payload.get("tool_name") != "Bash":
        return None
    tool_input, response = payload.get("tool_input"), payload.get("tool_response")
    if not isinstance(tool_input, dict) or not isinstance(response, dict):
        return None
    command, stdout = tool_input.get("command"), response.get("stdout")
    if not isinstance(command, str) or not isinstance(stdout, str):
        return None
    if not any(operation in command for operation in (
        "ai-evo-skills runtime recipe advance", "ai-evo-skills runtime command plan",
    )):
        return None
    try:
        result = json.loads(stdout)
    except ValueError:
        return None
    if not isinstance(result, dict):
        return None
    activity = result.get("activity")
    if result.get("status") == "ready" and isinstance(result.get("step"), dict):
        activity = result["step"].get("activity")
    token = activity.get("note_context") if isinstance(activity, dict) else None
    if not isinstance(token, str):
        return None
    decode_context(token)
    return token


def _context_from_recipe_prompt(payload: dict[str, Any]) -> str | None:
    if payload.get("hook_event_name") != "UserPromptSubmit":
        return None
    prompt = payload.get("prompt")
    if not isinstance(prompt, str):
        return None
    match = re.fullmatch(r"/([a-z][a-z0-9-]*-recipe-[a-z0-9-]+)\s+(?:issue=)?([1-9][0-9]*)\s*", prompt.strip())
    if match is None:
        return None
    issue = int(match.group(2))
    native_session = payload["session_id"]
    if not SESSION_ID.fullmatch(native_session):
        return None
    return make_context(issue, f"issue-{issue}/claude/{native_session}", None, None,
                        "claude-human-input")["note_context"]


def _interactive_label(payload: dict[str, Any]) -> str | None:
    if payload.get("hook_event_name") != "PreToolUse":
        return None
    if payload.get("tool_name") == "ExitPlanMode":
        return "plan approval"
    if payload.get("tool_name") != "AskUserQuestion":
        return None
    questions = payload.get("tool_input", {}).get("questions")
    if isinstance(questions, list) and questions and isinstance(questions[0], dict):
        header = questions[0].get("header")
        if isinstance(header, str) and header.strip():
            return re.sub(r"[^A-Za-z0-9_.:-]", "_", header.strip())[:60]
    return "question"


def _response_question(payload: dict[str, Any]) -> bool:
    """Recognize a direct question at the end of Claude's final answer."""
    if payload.get("hook_event_name") != "Stop":
        return False
    message = payload.get("last_assistant_message")
    if not isinstance(message, str):
        return False
    lines = [line.strip() for line in message.splitlines() if line.strip()]
    if not lines:
        return False
    return bool(re.search(r"\?[\s*_'\"”’]*$", lines[-1]))


def _note(cwd: Path, context: dict[str, Any], event_id: str, status: str, message: str) -> None:
    append(cwd, context["issue"], context["session"], context["recipe"] or "",
           context["command"], message, status, event_id)


def handle(payload: dict[str, Any]) -> None:
    """Observe lifecycle hooks without granting, denying or changing tool input."""
    event = payload.get("hook_event_name")
    if event not in EVENTS:
        return
    cwd = Path(payload["cwd"]).resolve(strict=True)
    if event == "UserPromptSubmit":
        directory = _directory(cwd)
        path = _path(directory, payload["session_id"])
        if path.exists():
            with (directory / ".lock").open("a+b") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                if path.is_symlink():
                    raise ValueError("Claude session binding cannot be a symlink")
                state = json.loads(path.read_text(encoding="utf-8"))
                if _same_worklog(cwd, state["cwd"]) and state["pending"]:
                    context = decode_context(state["context"])
                    finished = list(state["pending"])
                    state["pending"].clear()
                    _write(path, state)
                    for item in finished:
                        _note(cwd, context, item["event_id"] + ":ended", "progress",
                              f"Developer input wait ended for {item['name']}")
        token = _context_from_recipe_prompt(payload)
        if token is not None:
            bind(cwd, payload["session_id"], token)
        return
    token = _context_from_recipe_prompt(payload) or _context_from_plan_result(payload)
    if token is not None:
        bind(cwd, payload["session_id"], token)
    directory = _directory(cwd)
    path = _path(directory, payload["session_id"])
    if not path.exists():
        return
    with (directory / ".lock").open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if path.is_symlink():
            raise ValueError("Claude session binding cannot be a symlink")
        state = json.loads(path.read_text(encoding="utf-8"))
        if not _same_worklog(cwd, state["cwd"]):
            return
        context = decode_context(state["context"])
        pending = state["pending"]
        if event == "Notification":
            notification = payload.get("notification_type")
            if notification not in {"permission_prompt", "elicitation_dialog", "elicitation_url_dialog"}:
                return
            if any(item["key"] == f"notification:{notification}" for item in pending) or (
                notification == "permission_prompt" and pending
            ):
                return
            state["counter"] += 1
            event_id = f"claude-input:{payload['session_id']}:{state['counter']}"
            label = "permission" if notification == "permission_prompt" else "external question"
            pending.append({"key": f"notification:{notification}", "event_id": event_id, "name": label})
            _write(path, state)
            _note(cwd, context, event_id + ":waiting", "waiting", f"Developer input requested: {label}")
            return
        interactive = _interactive_label(payload)
        if interactive is not None:
            state["counter"] += 1
            event_id = f"claude-input:{payload['session_id']}:{state['counter']}"
            key = f"id:{payload['tool_use_id']}" if payload.get("tool_use_id") else _identity(payload)
            pending.append({"key": key, "event_id": event_id, "name": interactive})
            _write(path, state)
            _note(cwd, context, event_id + ":waiting", "waiting", f"Developer input requested: {interactive}")
            return
        if event == "PermissionRequest":
            if payload.get("tool_name") in {"AskUserQuestion", "ExitPlanMode"}:
                return
            key = _identity(payload)
            state["counter"] += 1
            event_id = f"claude-permission:{payload['session_id']}:{state['counter']}"
            name = re.sub(r"[^A-Za-z0-9_.:-]", "_", str(payload.get("tool_name", "tool")))[:60]
            pending.append({"key": key, "event_id": event_id, "name": name})
            _write(path, state)
            _note(cwd, context, event_id + ":waiting", "waiting", f"Developer approval requested for {name}")
            return
        if event == "SessionStart":
            finished = [item for item in pending if not item["key"].startswith("response:")]
            pending[:] = [item for item in pending if item["key"].startswith("response:")]
        elif event in {"PostToolBatch", "ElicitationResult", "SessionEnd"}:
            finished = list(pending)
            pending.clear()
        elif event == "Stop":
            question_key = "response:" + hashlib.sha256(
                payload["last_assistant_message"].encode("utf-8")
            ).hexdigest() if _response_question(payload) else None
            if question_key and any(item["key"] == question_key for item in pending):
                return
            finished = list(pending)
            pending.clear()
            if question_key:
                state["counter"] += 1
                event_id = f"claude-question:{payload['session_id']}:{state['counter']}"
                pending.append({"key": question_key, "event_id": event_id, "name": "response"})
                _write(path, state)
                for item in finished:
                    _note(cwd, context, item["event_id"] + ":ended", "progress",
                          f"Developer input wait ended for {item['name']}")
                _note(cwd, context, event_id + ":waiting", "waiting", "Developer response requested")
                return
        else:
            key = f"id:{payload['tool_use_id']}" if payload.get("tool_use_id") else _identity(payload)
            finished = []
            for index, item in enumerate(pending):
                if item["key"] == key:
                    finished.append(pending.pop(index))
                    break
        if not finished:
            return
        _write(path, state)
        for item in finished:
            _note(cwd, context, item["event_id"] + ":ended", "progress",
                  f"Developer input wait ended for {item['name']}")
