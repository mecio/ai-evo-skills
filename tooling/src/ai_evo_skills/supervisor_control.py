"""Read and reconcile only the supervisor assignment owned by one turn."""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

from .conversation_models import ConversationError
from .worklog_paths import locate_issue_worklog


class ProjectSupervisorControl:
    def __init__(self, project_root: Path, worklog_root: Path, script: str):
        if not isinstance(script, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+", script):
            raise ConversationError("invalid supervisor control script path")
        self.project_root = project_root.resolve(strict=True)
        self.worklog_root = worklog_root.resolve(strict=True)
        catalog_link = self.project_root / ".ai-evo-prj"
        catalog_root = catalog_link.resolve(strict=True) if catalog_link.exists() else self.project_root
        self.script = catalog_root / script
        if (self.script.is_symlink() or not self.script.is_file() or not os.access(self.script, os.X_OK)
                or not self.script.resolve(strict=True).is_relative_to(catalog_root)):
            raise ConversationError("supervisor control script is unavailable or unsafe")

    def _call(self, *arguments: str) -> dict[str, Any]:
        try:
            result = subprocess.run([str(self.script), *arguments], cwd=self.project_root,
                                    capture_output=True, text=True, timeout=30, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ConversationError("supervisor control command is unavailable") from exc
        if result.returncode or len(result.stdout) > 128 * 1024:
            raise ConversationError("supervisor control command failed; recovery required")
        try:
            value = json.loads(result.stdout)
        except ValueError as exc:
            raise ConversationError("supervisor control returned invalid JSON") from exc
        if not isinstance(value, dict) or type(value.get("schema_version")) is not int or value["schema_version"] != 1:
            raise ConversationError("supervisor control returned invalid schema")
        return value

    def inspect(self, issue: int) -> dict[str, Any] | None:
        worklog = locate_issue_worklog(self.worklog_root, issue)
        if worklog is None or not worklog.active:
            raise ConversationError("issue is archived or missing")
        value = self._call("inspect", "--issue", str(issue))
        if set(value) != {"schema_version", "issue", "status", "assignment_id", "owner",
                          "supervisor", "profile", "turn_id"} or value["issue"] != issue:
            raise ConversationError("supervisor inspect returned another issue or invalid fields")
        if value["status"] == "unassigned":
            if any(value[key] is not None for key in ("assignment_id", "owner", "supervisor", "profile", "turn_id")):
                raise ConversationError("invalid unassigned supervisor state")
            return None
        if (not isinstance(value["status"], str)
                or value["status"] not in {"active", "released", "completed", "interrupted"}
                or not isinstance(value["assignment_id"], str)
                or not re.fullmatch(r"run-[0-9]{3,}", value["assignment_id"])
                or not isinstance(value["owner"], str) or not value["owner"]
                or value["supervisor"] != value["owner"]
                or not isinstance(value["profile"], str) or not value["profile"]
                or value["turn_id"] is not None and not isinstance(value["turn_id"], str)):
            raise ConversationError("invalid supervisor assignment inspection")
        return value

    def interrupt_owned(self, issue: int, assignment_id: str, owner: str, turn_id: str) -> dict[str, Any]:
        current = self.inspect(issue)
        if (current is None or current["status"] != "active" or current["assignment_id"] != assignment_id
                or current["owner"] != owner or current["turn_id"] != turn_id):
            raise ConversationError("supervisor assignment is not owned by this turn")
        result = self._call("interrupt-owned", "--issue", str(issue), "--assignment-id", assignment_id,
                            "--owner", owner, "--turn-id", turn_id)
        if (set(result) != {"schema_version", "issue", "status", "assignment_id", "owner", "turn_id",
                            "interrupted_at"} or result["status"] != "interrupted" or result["issue"] != issue
                or result["assignment_id"] != assignment_id or result["owner"] != owner
                or result["turn_id"] != turn_id):
            raise ConversationError("supervisor interrupt returned mismatched evidence")
        updated = self.inspect(issue)
        if (updated is None or updated["status"] != "interrupted"
                or updated["assignment_id"] != assignment_id or updated["owner"] != owner
                or updated["turn_id"] != turn_id):
            raise ConversationError("supervisor interrupt could not be verified")
        return updated
