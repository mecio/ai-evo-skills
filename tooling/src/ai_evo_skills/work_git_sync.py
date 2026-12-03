"""Periodic Git synchronization for a developer's .ai-evo-work repository."""
from __future__ import annotations

import fcntl
import os
import stat
import subprocess
from contextlib import contextmanager
from fnmatch import fnmatch
from pathlib import Path
from typing import Iterator

from .conversation_store import _private_directory
from .publisher_supervisor import PublisherLifecycle


class WorkGitError(Exception):
    pass


class WorkGitLifecycle(PublisherLifecycle):
    service_name = "work Git sync"
    command = ("work", "git")

    def __init__(self, worklog_root: Path):
        super().__init__(worklog_root)
        self.directory = worklog_root / "integrations" / "git-sync" / "runtime"
        self.pid_path = self.directory / "sync.pid"
        self.lock_path = self.directory / "sync.lifecycle.lock"
        self.log_path = self.directory / "sync.log"

    @contextmanager
    def _locked(self) -> Iterator[None]:
        _private_directory(self.directory.parent.parent)
        _private_directory(self.directory.parent)
        with super()._locked():
            yield


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(("git", *args), cwd=root, capture_output=True, text=True, check=False)
    if result.returncode:
        detail = (result.stderr or result.stdout).strip().splitlines()
        raise WorkGitError(f"git {args[0]} failed: {'; '.join(detail[:4]) if detail else 'unknown error'}")
    return result.stdout.strip()


def validate_repository(root: Path) -> str:
    if not root.is_dir() or root.is_symlink():
        raise WorkGitError(".ai-evo-work must be a directory, not a symlink")
    if _git(root, "rev-parse", "--show-toplevel") != str(root.resolve()):
        raise WorkGitError(".ai-evo-work must be the root of its own Git repository")
    branch = _git(root, "symbolic-ref", "--quiet", "--short", "HEAD")
    _git(root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}")
    if _git(root, "config", "--get", "user.name") == "" or _git(root, "config", "--get", "user.email") == "":
        raise WorkGitError("configure Git user.name and user.email for .ai-evo-work")
    return branch


_PRIVATE_FILES = (
    "integrations/connectors/github/config.json",
    "integrations/connectors/discord/accounts.json",
    "integrations/connectors/discord/config.json",
    "integrations/connectors/discord/secrets.json",
)
_RUNTIME_FILES = ("conversations/runtime/discord.log", "conversations/runtime/discord.pid")
_RUNTIME_IGNORES = ("runtime/", "*.log", "*.pid", "*.lock")


def _unsafe_path(path: str) -> bool:
    return (path in _PRIVATE_FILES or path.startswith("integrations/sessions/claude/")
            or "/runtime/" in f"/{path}"
            or any(fnmatch(path, f"*.{ext}") for ext in ("lock", "pid", "log")))


def _stage_allowed(root: Path) -> None:
    result = subprocess.run(("git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"),
                            cwd=root, capture_output=True, check=False)
    if result.returncode:
        raise WorkGitError(f"git ls-files failed: {os.fsdecode(result.stderr).strip()}")
    paths = sorted({os.fsdecode(path) for path in result.stdout.split(b"\0") if path})
    allowed = [path for path in paths if not _unsafe_path(path)]
    for offset in range(0, len(allowed), 100):
        _git(root, "--literal-pathspecs", "add", "-A", "--", *allowed[offset:offset + 100])


def _ignore_runtime(root: Path) -> None:
    path = root / ".gitignore"
    if path.is_symlink() or path.exists() and (not path.is_file() or path.stat().st_size > 64 * 1024):
        raise WorkGitError("work repository .gitignore is unsafe")
    current = path.read_text(encoding="utf-8") if path.exists() else ""
    missing = [rule for rule in _RUNTIME_IGNORES if rule not in current.splitlines()]
    if missing:
        with path.open("a", encoding="utf-8") as stream:
            if current and not current.endswith("\n"):
                stream.write("\n")
            stream.write("\n".join(missing) + "\n")


def _untrack_runtime(root: Path) -> None:
    tracked = _git(root, "ls-files", "--cached", "--", *_RUNTIME_FILES).splitlines()
    if tracked:
        _git(root, "rm", "--cached", "-f", "--", *tracked)


@contextmanager
def sync_lock(root: Path) -> Iterator[None]:
    directory = root / "integrations" / "git-sync" / "runtime"
    for path in (directory.parent.parent, directory.parent, directory):
        _private_directory(path)
    path = directory / "sync.lock"
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode) or os.fstat(fd).st_mode & 0o077:
            raise WorkGitError("Git sync lock must be a private regular file")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    except BlockingIOError as exc:
        raise WorkGitError("another work Git synchronization is running") from exc
    finally:
        os.close(fd)


def synchronize(root: Path) -> dict[str, str | bool]:
    branch = validate_repository(root)
    with sync_lock(root):
        remote = _git(root, "config", "--get", f"branch.{branch}.remote")
        merge_ref = _git(root, "config", "--get", f"branch.{branch}.merge")
        if not remote or not merge_ref.startswith("refs/heads/"):
            raise WorkGitError(f"branch {branch} needs one configured upstream branch")
        _git(root, "pull", "--rebase", "--autostash", remote, merge_ref)
        # A checkout can recreate tracked conversation files with repository-default
        # permissions. Restore their private modes before the running bridge reads them.
        from .conversation_setup import _repair_conversation_permissions
        _repair_conversation_permissions(root)
        # Refuse to publish sensitive files already tracked before this service was installed.
        tracked = _git(root, "ls-files", "--cached", "--", *_PRIVATE_FILES)
        if tracked:
            raise WorkGitError(f"sensitive file is tracked; remove it from the index first: {tracked.splitlines()[0]}")
        _ignore_runtime(root)
        _untrack_runtime(root)
        _stage_allowed(root)
        staged = _git(root, "diff", "--cached", "--name-only").splitlines()
        staged_content = _git(root, "diff", "--cached", "--name-only", "--diff-filter=ACMRTUXB").splitlines()
        unsafe = next((path for path in staged_content if _unsafe_path(path)), None)
        if unsafe:
            raise WorkGitError(f"private runtime file is staged; unstage it first: {unsafe}")
        committed = bool(staged)
        if committed:
            _git(root, "commit", "-m", "Sync ai-evo work state")
        _git(root, "push")
        return {"branch": branch, "committed": committed, "status": "synced"}
