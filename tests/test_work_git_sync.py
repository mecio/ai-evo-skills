from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_evo_skills import work_git_sync
from ai_evo_skills.cli import parser
from ai_evo_skills.work_git_sync import WorkGitError, synchronize


def git(root: Path, *args: str) -> str:
    result = subprocess.run(("git", *args), cwd=root, text=True, capture_output=True, check=True)
    return result.stdout.strip()


class WorkGitSyncTests(unittest.TestCase):
    def test_default_interval_is_five_minutes(self) -> None:
        for action in ("run", "start", "restart"):
            with self.subTest(action=action):
                args = parser().parse_args(["work", "git", action])
                self.assertEqual(300.0, args.interval)

    def test_commits_pulls_and_pushes_work_repository(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            remote = base / "remote.git"
            remote.mkdir()
            git(remote, "init", "--bare", "-q")
            work = base / ".ai-evo-work"
            work.mkdir()
            git(work, "init", "-q")
            git(work, "config", "user.name", "Test")
            git(work, "config", "user.email", "test@example.org")
            git(work, "remote", "add", "origin", str(remote))
            (work / "initial.txt").write_text("initial", encoding="utf-8")
            runtime = work / "conversations" / "runtime"
            runtime.mkdir(parents=True)
            (runtime / "discord.log").write_text("initial log", encoding="utf-8")
            (runtime / "discord.pid").write_text("old pid", encoding="utf-8")
            state = work / "issue-42" / "conversations" / "remote-effect.json"
            state.parent.mkdir(parents=True)
            state.write_text("{}", encoding="utf-8")
            state.chmod(0o664)
            git(work, "add", "initial.txt", "conversations/runtime/discord.log",
                "conversations/runtime/discord.pid", "issue-42/conversations/remote-effect.json")
            git(work, "commit", "-qm", "initial")
            git(work, "push", "-u", "origin", "HEAD")
            other = base / "other"
            git(base, "clone", "-q", "-b", git(work, "branch", "--show-current"), str(remote), str(other))
            git(other, "config", "user.name", "Other")
            git(other, "config", "user.email", "other@example.org")
            (other / "remote.txt").write_text("remote", encoding="utf-8")
            git(other, "add", "remote.txt")
            git(other, "commit", "-qm", "remote")
            git(other, "push", "-q")
            (work / "state.txt").write_text("state", encoding="utf-8")
            (runtime / "discord.log").write_text("live log", encoding="utf-8")
            (runtime / "discord.pid").write_text("live pid", encoding="utf-8")
            (work / ".gitignore").write_text(
                "/integrations/connectors/discord/secrets.json\n"
                "/integrations/sessions/claude/\n", encoding="utf-8")
            private = work / "integrations" / "connectors" / "discord"
            private.mkdir(parents=True)
            (private / "secrets.json").write_text("secret", encoding="utf-8")
            sessions = work / "integrations" / "sessions" / "claude"
            sessions.mkdir(parents=True)
            (sessions / "session.json").write_text("private", encoding="utf-8")
            calls: list[tuple[str, ...]] = []
            original_git = work_git_sync._git

            def recording_git(root: Path, *args: str) -> str:
                calls.append(args)
                return original_git(root, *args)

            with patch.object(work_git_sync, "_git", side_effect=recording_git):
                result = synchronize(work)
            self.assertTrue(result["committed"])
            operations = [args[0] if args[0] != "--literal-pathspecs" else args[1] for args in calls]
            self.assertLess(operations.index("pull"), operations.index("add"))
            pull = next(args for args in calls if args[0] == "pull")
            self.assertEqual(("origin", "refs/heads/master"), pull[-2:])
            self.assertLess(operations.index("add"), operations.index("commit"))
            self.assertLess(operations.index("commit"), operations.index("push"))
            self.assertIn("state.txt", git(work, "ls-files"))
            self.assertTrue((work / "remote.txt").exists())
            self.assertNotIn("secrets.json", git(work, "ls-files"))
            self.assertNotIn("session.json", git(work, "ls-files"))
            self.assertNotIn("discord.log", git(work, "ls-files"))
            self.assertNotIn("discord.pid", git(work, "ls-files"))
            self.assertEqual(0o600, state.stat().st_mode & 0o777)
            self.assertIn("runtime/", (work / ".gitignore").read_text(encoding="utf-8"))
            self.assertFalse(synchronize(work)["committed"])
            self.assertEqual("live log", (runtime / "discord.log").read_text(encoding="utf-8"))
            self.assertEqual("live pid", (runtime / "discord.pid").read_text(encoding="utf-8"))
            self.assertEqual("", git(work, "status", "--porcelain"))
            self.assertEqual(git(work, "rev-parse", "HEAD"), git(remote, "rev-parse", "HEAD"))

    def test_refuses_repository_without_upstream(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            work = Path(temporary) / ".ai-evo-work"
            work.mkdir()
            git(work, "init", "-q")
            (work / "initial.txt").write_text("initial", encoding="utf-8")
            git(work, "-c", "user.name=Test", "-c", "user.email=test@example.org", "add", "initial.txt")
            git(work, "-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-qm", "initial")
            with self.assertRaises(WorkGitError):
                synchronize(work)


if __name__ == "__main__":
    unittest.main()
