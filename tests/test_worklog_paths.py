from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from ai_evo_skills.worklog_paths import (
    WorklogLayoutError,
    discover_issue_worklogs,
    locate_issue_worklog,
)


class WorklogPathsTest(unittest.TestCase):
    def test_discovers_active_legacy_and_categorized_roots_without_descending_into_issues(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "work"
            (root / "issue-1").mkdir(parents=True)
            (root / "archive/issue-2").mkdir(parents=True)
            nested = root / "archive/release/18.19.0/issue-3"
            (nested / "attempt-01/subissues/issue-99").mkdir(parents=True)

            found = discover_issue_worklogs(root)

            self.assertEqual(
                [(1, "issue-1", True), (2, "archive/issue-2", False),
                 (3, "archive/release/18.19.0/issue-3", False)],
                [(item.issue, str(item.path.relative_to(root)), item.active) for item in found],
            )
            self.assertEqual(nested, locate_issue_worklog(root, 3).path)
            self.assertIsNone(locate_issue_worklog(root, 99))

    def test_shared_worklog_root_symlink_is_supported(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            parent = Path(temporary)
            shared = parent / "shared"
            (shared / "archive/generica/issue-7").mkdir(parents=True)
            linked = parent / "work"
            linked.symlink_to(shared, target_is_directory=True)

            found = locate_issue_worklog(linked, 7)

            self.assertFalse(found.active)
            self.assertEqual((shared / "archive/generica/issue-7").resolve(), found.path)

    def test_duplicate_issue_roots_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "issue-4").mkdir()
            (root / "archive/release/18.19.0/issue-4").mkdir(parents=True)
            with self.assertRaisesRegex(WorklogLayoutError, "exists more than once"):
                discover_issue_worklogs(root)

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "archive/generica/issue-5").mkdir(parents=True)
            (root / "archive/release/18.19.0/issue-5").mkdir(parents=True)
            with self.assertRaisesRegex(WorklogLayoutError, "exists more than once"):
                discover_issue_worklogs(root)

    def test_archive_symlinks_and_non_directory_issue_roots_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            parent = Path(temporary)
            root, outside = parent / "work", parent / "outside"
            root.mkdir()
            outside.mkdir()
            (root / "archive").symlink_to(outside, target_is_directory=True)
            with self.assertRaisesRegex(WorklogLayoutError, "archive must be a real directory"):
                discover_issue_worklogs(root)

        with tempfile.TemporaryDirectory() as temporary:
            parent = Path(temporary)
            root, outside = parent / "work", parent / "outside"
            (root / "archive").mkdir(parents=True)
            outside.mkdir()
            (root / "archive/release").symlink_to(outside, target_is_directory=True)
            with self.assertRaisesRegex(WorklogLayoutError, "symbolic links"):
                discover_issue_worklogs(root)

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "archive/generica").mkdir(parents=True)
            (root / "archive/generica/issue-8").write_text("not a directory", encoding="utf-8")
            with self.assertRaisesRegex(WorklogLayoutError, "real directory"):
                discover_issue_worklogs(root)

        with tempfile.TemporaryDirectory() as temporary:
            parent = Path(temporary)
            root, outside = parent / "work", parent / "outside"
            root.mkdir()
            outside.mkdir()
            (root / "issue-9").symlink_to(outside, target_is_directory=True)
            with self.assertRaisesRegex(WorklogLayoutError, "issue worklog must be a real directory"):
                discover_issue_worklogs(root)


if __name__ == "__main__":
    unittest.main()
