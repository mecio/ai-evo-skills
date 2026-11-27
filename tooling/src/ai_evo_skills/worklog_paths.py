"""Shared discovery and validation for active and archived issue worklogs."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path


ISSUE_DIRECTORY = re.compile(r"^issue-([1-9][0-9]*)$")


class WorklogLayoutError(ValueError):
    """The local worklog layout is ambiguous or unsafe to traverse."""


@dataclass(frozen=True)
class IssueWorklog:
    issue: int
    path: Path
    active: bool


def _real_root(root: Path) -> Path:
    try:
        resolved = root.resolve(strict=True)
    except OSError as exc:
        raise WorklogLayoutError(f"cannot resolve worklog root: {exc}") from exc
    if not resolved.is_dir():
        raise WorklogLayoutError("worklog root must be a directory")
    return resolved


def discover_issue_worklogs(root: Path) -> list[IssueWorklog]:
    """Find top-level active roots and recursively categorized archived roots.

    The worklog root itself may be a supported shared-worklog symlink. Nothing
    below ``archive`` may be a symlink, and traversal stops at every issue root
    so nested sub-issue artifacts are not treated as independent worklogs.
    """
    root = _real_root(root)
    found: dict[int, IssueWorklog] = {}

    def add(path: Path, *, active: bool) -> None:
        match = ISSUE_DIRECTORY.fullmatch(path.name)
        if match is None:
            return
        if path.is_symlink() or not path.is_dir():
            raise WorklogLayoutError(f"issue worklog must be a real directory: {path}")
        issue = int(match.group(1))
        previous = found.get(issue)
        if previous is not None:
            raise WorklogLayoutError(
                f"issue-{issue} exists more than once in active or archived worklogs: "
                f"{previous.path} and {path}"
            )
        found[issue] = IssueWorklog(issue, path, active)

    for path in root.iterdir():
        if ISSUE_DIRECTORY.fullmatch(path.name):
            add(path, active=True)

    archive = root / "archive"
    if os.path.lexists(archive):
        if archive.is_symlink() or not archive.is_dir():
            raise WorklogLayoutError("worklog archive must be a real directory")
        pending = [archive]
        while pending:
            directory = pending.pop()
            for path in directory.iterdir():
                if path.is_symlink():
                    raise WorklogLayoutError(
                        f"worklog archive must not contain symbolic links: {path}"
                    )
                if ISSUE_DIRECTORY.fullmatch(path.name):
                    add(path, active=False)
                elif path.is_dir():
                    pending.append(path)

    return sorted(found.values(), key=lambda item: (item.issue, not item.active))


def locate_issue_worklog(root: Path, issue: int) -> IssueWorklog | None:
    if isinstance(issue, bool) or not isinstance(issue, int) or issue < 1:
        raise ValueError("issue must be positive")
    return next((item for item in discover_issue_worklogs(root) if item.issue == issue), None)
