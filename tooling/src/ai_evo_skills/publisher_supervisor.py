"""Developer-local lifecycle for the Discord activity publisher."""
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

from .connector_paths import discord_directory
from .conversation_store import _private_directory, _read_json, _write_json
from .discord_publisher import PublisherError
from .service_supervisor import _start_ticks


class PublisherLifecycle:
    service_name = "Discord publisher"
    command = ("work", "discord")

    def __init__(self, worklog_root: Path):
        self.directory = discord_directory(worklog_root) / "runtime"
        self.pid_path = self.directory / "publisher.pid"
        self.lock_path = self.directory / "publisher.lifecycle.lock"
        self.log_path = self.directory / "publisher.log"
        self._child: subprocess.Popen | None = None

    @contextmanager
    def _locked(self) -> Iterator[None]:
        _private_directory(self.directory.parent)
        _private_directory(self.directory)
        fd = os.open(self.lock_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            mode = os.fstat(fd).st_mode
            if not stat.S_ISREG(mode) or mode & 0o077:
                raise PublisherError("publisher lifecycle lock must be a private regular file")
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

    def _record(self) -> dict | None:
        return _read_json(self.pid_path)

    @staticmethod
    def _live(record: dict | None) -> bool:
        return (isinstance(record, dict) and record.get("schema_version") == 1
                and type(record.get("pid")) is int and type(record.get("start_ticks")) is int
                and _start_ticks(record["pid"]) == record["start_ticks"])

    def status(self) -> dict:
        record = self._record()
        live = self._live(record)
        return {"status": "running" if live else "stopped", "pid": record["pid"] if live else None}

    @contextmanager
    def running(self) -> Iterator[None]:
        with self._locked():
            record = self._record()
            if self._live(record) and record["pid"] != os.getpid():
                raise PublisherError(f"another {self.service_name} is already running")
            ticks = _start_ticks(os.getpid())
            if ticks is None:
                raise PublisherError("cannot identify current publisher process")
            _write_json(self.pid_path, {"schema_version": 1, "pid": os.getpid(), "start_ticks": ticks})
        try:
            yield
        finally:
            with self._locked():
                record = self._record()
                if record and record.get("pid") == os.getpid():
                    self.pid_path.unlink(missing_ok=True)

    def start(self, executable: tuple[str, ...], project_root: Path,
              interval: float = 5.0, max_backoff: float = 60.0) -> dict:
        with self._locked():
            if self._live(self._record()):
                raise PublisherError(f"{self.service_name} is already running")
            fd = os.open(self.log_path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
            try:
                mode = os.fstat(fd).st_mode
                if not stat.S_ISREG(mode) or mode & 0o077:
                    raise PublisherError("publisher log must be a private regular file")
                process = subprocess.Popen([*executable, *self.command, "run",
                                            "--interval", str(interval), "--max-backoff", str(max_backoff)],
                                           cwd=project_root, stdin=subprocess.DEVNULL,
                                           stdout=fd, stderr=fd, start_new_session=True)
                self._child = process
            finally:
                os.close(fd)
        for _ in range(20):
            if process.poll() is not None:
                self._child = None
                raise PublisherError(f"{self.service_name} exited during startup; inspect {self.log_path}")
            if self.status()["pid"] == process.pid:
                return self.status()
            time.sleep(0.1)
        os.killpg(process.pid, signal.SIGTERM)
        process.wait(timeout=5)
        self._child = None
        raise PublisherError(f"{self.service_name} did not start; inspect {self.log_path}")

    def stop(self) -> dict:
        with self._locked():
            record = self._record()
            if not self._live(record):
                return {"status": "stopped", "pid": None}
            pid = record["pid"]
            try:
                group = os.getpgid(pid)
            except ProcessLookupError:
                return {"status": "stopped", "pid": None}
            if group != pid:
                raise PublisherError("foreground publisher cannot be stopped as a detached process")
            try:
                os.killpg(pid, signal.SIGTERM)
            except ProcessLookupError:
                return {"status": "stopped", "pid": None}
        for _ in range(50):
            if not self._live(record):
                break
            time.sleep(0.1)
        if self._live(record):
            try:
                os.killpg(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        if self._child is not None and self._child.pid == pid:
            self._child.wait(timeout=1)
            self._child = None
        return self.status()
