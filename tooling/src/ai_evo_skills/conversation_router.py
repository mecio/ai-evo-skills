"""Exact local commands; free text is never interpreted as a command."""
from __future__ import annotations

import re
from dataclasses import dataclass

from .conversation_models import ConversationError


PROFILE = re.compile(r"(?:supervised-local|supervised-draft-prs|supervised-branch-only)\Z")
REFERENCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}\Z")
PLAN_SHA = re.compile(r"[0-9a-f]{64}\Z")


@dataclass(frozen=True)
class LocalCommand:
    name: str
    argument: str | None = None


def parse_command(text: str) -> LocalCommand | None:
    """Return None for natural language, including text merely resembling slash commands."""
    if not isinstance(text, str) or not text.startswith("/"):
        return None
    if text.endswith(" --help"):
        name = text.split()[0][1:]
        if re.fullmatch(r"[a-z][a-z0-9-]{2,127}", name):
            return LocalCommand("command-help", name)
        raise ConversationError("invalid help command")
    if text in {"/status", "/progress", "/progressbar", "/queue", "/stop", "/take", "/help", "/toolbar", "/oppose", "/context", "/resume", "/resume-base",
                "/usage", "/switch-ai", "/switch-ai-core", "/switch-ai-catalog",
                "/sync-base", "/investigate-error", "/rebase-branch", "/plan-info", "/plan-progress"}:
        return LocalCommand(text[1:])
    for name in ("switch-ai-core", "switch-ai-catalog", "switch-ai"):
        if text.startswith(f"/{name} "):
            adapter = text[len(name) + 2:]
            if adapter not in {"codex", "claude"}:
                raise ConversationError(f"use /{name} [codex|claude]")
            return LocalCommand(name, adapter)
    if text in {"/toolbar status", "/toolbar plan", "/toolbar execution", "/toolbar settings"}:
        return LocalCommand("toolbar", text.partition(" ")[2])
    match = re.fullmatch(r"/resolve-error ([0-9a-f]{24}) (preview|yes|no)", text)
    if match:
        return LocalCommand("resolve-error", match.group(1) + " " + match.group(2))
    if text == "/autopilot" or text.startswith("/autopilot "):
        argument = text.partition(" ")[2] or "status"
        if argument not in {"enable", "disable", "status"}:
            raise ConversationError("use /autopilot enable|disable|status")
        return LocalCommand("autopilot", argument)
    if text == "/skill":
        return LocalCommand("skill")
    if text.startswith("/skill"):
        match = re.fullmatch(r"/skill (recipe|cmd)(?: ([A-Za-z0-9][A-Za-z0-9_-]{0,63}))?", text)
        if match is None:
            raise ConversationError("use /skill recipe [name] or /skill cmd [name]")
        return LocalCommand("skill", f"{match.group(1)} {match.group(2) or ''}".strip())
    if text.startswith("/choose-context "):
        argument = text[len("/choose-context "):]
        if not re.fullmatch(r"[0-9a-f]{32} [1-9][0-9]{0,3}", argument):
            raise ConversationError("invalid context choice")
        return LocalCommand("choose-context", argument)
    if text.startswith("/context "):
        value = text[9:]
        if not REFERENCE.fullmatch(value):
            raise ConversationError("invalid /context identifier")
        return LocalCommand("context", value)
    if text == "/language":
        return LocalCommand("language")
    if text.startswith("/language"):
        if text in {"/language en", "/language it"}:
            return LocalCommand("language", text[10:])
        raise ConversationError("use /language en or /language it")
    if text == "/refine":
        return LocalCommand("refine")
    if text.startswith("/refine --answer "):
        answer = text[len("/refine --answer "):].strip()
        if not answer or len(answer) > 4000 or any(ord(char) < 32 for char in answer):
            raise ConversationError("use /refine --answer <text>")
        return LocalCommand("refine-answer", answer)
    if text.startswith("/refine "):
        prefix = "/refine --new-attempt "
        reason = text[len(prefix):].strip() if text.startswith(prefix) else ""
        if not reason or len(reason) > 2000 or any(ord(char) < 32 for char in reason):
            raise ConversationError("use /refine or /refine --new-attempt <reason>")
        return LocalCommand("refine", reason)
    if text == "/run":
        return LocalCommand("run")
    if text.startswith("/run "):
        profile = text[5:]
        if not PROFILE.fullmatch(profile):
            raise ConversationError("invalid /run profile")
        return LocalCommand("run", profile)
    if text.startswith("/approve "):
        reference = text[9:]
        if not REFERENCE.fullmatch(reference):
            raise ConversationError("invalid /approve reference")
        return LocalCommand("approve", reference)
    if text.startswith("/confirm-catalog"):
        match = re.fullmatch(r"/confirm-catalog ([0-9a-f]{32}) ([a-z][a-z0-9_-]{0,31})", text)
        if not match: raise ConversationError("invalid catalog question selection")
        return LocalCommand("confirm-catalog", match[1] + " " + match[2])
    if text.startswith("/confirm-wip"):
        match = re.fullmatch(r"/confirm-wip ([0-9a-f]{32}) (yes|no)", text)
        if not match:
            raise ConversationError("invalid pending WIP confirmation")
        return LocalCommand("confirm-wip", match[1] + " " + match[2])
    if text == "/adopt-wip":
        return LocalCommand("adopt-wip")
    if text.startswith("/adopt-wip"):
        digest = text[len("/adopt-wip "):] if text.startswith("/adopt-wip ") else ""
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ConversationError("use /adopt-wip [sha256]")
        return LocalCommand("adopt-wip", digest)
    if text == "/approve-plan":
        return LocalCommand("approve-plan")
    if text.startswith("/approve-plan"):
        digest = text[len("/approve-plan "):] if text.startswith("/approve-plan ") else ""
        if not PLAN_SHA.fullmatch(digest):
            raise ConversationError("use /approve-plan <sha256>")
        return LocalCommand("approve-plan", digest)
    if text == "/revise-plan":
        return LocalCommand("revise-plan")
    if text == "/revise-plan confirm":
        return LocalCommand("revise-plan", "confirm")
    if text.startswith("/revise-plan choices "):
        argument = text[len("/revise-plan "):]
        if not re.fullmatch(r"choices (?:context|execution_mode|workspace_mode|base_branch) [1-9][0-9]{0,3}", argument):
            raise ConversationError("use /revise-plan choices <field> <page>")
        return LocalCommand("revise-plan", argument)
    if text.startswith(("/revise-plan pick ", "/revise-plan confirm-pick ")):
        argument = text[len("/revise-plan "):]
        if not re.fullmatch(r"(?:pick|confirm-pick) [0-9a-f]{16} (?:context|execution_mode|workspace_mode|base_branch) (?:[1-9][0-9]{0,4}) [0-9a-f]{12}", argument):
            raise ConversationError("invalid plan revision choice")
        return LocalCommand("revise-plan", argument)
    if text.startswith("/revise-plan "):
        argument = text[len("/revise-plan "):]
        if not re.fullmatch(r"(?:confirm )?[0-9a-f]{64}(?: (?:context|execution_mode|workspace_mode|base_branch)=[^\s=]{1,256}){1,4}", argument):
            raise ConversationError("use /revise-plan [confirm] <sha256> field=value [field=value ...]")
        fields = [part.partition("=")[0] for part in argument.split() if "=" in part]
        if len(fields) != len(set(fields)):
            raise ConversationError("duplicate plan metadata field")
        return LocalCommand("revise-plan", argument)
    if text.startswith("/choose "):
        value = text[8:]
        if not re.fullmatch(r"[0-9a-f]{16} [a-z][a-z0-9_-]{0,31}", value):
            raise ConversationError("use /choose <question-id> <option-id>")
        return LocalCommand("choose", value)
    if text.startswith("/clarify "):
        value = text[9:]
        if not re.fullmatch(r"[0-9a-f]{16} [a-z][a-z0-9_-]{0,31}", value):
            raise ConversationError("use /clarify <question-id> <option-id>")
        return LocalCommand("clarify", value)
    if text.startswith("/discuss-choice "):
        value = text[16:]
        if not re.fullmatch(r"[0-9a-f]{16}", value):
            raise ConversationError("use /discuss-choice <question-id>")
        return LocalCommand("discuss-choice", value)
    if text.startswith("/revoke "):
        reference = text[8:]
        if not REFERENCE.fullmatch(reference):
            raise ConversationError("invalid /revoke reference")
        return LocalCommand("revoke", reference)
    if text in {"/approve", "/revoke"}:
        raise ConversationError("use /approve <reference> or /revoke <reference>")
    if re.fullmatch(r"/[a-z][a-z0-9-]{2,127}", text):
        return LocalCommand("project-skill", text[1:])
    raise ConversationError("unknown command; use /help")


def explicit_opposition(text: str) -> bool:
    return text.casefold().strip() in {"mi oppongo", "mi oppongo al cambio", "i oppose", "oppose"}


def explicit_remote_confirmation(text: str, pending: dict) -> bool:
    """Require an affirmative sentence naming this issue, attempt and effect."""
    normalized = text.casefold().strip()
    if not re.search(r"\b(autorizzo|approvo|confermo|authorize|approve)\b", normalized):
        return False
    if re.search(r"\b(non|not|no|nego|revoco)\b", normalized):
        return False
    issue = pending.get("issue")
    attempt = pending.get("attempt")
    effect = pending.get("effect")
    if not isinstance(issue, int) or not isinstance(attempt, str) or not isinstance(effect, str):
        return False
    if not re.search(rf"\bissue\s*#?\s*{issue}\b", normalized) or attempt.casefold() not in normalized:
        return False
    patterns = {
        "push_branch": r"\bpush\b|\bpubblicazione\s+(?:del\s+)?branch\b",
        "issue_implementation_plan": (r"\b(?:pubblicazione|pubblicare|aggiornamento|aggiornare|publish|update)\b"
                                      r".*\b(?:implementation.plan|piano\s+di\s+implementazione)\b"),
        "pr_create": r"\b(?:creazione|creare|crea|create)\s+(?:(?:della|la|una)\s+)?(?:pr|pull\s+request)\b",
        "pr_update": r"\b(?:aggiornamento|aggiornare|aggiorna|update)\s+(?:(?:della|la)\s+)?(?:pr|pull\s+request)\b",
        "pr_draft": (r"\b(?:bozza|draft)\s+(?:(?:della|la)\s+)?(?:pr|pull\s+request)\b"
                     r"|\b(?:pr|pull\s+request)\s+(?:in\s+)?draft\b"
                     r"|\bconversione\s+in\s+draft\s+(?:della\s+)?(?:pr|pull\s+request)\b"),
        "pr_stack_link": r"\b(?:collegamento|collegare|collega|link)\b.*\b(?:stack|pr|pull\s+request)\b",
    }
    return bool(re.search(patterns.get(effect, r"(?!)"), normalized))


def explicit_remote_revocation(text: str, current: dict) -> bool:
    normalized = text.casefold().strip()
    if not re.search(r"\b(?:revoco|annullo|revoke|cancel)\b", normalized):
        return False
    issue, attempt, effect = current.get("issue"), current.get("attempt"), current.get("effect")
    if not isinstance(issue, int) or not isinstance(attempt, str) or not isinstance(effect, str):
        return False
    return bool(re.search(rf"\bissue\s*#?\s*{issue}\b", normalized)
                and attempt.casefold() in normalized and effect.casefold() in normalized)


def clear_work_request(text: str) -> bool:
    """A narrow independent check before acting on an AI-proposed workflow."""
    normalized = text.casefold().strip()
    if re.search(r"\b(non|not|forse|maybe|se|if)\b", normalized):
        return False
    return bool(re.search(r"\b(procedi|avvia|inizia|implementa|correggi|risolvi|esegui|start|implement|fix)\b",
                          normalized))


def references_another_issue(text: str, issue: int) -> bool:
    for match in re.finditer(r"\bissue\s*#?\s*(\d+)\b|(?<!\w)#(\d+)\b", text, re.IGNORECASE):
        if int(match.group(1) or match.group(2)) != issue:
            return True
    return False


def references_another_repository(text: str, repository: str) -> bool:
    for match in re.finditer(r"https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/(?:issues|pull)/\d+",
                             text, re.IGNORECASE):
        if match.group(1).casefold() != repository.casefold():
            return True
    return False


def explicit_followup_request(text: str) -> bool:
    normalized = text.casefold()
    return bool(re.search(r"\b(annota|scrivi|registra|aggiungi|record|add)\b", normalized)
                and re.search(r"\b(follow[ -]?up|promemoria)\b", normalized)
                and not re.search(r"\b(non|not|no)\b", normalized))
