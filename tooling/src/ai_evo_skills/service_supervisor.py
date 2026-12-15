"""Small Linux process supervisor for the developer-local Discord bridge."""
from __future__ import annotations

import fcntl
import os
import signal
import stat
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from .conversation_models import ConversationError
from .conversation_store import _private_directory, _read_json, _write_json
from .conversation_store import IssueConversationStore
from .worklog_paths import discover_issue_worklogs


def _start_ticks(pid: int) -> int | None:
    try:
        raw = Path(f"/proc/{pid}/stat").read_text(encoding="ascii")
        fields = raw[raw.rfind(")") + 2:].split()
        if fields[0] == "Z":
            return None
        return int(fields[19])  # proc field 22: process start time in clock ticks.
    except (OSError, ValueError, IndexError):
        return None


class ConversationLifecycle:
    def __init__(self, worklog_root: Path, *, adapter: str = "discord"):
        if adapter not in {"discord", "test"}:
            raise ConversationError("unsupported conversation adapter")
        self.adapter = adapter
        self.worklog_root = worklog_root
        self.directory = worklog_root / "conversations" / "runtime"
        self.pid_path = self.directory / f"{self.adapter}.pid"
        self.lifecycle_lock = self.directory / f"{self.adapter}.lifecycle.lock"
        self.runner_lock = self.directory / f"{self.adapter}.runner.lock"
        self.stop_marker = self.directory / f"{self.adapter}.stop"
        self._child: subprocess.Popen | None = None

    @contextmanager
    def _locked(self, path: Path, *, nonblocking: bool = False) -> Iterator[int]:
        _private_directory(path.parent.parent)
        _private_directory(path.parent)
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
                raise ConversationError("lifecycle lock must be a private regular file")
            mode = fcntl.LOCK_EX | (fcntl.LOCK_NB if nonblocking else 0)
            try:
                fcntl.flock(fd, mode)
            except BlockingIOError as exc:
                raise ConversationError(f"{self.adapter} bridge is already running") from exc
            yield fd
        finally:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)

    def _record(self, *, repair_permissions: bool = False) -> dict | None:
        return _read_json(self.pid_path, repair_permissions=repair_permissions)

    @staticmethod
    def _live(record: dict | None) -> bool:
        return (isinstance(record, dict) and record.get("schema_version") == 1
                and isinstance(record.get("pid"), int) and isinstance(record.get("start_ticks"), int)
                and _start_ticks(record["pid"]) == record["start_ticks"])

    def status(self, *, repair_permissions: bool = False) -> dict:
        record = self._record(repair_permissions=repair_permissions)
        return {"status": "running" if self._live(record) else "stopped",
                "pid": record["pid"] if self._live(record) else None,
                "stop_requested": self.stop_marker.exists(),
                "recovery_issues": self._recovery_issues(repair_permissions=repair_permissions)}

    def _recovery_issues(self, *, repair_permissions: bool = False) -> list[int]:
        # The test adapter transports outbound envelopes; it never owns agent turns.
        if self.adapter == "test":
            return []
        issues: list[int] = []
        for worklog in discover_issue_worklogs(self.worklog_root):
            if not worklog.active:
                continue
            state = IssueConversationStore(self.worklog_root, worklog.issue).snapshot(
                repair_permissions=repair_permissions)
            if state["active_work"] is not None or IssueConversationStore(
                    self.worklog_root, worklog.issue).cancel_request(
                        repair_permissions=repair_permissions) is not None:
                issues.append(worklog.issue)
        return issues

    def _deferred_resume_allowed(self, issue: int) -> bool:
        """Let the owner send /resume after a delegated process has demonstrably exited."""
        store = IssueConversationStore(self.worklog_root, issue)
        active = store.snapshot()["active_work"]
        if active is None or store.cancel_request() is not None:
            return False
        pid, ticks = active.get("pid"), active.get("start_ticks")
        return (type(active.get("execution_exit_code")) is int
                and type(pid) is int and type(ticks) is int
                and _start_ticks(pid) != ticks)

    def start(self, executable: tuple[str, ...], project_root: Path) -> dict:
        with self._locked(self.lifecycle_lock):
            if self._live(self._record()):
                raise ConversationError(f"{self.adapter} bridge is already running")
            if any(not self._deferred_resume_allowed(issue) for issue in self._recovery_issues()):
                raise ConversationError("unfinished issue turns require recovery before bridge startup")
            self.stop_marker.unlink(missing_ok=True)
            log_path = self.directory / f"{self.adapter}.log"
            log_fd = os.open(log_path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
            try:
                process = subprocess.Popen([*executable, "work", "conversations", "run", "--adapter", self.adapter],
                                           cwd=project_root, stdin=subprocess.DEVNULL,
                                           stdout=log_fd, stderr=log_fd, start_new_session=True)
                self._child = process
            finally:
                os.close(log_fd)
            ticks = _start_ticks(process.pid)
            if ticks is None:
                raise ConversationError(f"{self.adapter} bridge exited before startup")
            _write_json(self.pid_path, {"schema_version": 1, "pid": process.pid, "start_ticks": ticks})
        time.sleep(0.2)
        if process.poll() is not None:
            raise ConversationError(f"{self.adapter} bridge exited during startup; inspect conversations/runtime/{self.adapter}.log")
        return self.status()

    @contextmanager
    def running(self) -> Iterator[None]:
        with self._locked(self.runner_lock, nonblocking=True):
            with self._locked(self.lifecycle_lock):
                record = self._record()
                if self._live(record) and record["pid"] != os.getpid():
                    raise ConversationError(f"{self.adapter} bridge is already running")
                ticks = _start_ticks(os.getpid())
                if ticks is None:
                    raise ConversationError("cannot identify current bridge process")
                _write_json(self.pid_path, {"schema_version": 1, "pid": os.getpid(), "start_ticks": ticks})
            try:
                yield
            finally:
                with self._locked(self.lifecycle_lock):
                    record = self._record()
                    if record and record.get("pid") == os.getpid():
                        self.pid_path.unlink(missing_ok=True)

    def stop(self, *, refuse_active: bool = False) -> dict:
        with self._locked(self.lifecycle_lock):
            record = self._record()
            if not self._live(record):
                issues = self._recovery_issues()
                return {"status": "recovery-required" if issues else "stopped", "pid": None,
                        "recovery_issues": issues}
            pid = record["pid"]
            if refuse_active:
                issues = self._recovery_issues()
                if issues:
                    return {"status": "busy", "pid": pid, "recovery_issues": issues}
            if os.getpgid(pid) != pid:
                raise ConversationError("foreground bridge cannot be stopped as a detached process")
            _write_json(self.stop_marker, {"schema_version": 1, "stop_requested": True})
            os.killpg(pid, signal.SIGTERM)
        for _ in range(50):
            if not self._live(record):
                if self._child is not None and self._child.pid == pid:
                    self._child.wait(timeout=1)
                    self._child = None
                issues = self._recovery_issues()
                return {"status": "recovery-required" if issues else "stopped", "pid": None,
                        "recovery_issues": issues}
            time.sleep(0.1)
        if self._live(record):
            os.killpg(pid, signal.SIGKILL)
        if self._child is not None and self._child.pid == pid:
            try:
                self._child.wait(timeout=1)
            except subprocess.TimeoutExpired:
                pass
            self._child = None
        issues = self._recovery_issues()
        return {"status": "stopped" if not self._live(record) and not issues else "recovery-required",
                "pid": pid if self._live(record) else None, "recovery_issues": issues}
