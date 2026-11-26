from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

from ai_evo_skills.activity import append
from ai_evo_skills.discord_client import DiscordClientError
from ai_evo_skills.discord_publisher import (
    DiscordPublisher,
    EventReader,
    StateError,
    can_delete_archived,
    delivery_key,
    load_secrets,
    validate_local_workspace,
)


class FakeDiscord:
    def __init__(self) -> None:
        self.threads: dict[str, dict[str, Any]] = {}
        self.messages: dict[str, list[dict[str, str]]] = {}
        self.calls: list[tuple[Any, ...]] = []
        self.next_id = 100000000000000000
        self.fail_send_once = False
        self.accept_then_fail_once = False
        self.fail_set_once = False

    def _id(self) -> str:
        self.next_id += 1
        return str(self.next_id)

    def find_threads(self, channel_id: str, name: str) -> list[dict[str, Any]]:
        self.calls.append(("find_threads", channel_id, name))
        return [dict(value) for value in self.threads.values()
                if value["parent_id"] == channel_id and value["name"] == name]

    def create_thread(self, channel_id: str, name: str) -> dict[str, Any]:
        self.calls.append(("create_thread", channel_id, name))
        thread_id = self._id()
        value = {"id": thread_id, "parent_id": channel_id, "name": name,
                 "archived": False, "locked": False}
        self.threads[thread_id] = value
        self.messages[thread_id] = []
        return dict(value)

    def get_thread(self, thread_id: str) -> dict[str, Any]:
        self.calls.append(("get_thread", thread_id))
        if thread_id not in self.threads:
            raise DiscordClientError("thread unavailable")
        return dict(self.threads[thread_id])

    def set_thread_state(self, thread_id: str, *, archived: bool, locked: bool) -> dict[str, Any]:
        self.calls.append(("set_thread_state", thread_id, archived, locked))
        if self.fail_set_once:
            self.fail_set_once = False
            raise DiscordClientError("temporary state failure")
        value = self.threads[thread_id]
        value["archived"], value["locked"] = archived, locked
        return dict(value)

    def send_message(self, thread_id: str, content: str) -> str:
        self.calls.append(("send_message", thread_id, content))
        if self.fail_send_once:
            self.fail_send_once = False
            raise DiscordClientError("temporary send failure")
        message_id = self._id()
        self.messages[thread_id].append({"id": message_id, "content": content})
        if self.accept_then_fail_once:
            self.accept_then_fail_once = False
            raise DiscordClientError("response lost after acceptance")
        return message_id

    def find_message(self, thread_id: str, marker: str, after_message_id: str | None) -> str | None:
        self.calls.append(("find_message", thread_id, marker, after_message_id))
        for message in self.messages[thread_id]:
            if (after_message_id is None or int(message["id"]) > int(after_message_id)) and marker in message["content"]:
                return message["id"]
        return None


class DiscordPublisherTest(unittest.TestCase):
    CHANNEL = "200000000000000000"

    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        (self.root / ".ai-evo").mkdir()
        self.work = self.root / ".ai-evo-work"
        self.work.mkdir()
        self.fake = FakeDiscord()

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def configure(self, issue: int, *, enabled: bool = True, thread_name: str | None = None) -> Path:
        directory = self.work / f"issue-{issue}" / "discord"
        directory.mkdir(parents=True, exist_ok=True)
        value: dict[str, Any] = {"schema_version": 1, "enabled": enabled, "channel_id": self.CHANNEL}
        if thread_name is not None:
            value["thread_name"] = thread_name
        (directory / "config.json").write_text(json.dumps(value), encoding="utf-8")
        return directory

    def event(self, issue: int, number: int = 1, *, activity: str | None = None) -> dict[str, Any]:
        return append(self.root, issue, f"issue-{issue}/attempt-01/02-analyze", "enabu-recipe-02-analyze",
                      "enabu-cmd-analyze", activity or f"step {number}", "completed", f"event-{number}")

    def publisher(self) -> DiscordPublisher:
        return DiscordPublisher(self.work, self.fake)

    def state(self, issue: int, *, archived: bool = False) -> dict[str, Any]:
        prefix = self.work / "archive" if archived else self.work
        return json.loads((prefix / f"issue-{issue}/discord/state.json").read_text(encoding="utf-8"))

    def test_disabled_issue_creates_no_thread_or_message(self) -> None:
        self.configure(42, enabled=False)
        self.event(42)
        report = self.publisher().process_once()
        self.assertEqual((1, 0, 0, []), (report["skipped"], report["threads_created"], report["sent"], report["errors"]))
        self.assertEqual([], self.fake.calls)

    def test_creates_one_thread_and_publishes_events_in_sequence(self) -> None:
        self.configure(42)
        first = self.event(42, 1)
        second = self.event(42, 2)
        report = self.publisher().process_once()
        self.assertEqual((1, 2, []), (report["threads_created"], report["sent"], report["errors"]))
        thread_id = next(iter(self.fake.threads))
        messages = self.fake.messages[thread_id]
        self.assertIn(delivery_key(first), messages[0]["content"])
        self.assertIn(delivery_key(second), messages[1]["content"])
        self.assertLess(messages[0]["content"].find("step 1") + 1, len(messages[0]["content"]))
        state = self.state(42)
        self.assertEqual((2, "event-2", messages[1]["id"]),
                         (state["delivery"]["last_sequence"], state["delivery"]["last_event_id"],
                          state["delivery"]["last_message_id"]))

    def test_event_without_recipe_or_command_remains_invalid(self) -> None:
        event = self.event(42)
        event['recipe'] = ''
        event['command'] = None
        with self.assertRaisesRegex(StateError, 'invalid recipe'):
            EventReader._validate(event, 42, 1)

    def test_existing_stable_thread_is_reused(self) -> None:
        directory = self.configure(42, thread_name="Work item")
        instance = "a" * 32
        (directory / "state.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "issue_instance_id": instance,
            "pending_thread": {"channel_id": self.CHANNEL, "name": "Work item [aaaaaaaa]"},
        }), encoding="utf-8")
        name = "Work item [aaaaaaaa]"
        existing = self.fake.create_thread(self.CHANNEL, name)
        self.fake.calls.clear()
        self.event(42)
        report = self.publisher().process_once()
        self.assertEqual((0, 1, 1), (report["threads_created"], report["threads_reused"], report["sent"]))
        self.assertEqual(existing["id"], self.state(42)["thread"]["id"])
        self.assertEqual(1, len(self.fake.threads))

    def test_incomplete_last_jsonl_record_waits_for_newline(self) -> None:
        self.configure(42)
        activity = self.work / "issue-42/activity"
        activity.mkdir()
        event = {"schema_version": 1, "sequence": 1, "event_id": "partial", "recorded_at": "2026-11-26T10:00:00Z",
                 "issue": 42, "session": "issue-42/attempt-01/a", "recipe": "enabu-recipe-a",
                 "recipe_number": None, "command": None, "activity": "partial event", "status": "progress"}
        events = activity / "events.jsonl"
        events.write_text(json.dumps(event), encoding="utf-8")
        publisher = self.publisher()
        self.assertEqual(0, publisher.process_once()["sent"])
        with events.open("a", encoding="utf-8") as stream:
            stream.write("\n")
        self.assertEqual(1, publisher.process_once()["sent"])

    def test_retry_after_send_failure_keeps_pending_then_delivers(self) -> None:
        self.configure(42)
        self.event(42)
        self.fake.fail_send_once = True
        first = self.publisher().process_once()
        self.assertEqual(1, len(first["errors"]))
        self.assertIn("pending_delivery", self.state(42))
        second = self.publisher().process_once()
        self.assertEqual((1, 0, []), (second["sent"], second["reconciled"], second["errors"]))
        self.assertNotIn("pending_delivery", self.state(42))

    def test_crash_after_acceptance_is_reconciled_without_duplicate(self) -> None:
        self.configure(42)
        self.event(42)
        self.fake.accept_then_fail_once = True
        first = self.publisher().process_once()
        self.assertEqual(1, len(first["errors"]))
        thread_id = next(iter(self.fake.threads))
        self.assertEqual(1, len(self.fake.messages[thread_id]))
        second = self.publisher().process_once()
        self.assertEqual((0, 1, []), (second["sent"], second["reconciled"], second["errors"]))
        self.assertEqual(1, len(self.fake.messages[thread_id]))

    def test_restart_after_confirmed_delivery_has_no_remote_work(self) -> None:
        self.configure(42)
        self.event(42)
        self.publisher().process_once()
        self.fake.calls.clear()
        report = self.publisher().process_once()
        self.assertEqual((0, 0, []), (report["sent"], report["reconciled"], report["errors"]))
        self.assertEqual([], self.fake.calls)

    def test_channel_change_requires_explicit_recovery(self) -> None:
        directory = self.configure(42)
        self.event(42)
        self.publisher().process_once()
        config = json.loads((directory / "config.json").read_text(encoding="utf-8"))
        config["channel_id"] = "300000000000000000"
        (directory / "config.json").write_text(json.dumps(config), encoding="utf-8")
        self.event(42, 2)
        report = self.publisher().process_once()
        self.assertIn("explicit recovery is required", report["errors"][0]["error"])
        thread_id = self.state(42)["thread"]["id"]
        self.assertEqual(1, len(self.fake.messages[thread_id]))

    def test_corrupt_cursor_is_isolated_from_other_issue(self) -> None:
        first_dir = self.configure(41)
        self.event(41)
        (first_dir / "state.json").write_text("{not json", encoding="utf-8")
        self.configure(42)
        self.event(42)
        report = self.publisher().process_once()
        self.assertEqual((1, 1), (len(report["errors"]), report["sent"]))
        self.assertEqual(42, report["actions"][0]["issue"])

    def test_cursor_ahead_of_feed_is_rejected_without_remote_call(self) -> None:
        self.configure(42)
        self.event(42)
        self.publisher().process_once()
        state_path = self.work / "issue-42/discord/state.json"
        state = json.loads(state_path.read_text(encoding="utf-8"))
        state["delivery"].update({"last_sequence": 2, "last_event_id": "missing"})
        state_path.write_text(json.dumps(state), encoding="utf-8")
        self.fake.calls.clear()
        report = self.publisher().process_once()
        self.assertIn("cursor does not match", report["errors"][0]["error"])
        self.assertEqual([], self.fake.calls)

    def test_archive_locks_thread_retries_and_blocks_deletion_until_confirmed(self) -> None:
        self.configure(42)
        self.event(42)
        self.publisher().process_once()
        archive = self.work / "archive"
        archive.mkdir()
        (self.work / "issue-42").rename(archive / "issue-42")
        self.fake.fail_set_once = True
        failed = self.publisher().process_once()
        self.assertEqual(1, len(failed["errors"]))
        self.assertEqual((False, "Discord thread is not confirmed archived and locked"),
                         can_delete_archived(self.work, 42))
        closed = self.publisher().process_once()
        self.assertEqual((1, []), (closed["threads_closed"], closed["errors"]))
        thread_id = self.state(42, archived=True)["thread"]["id"]
        self.assertTrue(self.fake.threads[thread_id]["archived"])
        self.assertTrue(self.fake.threads[thread_id]["locked"])
        self.assertEqual((True, "Discord thread closure is confirmed"), can_delete_archived(self.work, 42))

    def test_archive_never_publishes_and_restore_reopens_same_thread_at_cursor(self) -> None:
        self.configure(42)
        self.event(42)
        self.publisher().process_once()
        thread_id = self.state(42)["thread"]["id"]
        archive = self.work / "archive"
        archive.mkdir()
        (self.work / "issue-42").rename(archive / "issue-42")
        activity = archive / "issue-42/activity/events.jsonl"
        prior = activity.read_text(encoding="utf-8")
        extra = json.loads(prior.splitlines()[0])
        extra.update({"sequence": 2, "event_id": "archived-event", "activity": "must wait"})
        activity.write_text(prior + json.dumps(extra) + "\n", encoding="utf-8")
        self.publisher().process_once()
        self.assertEqual(1, len(self.fake.messages[thread_id]))
        (archive / "issue-42").rename(self.work / "issue-42")
        restored = self.publisher().process_once()
        self.assertEqual((1, 1, []), (restored["threads_reopened"], restored["sent"], restored["errors"]))
        self.assertEqual(thread_id, self.state(42)["thread"]["id"])
        self.assertEqual(1, len(self.fake.threads))

    def test_archived_issue_without_thread_is_deletable(self) -> None:
        directory = self.work / "archive/issue-42"
        directory.mkdir(parents=True)
        self.assertEqual((True, "no Discord thread was recorded"), can_delete_archived(self.work, 42))

    def test_unreconciled_thread_creation_blocks_deletion(self) -> None:
        directory = self.work / "archive/issue-42/discord"
        directory.mkdir(parents=True)
        (directory / "state.json").write_text(json.dumps({
            "schema_version": 1,
            "issue": 42,
            "issue_instance_id": "a" * 32,
            "pending_thread": {"channel_id": self.CHANNEL, "name": "Issue #42 [aaaaaaaa]"},
        }), encoding="utf-8")
        self.assertEqual((False, "Discord thread creation is not reconciled"),
                         can_delete_archived(self.work, 42))

    def test_secret_permissions_and_local_check_do_not_expose_token(self) -> None:
        self.configure(42)
        secrets_dir = self.work / "discord"
        secrets_dir.mkdir()
        secret = "very-private-token"
        path = secrets_dir / "secrets.json"
        path.write_text(json.dumps({"schema_version": 1, "bot_token": secret}), encoding="utf-8")
        path.chmod(0o644)
        report = validate_local_workspace(self.work)
        rendered = json.dumps(report)
        self.assertIn("permissions are too broad", rendered)
        self.assertNotIn(secret, rendered)
        path.chmod(0o600)
        secrets_dir.chmod(0o700)
        self.assertEqual(secret, load_secrets(self.work)["bot_token"])
        self.assertEqual([], validate_local_workspace(self.work)["errors"])

    def test_message_contains_no_unmodeled_command_output_or_mentions(self) -> None:
        self.configure(42)
        self.event(42, activity="working @everyone")
        report = self.publisher().process_once()
        self.assertEqual([], report["errors"])
        message = next(iter(self.fake.messages.values()))[0]["content"]
        self.assertNotIn("command output", message)
        self.assertIn("@everyone", message)  # REST client suppresses parsing through allowed_mentions.

    def test_cli_check_and_deletion_guard_are_offline(self) -> None:
        self.configure(42)
        secrets_dir = self.work / "discord"
        secrets_dir.mkdir(mode=0o700)
        secrets = secrets_dir / "secrets.json"
        secrets.write_text(json.dumps({"schema_version": 1, "bot_token": "private"}), encoding="utf-8")
        secrets.chmod(0o600)
        checked = subprocess.run(
            [sys.executable, "-m", "ai_evo_skills.cli", "discord-publisher", "check"],
            cwd=self.root, text=True, capture_output=True, check=False,
        )
        self.assertEqual(0, checked.returncode, checked.stderr)
        self.assertEqual([], json.loads(checked.stdout)["errors"])
        (self.work / "archive/issue-43").mkdir(parents=True)
        deletion = subprocess.run(
            [sys.executable, "-m", "ai_evo_skills.cli", "discord-publisher", "can-delete", "--issue", "43"],
            cwd=self.root, text=True, capture_output=True, check=False,
        )
        self.assertEqual(0, deletion.returncode, deletion.stderr)
        self.assertTrue(json.loads(deletion.stdout)["allowed"])


if __name__ == "__main__":
    unittest.main()
