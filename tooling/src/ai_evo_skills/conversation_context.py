"""Repository-wide, issue-scoped checkout bindings for conversation turns."""
from __future__ import annotations

import fcntl
import json
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from .conversation_models import ConversationError
from .conversation_store import _private_directory, _read_json, _write_json
from .discord_publisher import load_state
from .worklog_paths import locate_issue_worklog
from .activity import validate_coordinates
from .conversation_identity import read_issue_assignees
from .yaml_loading import load_strict_yaml


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(("git", "-C", str(root), *args), capture_output=True, text=True,
                            check=False, timeout=15)
    if result.returncode or len(result.stdout) > 256_000:
        raise ConversationError("cannot inspect Git worktrees")
    return result.stdout.strip()


def _common_dir(root: Path) -> Path:
    return Path(_git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve(strict=True)


class ConversationContexts:
    def __init__(self, project: Path, worklog_root: Path):
        self.project = project.resolve(strict=True)
        self.worklog_root = worklog_root.resolve(strict=True)
        self.common_dir = _common_dir(self.project)
        self.directory = self.worklog_root / "conversations" / "context"

    def _script(self) -> Path:
        catalog = (self.project / ".ai-evo-prj").resolve(strict=True)
        index = catalog / "skills" / "config" / "conversations.yaml"
        try:
            data = load_strict_yaml(index.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, yaml.YAMLError) as exc:
            raise ConversationError("cannot read catalog conversation context index") from exc
        if (not isinstance(data, dict) or type(data.get("context_probe_protocol")) is not int
                or data["context_probe_protocol"] != 1
                or not isinstance(data.get("context_probe_script"), str)
                or not re.fullmatch(r"scripts/[A-Za-z0-9_.-]+", data["context_probe_script"])):
            raise ConversationError("catalog conversation context probe is not configured")
        script = catalog / data["context_probe_script"]
        if (script.is_symlink() or not script.is_file() or not os.access(script, os.X_OK)
                or not script.resolve(strict=True).is_relative_to(catalog)):
            raise ConversationError("catalog conversation context probe is unsafe")
        return script

    def _probe(self, *args: str) -> dict[str, Any]:
        try:
            result = subprocess.run((str(self._script()), *args), cwd=self.project,
                                    capture_output=True, text=True, timeout=30, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ConversationError("catalog context probe is unavailable") from exc
        if result.returncode or len(result.stdout) > 128_000:
            raise ConversationError("catalog context probe failed; inspect local configuration")
        try:
            value = json.loads(result.stdout)
        except ValueError as exc:
            raise ConversationError("catalog context probe returned invalid JSON") from exc
        if (not isinstance(value, dict) or value.get("schema_version") != 1
                or value.get("repository_common_dir") != str(self.common_dir)):
            raise ConversationError("catalog context probe returned another repository")
        return value

    def candidates(self) -> list[dict[str, str]]:
        output = _git(self.project, "worktree", "list", "--porcelain")
        result: list[dict[str, str]] = []
        roots: set[Path] = set()
        for block in output.split("\n\n"):
            first = block.splitlines()[0] if block else ""
            if not first.startswith("worktree "):
                continue
            root = Path(first[9:]).resolve()
            if root in roots or not root.is_dir():
                continue
            try:
                if _common_dir(root) != self.common_dir:
                    continue
            except (OSError, ConversationError):
                continue
            if (not (root / ".ai-evo-work").exists()
                    or (root / ".ai-evo-work").resolve() != self.worklog_root
                    or (root / ".ai-evo-prj").resolve() != (self.project / ".ai-evo-prj").resolve()):
                continue
            roots.add(root)
            value = self._probe("checkout", "--repository-root", str(self.project),
                                "--candidate", str(root))
            if (set(value) != {"schema_version", "operation", "status", "reason",
                               "repository_common_dir", "candidate"}
                    or value["operation"] != "checkout"
                    or value["status"] not in {"eligible", "ineligible"}):
                raise ConversationError("invalid catalog checkout response")
            if value["status"] != "eligible":
                continue
            candidate = value["candidate"]
            if (not isinstance(candidate, dict)
                    or set(candidate) != {"root", "common_dir", "context_id", "trunk_ref",
                                          "head_ref", "is_subworktree"}
                    or candidate["root"] != str(root)
                    or candidate["common_dir"] != str(self.common_dir)
                    or not isinstance(candidate["context_id"], str) or not candidate["context_id"]
                    or not isinstance(candidate["trunk_ref"], str)
                    or candidate["head_ref"] != candidate["trunk_ref"]
                    or candidate["is_subworktree"] is not False):
                raise ConversationError("invalid eligible catalog checkout")
            if _git(root, "symbolic-ref", "-q", "HEAD") != candidate["trunk_ref"]:
                raise ConversationError("catalog checkout does not match Git HEAD")
            result.append({"context_id": candidate["context_id"],
                           "trunk_ref": candidate["trunk_ref"], "coordinator_root": str(root)})
        if len({item["context_id"] for item in result}) != len(result):
            raise ConversationError("ambiguous catalog conversation contexts")
        return result

    def evidence(self, issue: int) -> dict[str, Any]:
        value = self._probe("evidence", "--repository-root", str(self.project),
                            "--kind", "issue", "--issue", str(issue))
        subject = value.get("subject")
        if (value.get("operation") != "evidence" or value.get("status") not in {"proven", "none", "conflict"}
                or not isinstance(subject, dict) or subject.get("kind") != "issue"
                or subject.get("issue") != issue or subject.get("session") is not None
                or value.get("attempt_resolution") not in {"explicit", "index", "legacy_unique",
                                                            "legacy_lineage", "absent", "ambiguous"}
                or not isinstance(value.get("sources"), list)):
            raise ConversationError("invalid catalog context evidence")
        attempt = subject.get("attempt")
        if (value["attempt_resolution"] in {"absent", "ambiguous"}) != (attempt is None):
            raise ConversationError("invalid catalog attempt resolution")
        if value["status"] == "proven":
            selected = value.get("selected")
            if not isinstance(selected, dict) or not {"context_id", "trunk_ref", "coordinator_root"} <= set(selected):
                raise ConversationError("invalid proven catalog context")
        elif value.get("selected") is not None:
            raise ConversationError("invalid catalog context evidence")
        return value

    def _path(self, issue: int) -> Path:
        if type(issue) is not int or issue < 1:
            raise ConversationError("invalid issue for context binding")
        return self.directory / f"issue-{issue}.json"

    def _draft_path(self, draft_id: str) -> Path:
        if not re.fullmatch(r"[a-f0-9]{32}", draft_id):
            raise ConversationError("invalid conversation draft ID")
        return self.directory / f"draft-{draft_id}.json"

    def bound_draft(self, draft_id: str) -> dict[str, Any] | None:
        value = _read_json(self._draft_path(draft_id))
        if value is None:
            return None
        if (set(value) != {"schema_version", "draft_id", "repository", "repository_common_dir", "context_id",
                           "trunk_ref", "coordinator_root", "revision", "source", "actor", "channel",
                           "selected_at"} or value["schema_version"] != 1 or value["draft_id"] != draft_id
                or value["repository_common_dir"] != str(self.common_dir)
                or not isinstance(value["repository"], str)
                or type(value["revision"]) is not int or value["revision"] < 1):
            raise ConversationError("invalid draft context binding")
        if not any(all(item[key] == value[key] for key in ("context_id", "trunk_ref", "coordinator_root"))
                   for item in self.candidates()):
            raise ConversationError("bound draft checkout is unavailable or changed")
        return value

    def choose_draft(self, draft_id: str, context_id: str, actor: str, channel: str,
                     repository: str) -> dict[str, Any]:
        candidate = next((item for item in self.candidates() if item["context_id"] == context_id), None)
        if candidate is None:
            raise ConversationError("unknown or ineligible conversation context")
        _private_directory(self.directory.parent)
        _private_directory(self.directory)
        path = self._draft_path(draft_id)
        fd = os.open(self.directory / "bindings.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            current = self.bound_draft(draft_id)
            if current is not None:
                if (current["actor"] != actor or current["channel"] != channel
                        or current["repository"] != repository
                        or any(current[key] != candidate[key]
                               for key in ("context_id", "trunk_ref", "coordinator_root"))):
                    raise ConversationError("draft context is already assigned")
                return current
            value = {"schema_version": 1, "draft_id": draft_id,
                     "repository_common_dir": str(self.common_dir), "repository": repository, **candidate,
                     "revision": 1, "source": "assignee", "actor": actor, "channel": channel,
                     "selected_at": datetime.now(timezone.utc).isoformat()}
            _write_json(path, value)
            return value
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

    def promote_draft(self, draft_id: str, issue: int, actor: str, channel: str) -> dict[str, Any]:
        draft = self.bound_draft(draft_id)
        if draft is None or draft["actor"] != actor or draft["channel"] != channel:
            raise ConversationError("draft has no verified context to promote")
        candidate = {key: draft[key] for key in ("context_id", "trunk_ref", "coordinator_root")}
        return self._write_binding(issue, candidate, source="draft-promotion",
                                   actor=actor, channel=channel, repository=draft["repository"])

    def _read_binding(self, issue: int) -> dict[str, Any] | None:
        value = _read_json(self._path(issue))
        if value is not None and (set(value) != {"schema_version", "issue", "repository", "repository_common_dir",
                                                  "context_id", "trunk_ref", "coordinator_root",
                                                  "revision", "source", "actor", "channel", "selected_at"}
                                  or value["schema_version"] != 1 or value["issue"] != issue
                                  or value["repository_common_dir"] != str(self.common_dir)
                                  or not isinstance(value["repository"], str)
                                  or type(value["revision"]) is not int or value["revision"] < 1):
            raise ConversationError("invalid issue context binding")
        return value

    def _issue_repository(self, issue: int) -> str:
        worklog = locate_issue_worklog(self.worklog_root, issue)
        if worklog is None or not worklog.active:
            raise ConversationError("issue has no active worklog for context binding")
        return read_issue_assignees(worklog.path, issue)["repository"]

    def _write_binding(self, issue: int, candidate: dict[str, str], *, source: str,
                       actor: str, channel: str, repository: str | None = None) -> dict[str, Any]:
        repository = repository or self._issue_repository(issue)
        _private_directory(self.directory.parent)
        _private_directory(self.directory)
        lock_path = self.directory / "bindings.lock"
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            current = self._read_binding(issue)
            if current is not None:
                if (current["repository"] != repository or any(
                        current[key] != candidate[key] for key in ("context_id", "trunk_ref", "coordinator_root"))):
                    raise ConversationError("issue context already belongs to another checkout")
                return current
            value = {"schema_version": 1, "issue": issue,
                     "repository_common_dir": str(self.common_dir), "repository": repository, **candidate,
                     "revision": 1, "source": source, "actor": actor, "channel": channel,
                     "selected_at": datetime.now(timezone.utc).isoformat()}
            _write_json(self._path(issue), value)
            return value
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

    def bound_issue(self, issue: int, *, migrate: bool = True) -> dict[str, Any] | None:
        candidates = self.candidates()
        evidence = self.evidence(issue)
        if evidence["status"] == "conflict":
            raise ConversationError("issue context evidence conflicts; reconcile before continuing")
        current = self._read_binding(issue)
        selected = evidence.get("selected")
        if current is None and selected is not None and migrate:
            match = next((item for item in candidates if all(
                item[key] == selected[key] for key in ("context_id", "trunk_ref", "coordinator_root"))), None)
            if match is None:
                raise ConversationError("proven issue context is not an eligible checkout")
            current = self._write_binding(issue, match, source="migration", actor="catalog", channel="")
        if current is None:
            return None
        if current["repository"] != self._issue_repository(issue):
            raise ConversationError("issue context binding belongs to another repository")
        if not any(all(item[key] == current[key] for key in ("context_id", "trunk_ref", "coordinator_root"))
                   for item in candidates):
            raise ConversationError("bound issue checkout is unavailable or changed")
        if selected is not None and any(current[key] != selected[key]
                                        for key in ("context_id", "trunk_ref", "coordinator_root")):
            raise ConversationError("issue context binding conflicts with catalog evidence")
        return current

    def choose_issue(self, issue: int, context_id: str, actor: str, channel: str) -> dict[str, Any]:
        candidates = self.candidates()
        candidate = next((item for item in candidates if item["context_id"] == context_id), None)
        if candidate is None:
            raise ConversationError("unknown or ineligible conversation context")
        evidence = self.evidence(issue)
        if evidence["status"] == "conflict":
            raise ConversationError("issue context evidence conflicts; reconcile before continuing")
        selected = evidence.get("selected")
        if selected is not None and any(candidate[key] != selected[key]
                                        for key in ("context_id", "trunk_ref", "coordinator_root")):
            raise ConversationError("selected context conflicts with catalog evidence")
        return self._write_binding(issue, candidate, source="assignee", actor=actor, channel=channel)

    def verify_issue(self, issue: int, session: str, expected_root: str,
                     expected_context: str, expected_trunk: str) -> dict[str, Any]:
        """Catalog guard: only a verified binding permits a managed issue step."""
        worklog = locate_issue_worklog(self.worklog_root, issue)
        thread = (load_state(worklog.path / "discord" / "state.json", issue).get("thread")
                  if worklog is not None and worklog.active else None)
        managed = bool(thread or self._path(issue).exists()
                       or worklog is not None and (worklog.path / "conversations" / "control.json").exists())
        attempt = None
        if session:
            try:
                validate_coordinates(issue, session)
            except ValueError as exc:
                raise ConversationError("worklog session does not match issue") from exc
            match = re.search(r"(?:^|/)attempt-0*([1-9][0-9]*)/", session)
            if match is None:
                raise ConversationError("worklog session has no workflow attempt")
            attempt = int(match.group(1))
        base = {"schema_version": 1, "repository_common_dir": str(self.common_dir),
                "subject": {"kind": "issue", "issue": issue, "draft_id": None,
                            "attempt": attempt}}
        if not managed:
            return {**base, "status": "unmanaged", "reason": "no_conversation",
                    "scope": "unmanaged", "binding": None}
        current = self._read_binding(issue)
        if current is None:
            return {**base, "status": "unbound", "reason": "missing_binding",
                    "scope": "managed", "binding": None}
        visible = {key: current[key] for key in ("context_id", "trunk_ref", "coordinator_root", "revision")}
        if (current["coordinator_root"] != str(Path(expected_root).resolve())
                or current["context_id"] != expected_context or current["trunk_ref"] != expected_trunk):
            return {**base, "status": "mismatch", "reason": "context_mismatch",
                    "scope": "managed", "binding": visible}
        try:
            validated = self.bound_issue(issue, migrate=False)
            evidence_attempt = self.evidence(issue)["subject"]["attempt"]
        except ConversationError:
            return {**base, "status": "mismatch", "reason": "binding_inactive",
                    "scope": "managed", "binding": visible}
        if validated is None or evidence_attempt is not None and attempt != evidence_attempt:
            return {**base, "status": "mismatch", "reason": "attempt_mismatch",
                    "scope": "managed", "binding": visible}
        return {**base, "status": "verified", "reason": None,
                "scope": "managed", "binding": visible}

    def verify_draft(self, draft_id: str, session: str, expected_root: str,
                     expected_context: str, expected_trunk: str) -> dict[str, Any]:
        self._draft_path(draft_id)
        attempt = None
        if session:
            match = re.fullmatch(r"issue-pending(?:-[1-9][0-9]*)?/attempt-0*([1-9][0-9]*)(?:/.*)?", session)
            if match is None:
                raise ConversationError("invalid pending worklog session")
            attempt = int(match.group(1))
        base = {"schema_version": 1, "repository_common_dir": str(self.common_dir),
                "subject": {"kind": "draft", "issue": None, "draft_id": draft_id, "attempt": attempt}}
        creation_root = self.worklog_root / "conversations" / "creation"
        managed = False
        if creation_root.is_dir():
            for path in creation_root.glob("*.json"):
                state = _read_json(path)
                if state is not None and state.get("draft_id") == draft_id:
                    managed = True
                    break
        if not managed:
            return {**base, "status": "unmanaged", "reason": "no_conversation",
                    "scope": "unmanaged", "binding": None}
        current = self.bound_draft(draft_id)
        if current is None:
            return {**base, "status": "unbound", "reason": "missing_binding",
                    "scope": "managed", "binding": None}
        visible = {key: current[key] for key in ("context_id", "trunk_ref", "coordinator_root", "revision")}
        if (current["coordinator_root"] != str(Path(expected_root).resolve())
                or current["context_id"] != expected_context or current["trunk_ref"] != expected_trunk):
            return {**base, "status": "mismatch", "reason": "context_mismatch",
                    "scope": "managed", "binding": visible}
        return {**base, "status": "verified", "reason": None, "scope": "managed", "binding": visible}
