from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from ai_evo_skills.activity import append
from ai_evo_skills.discord_client import DiscordClientError
from ai_evo_skills.discord_publisher import (
    DiscordPublisher,
    EventReader,
    GitHubIssueTitleResolver,
    StateError,
    activity_control_lock,
    activity_mute_status,
    can_delete_archived,
    delivery_key,
    format_event,
    load_secrets,
    publisher_lock,
    set_activity_mute,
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

    def list_threads(self, channel_id: str) -> list[dict[str, Any]]:
        self.calls.append(("list_threads", channel_id))
        return [dict(value) for value in self.threads.values()
                if value["parent_id"] == channel_id]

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

    def set_thread_name(self, thread_id: str, name: str) -> dict[str, Any]:
        self.calls.append(("set_thread_name", thread_id, name))
        self.threads[thread_id]["name"] = name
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

    def configure(self, issue: int, *, enabled: bool = True) -> Path:
        directory = self.work / f"issue-{issue}" / "discord"
        directory.mkdir(parents=True, exist_ok=True)
        config_dir = self.work / "discord"
        config_dir.mkdir(exist_ok=True)
        value: dict[str, Any] = {"schema_version": 1, "enabled": enabled, "channel_id": self.CHANNEL}
        (config_dir / "config.json").write_text(json.dumps(value), encoding="utf-8")
        return directory

    def event(self, issue: int, number: int = 1, *, activity: str | None = None) -> dict[str, Any]:
        return append(self.root, issue, f"issue-{issue}/attempt-01/02-analyze", "enabu-recipe-02-analyze",
                      "enabu-cmd-analyze", activity or f"step {number}", "completed", f"event-{number}")

    def publisher(self) -> DiscordPublisher:
        return DiscordPublisher(self.work, self.fake, title_resolver=lambda issue: f"Test issue {issue}")

    def state(self, issue: int, *, archived: bool = False) -> dict[str, Any]:
        prefix = self.work / "archive" if archived else self.work
        return json.loads((prefix / f"issue-{issue}/discord/state.json").read_text(encoding="utf-8"))

    def test_disabled_global_config_creates_no_thread_or_message(self) -> None:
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
        self.assertEqual("Issue #42 · Test issue 42 [" + self.state(42)["issue_instance_id"][:8] + "]",
                         self.fake.threads[thread_id]["name"])
        messages = self.fake.messages[thread_id]
        self.assertIn(delivery_key(first), messages[0]["content"])
        self.assertIn(delivery_key(second), messages[1]["content"])
        self.assertEqual("🟢 Issue #42 · **step 1** · completed", messages[0]["content"].splitlines()[0])
        self.assertEqual("🟢 Issue #42 · **step 2** · completed", messages[1]["content"].splitlines()[0])
        state = self.state(42)
        self.assertEqual((2, "event-2", messages[1]["id"]),
                         (state["delivery"]["last_sequence"], state["delivery"]["last_event_id"],
                          state["delivery"]["last_message_id"]))

    def test_status_colors_and_recipe_shape_are_visible_on_first_line(self) -> None:
        symbols = {
            "started": ("🔵", "🟦"), "progress": ("🟡", "🟨"),
            "completed": ("🟢", "🟩"), "failed": ("🔴", "🟥"),
            "waiting": ("🟣", "🟪"),
        }
        for status, (command_symbol, recipe_symbol) in symbols.items():
            event = {"issue": 42, "session": "issue-42/attempt-01/step", "recipe": "acme-recipe-work",
                     "command": "acme-cmd-work", "activity": "detect_use_case", "status": status,
                     "recorded_at": "2026-11-27T10:00:00Z", "event_id": "step:progress"}
            self.assertEqual(f"{command_symbol} Issue #42 · **detect_use_case** · {status}",
                             format_event(event, "marker").splitlines()[0])
            event.update(command=None, activity="acme-recipe-work", event_id="step:recipe:start")
            self.assertEqual(f"{recipe_symbol} Issue #42 · **acme-recipe-work** · {status}",
                             format_event(event, "marker").splitlines()[0])
            event["event_id"] = "step:note"
            self.assertEqual(f"{command_symbol} Issue #42 · **acme-recipe-work** · {status}",
                             format_event(event, "marker").splitlines()[0])

    def test_activity_markdown_cannot_break_bold_title(self) -> None:
        event = {"issue": 42, "session": "issue-42/attempt-01/step", "recipe": "acme-recipe-work",
                 "command": "acme-cmd-work", "activity": "check *value*", "status": "progress",
                 "recorded_at": "2026-11-27T10:00:00Z", "event_id": "step:progress"}
        self.assertEqual("🟡 Issue #42 · **check \\*value\\*** · progress",
                         format_event(event, "marker").splitlines()[0])

    def test_one_global_channel_creates_separate_threads_for_all_active_issues(self) -> None:
        self.configure(41)
        self.event(41)
        self.configure(42)
        self.event(42)
        report = self.publisher().process_once()
        self.assertEqual((2, 2, []), (report["threads_created"], report["sent"], report["errors"]))
        first, second = self.state(41)["thread"], self.state(42)["thread"]
        self.assertEqual(self.CHANNEL, first["channel_id"])
        self.assertEqual(self.CHANNEL, second["channel_id"])
        self.assertNotEqual(first["id"], second["id"])
        self.assertFalse((self.work / "issue-41/discord/config.json").exists())
        self.assertFalse((self.work / "issue-42/discord/config.json").exists())

    def test_one_shot_issue_filter_does_not_touch_other_issues(self) -> None:
        self.configure(41)
        self.event(41)
        self.configure(42)
        self.event(42)
        report = self.publisher().process_once(only_issue=42)
        self.assertEqual((1, 1, 1, []),
                         (report["checked"], report["threads_created"], report["sent"], report["errors"]))
        self.assertFalse((self.work / "issue-41/discord/state.json").exists())
        self.assertTrue((self.work / "issue-42/discord/state.json").exists())

    def test_global_config_initializes_issue_state_directory_when_missing(self) -> None:
        self.configure(41)
        (self.work / "issue-42").mkdir()
        report = self.publisher().process_once()
        self.assertEqual((2, []), (report["threads_created"], report["errors"]))
        self.assertTrue((self.work / "issue-42/discord/state.json").is_file())
        self.assertEqual(0o700, (self.work / "issue-42/discord").stat().st_mode & 0o777)

    def test_missing_global_config_does_not_publish(self) -> None:
        (self.work / "issue-42").mkdir()
        report = self.publisher().process_once()
        self.assertEqual((1, 0, []), (report["skipped"], report["threads_created"], report["errors"]))
        self.assertEqual([], self.fake.calls)

    def test_local_check_reports_encrypted_only_config_as_not_ready(self) -> None:
        directory = self.work / "discord"
        directory.mkdir()
        (directory / "config.json.enc").write_text("encrypted fixture", encoding="utf-8")
        report = validate_local_workspace(self.work)
        self.assertIn("config decrypt", report["errors"][0]["error"])

    def test_mute_skips_all_activity_and_unmute_sends_only_new_events(self) -> None:
        self.configure(42)
        self.event(42, 1)
        self.publisher().process_once()
        thread_id = self.state(42)["thread"]["id"]
        self.assertEqual(1, len(self.fake.messages[thread_id]))

        muted = set_activity_mute(self.work, True)
        self.assertTrue(muted["activity_muted"])
        self.event(42, 2)
        self.fake.calls.clear()
        during = self.publisher().process_once()
        self.assertEqual((0, 1, []), (during["sent"], during["activity_skipped"], during["errors"]))
        self.assertEqual([], self.fake.calls)
        self.event(42, 3)  # Publisher is stopped before unmute.
        resumed = set_activity_mute(self.work, False)
        self.assertEqual((False, 1), (resumed["activity_muted"], resumed["activity_skipped"]))
        self.assertEqual(3, self.state(42)["skipped_activity"]["last_sequence"])
        self.publisher().process_once()
        self.assertEqual(1, len(self.fake.messages[thread_id]))

        self.event(42, 4)
        report = self.publisher().process_once()
        self.assertEqual((1, []), (report["sent"], report["errors"]))
        self.assertEqual(2, len(self.fake.messages[thread_id]))
        self.assertIn("step 4", self.fake.messages[thread_id][-1]["content"])
        self.assertNotIn("skipped_activity", self.state(42))

    def test_mute_prevents_new_thread_but_unmute_creates_it_without_backlog(self) -> None:
        self.configure(42)
        set_activity_mute(self.work, True)
        self.event(42, 1)
        report = self.publisher().process_once()
        self.assertEqual((0, 0, 1), (report["threads_created"], report["sent"], report["activity_skipped"]))
        self.assertEqual([], self.fake.calls)
        set_activity_mute(self.work, False)
        after = self.publisher().process_once()
        self.assertEqual((1, 0, []), (after["threads_created"], after["sent"], after["errors"]))
        self.event(42, 2)
        self.assertEqual(1, self.publisher().process_once()["sent"])

    def test_one_toggle_skips_activity_for_every_active_issue(self) -> None:
        self.configure(41)
        self.configure(42)
        set_activity_mute(self.work, True)
        self.event(41)
        self.event(42)
        report = self.publisher().process_once()
        self.assertEqual((2, 0, []), (report["activity_skipped"], report["sent"], report["errors"]))
        self.assertEqual([], self.fake.calls)
        set_activity_mute(self.work, False)
        resumed = self.publisher().process_once()
        self.assertEqual((2, 0, []), (resumed["threads_created"], resumed["sent"], resumed["errors"]))

    def test_mute_discards_uncertain_pending_delivery_without_resend(self) -> None:
        self.configure(42)
        self.event(42, 1)
        self.fake.accept_then_fail_once = True
        self.assertEqual(1, len(self.publisher().process_once()["errors"]))
        thread_id = self.state(42)["thread"]["id"]
        self.assertIn("pending_delivery", self.state(42))
        set_activity_mute(self.work, True)
        self.assertNotIn("pending_delivery", self.state(42))
        set_activity_mute(self.work, False)
        self.publisher().process_once()
        self.assertEqual(1, len(self.fake.messages[thread_id]))

    def test_archive_closes_thread_while_activity_is_muted(self) -> None:
        self.configure(42)
        self.event(42)
        self.publisher().process_once()
        set_activity_mute(self.work, True)
        archive = self.work / "archive"
        archive.mkdir()
        (self.work / "issue-42").rename(archive / "issue-42")
        report = self.publisher().process_once()
        self.assertEqual((1, 0, []), (report["threads_closed"], report["sent"], report["errors"]))
        self.assertEqual((True, "Discord thread closure is confirmed"), can_delete_archived(self.work, 42))

    def test_activity_toggle_cli_is_local_and_global(self) -> None:
        self.configure(42)
        self.event(42)
        def invoke(action: str) -> dict[str, Any]:
            completed = subprocess.run(
                [sys.executable, "-m", "ai_evo_skills.cli", "work", "discord", "activity", action],
                cwd=self.root, text=True, capture_output=True, check=False,
            )
            self.assertEqual(0, completed.returncode, completed.stderr)
            return json.loads(completed.stdout)
        self.assertFalse(invoke("status")["activity_muted"])
        self.assertTrue(invoke("mute")["activity_muted"])
        self.assertTrue(activity_mute_status(self.work)["activity_muted"])
        self.assertFalse(invoke("unmute")["activity_muted"])
        self.assertEqual([], self.fake.calls)

    def test_toggle_remains_available_while_publisher_holds_service_lock(self) -> None:
        self.configure(42)
        with publisher_lock(self.work):
            with activity_control_lock(self.work):
                self.event(42)  # Local logging does not wait on Discord's pass lock.
            self.assertTrue(set_activity_mute(self.work, True)["activity_muted"])
        self.assertEqual(1, len((self.work / "issue-42/activity/events.jsonl").read_text().splitlines()))

    def test_invalid_global_config_does_not_publish(self) -> None:
        self.configure(42)
        (self.work / "discord/config.json").write_text('{invalid', encoding="utf-8")
        report = self.publisher().process_once()
        self.assertEqual("global", report["errors"][0]["location"])
        self.assertEqual(0, report["threads_created"])
        self.assertEqual([], self.fake.calls)

    def test_event_without_recipe_or_command_remains_invalid(self) -> None:
        event = self.event(42)
        event['recipe'] = ''
        event['command'] = None
        with self.assertRaisesRegex(StateError, 'invalid recipe'):
            EventReader._validate(event, 42, 1)

    def test_existing_stable_thread_is_reused(self) -> None:
        directory = self.configure(42)
        instance = "a" * 32
        (directory / "state.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "issue_instance_id": instance,
            "issue_title": "Test issue 42",
            "pending_thread": {"channel_id": self.CHANNEL,
                               "name": "Issue #42 · Test issue 42 [aaaaaaaa]"},
        }), encoding="utf-8")
        name = "Issue #42 · Test issue 42 [aaaaaaaa]"
        existing = self.fake.create_thread(self.CHANNEL, name)
        self.fake.calls.clear()
        self.event(42)
        report = self.publisher().process_once()
        self.assertEqual((0, 1, 1), (report["threads_created"], report["threads_reused"], report["sent"]))
        self.assertEqual(existing["id"], self.state(42)["thread"]["id"])
        self.assertEqual(1, len(self.fake.threads))

    def test_existing_legacy_thread_is_renamed_without_replacement(self) -> None:
        directory = self.configure(42)
        instance = "a" * 32
        old_name = "Issue #42 [aaaaaaaa]"
        existing = self.fake.create_thread(self.CHANNEL, old_name)
        (directory / "state.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "issue_instance_id": instance,
            "thread": {"id": existing["id"], "channel_id": existing["parent_id"], "name": old_name,
                       "archived": False, "locked": False, "confirmed_at": "2026-11-26T10:00:00Z"},
        }), encoding="utf-8")
        self.fake.calls.clear()
        self.event(42)
        report = self.publisher().process_once()
        expected = "Issue #42 · Test issue 42 [aaaaaaaa]"
        self.assertEqual((0, 1, 1, []),
                         (report["threads_created"], report["threads_renamed"], report["sent"], report["errors"]))
        self.assertEqual(expected, self.fake.threads[existing["id"]]["name"])
        self.assertEqual(existing["id"], self.state(42)["thread"]["id"])

    def test_title_is_normalized_and_truncated_with_stable_suffix(self) -> None:
        self.configure(42)
        publisher = DiscordPublisher(
            self.work, self.fake, title_resolver=lambda _issue: "  A title\nwith   spaces " + "x" * 150,
        )
        report = publisher.process_once()
        self.assertEqual([], report["errors"])
        name = next(iter(self.fake.threads.values()))["name"]
        self.assertLessEqual(len(name), 100)
        self.assertTrue(name.startswith("Issue #42 · A title with spaces "))
        self.assertIn("… [", name)
        self.assertTrue(name.endswith("[" + self.state(42)["issue_instance_id"][:8] + "]"))

    def test_github_title_resolver_uses_checkout_and_ignores_repo_override(self) -> None:
        result = subprocess.CompletedProcess([], 0, stdout=json.dumps({"title": "  Real\n title  "}), stderr="")
        with patch.dict(os.environ, {"GH_REPO": "wrong/repository"}), \
                patch("ai_evo_skills.discord_publisher.subprocess.run", return_value=result) as run:
            title = GitHubIssueTitleResolver(self.root)(42)
        self.assertEqual("Real title", title)
        arguments, options = run.call_args
        self.assertEqual(["gh", "issue", "view", "42", "--json", "title"], arguments[0])
        self.assertEqual(self.root, options["cwd"])
        self.assertNotIn("GH_REPO", options["env"])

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
        config_path = self.work / "discord/config.json"
        config = json.loads(config_path.read_text(encoding="utf-8"))
        config["channel_id"] = "300000000000000000"
        config_path.write_text(json.dumps(config), encoding="utf-8")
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

    def test_archived_worklog_adopts_and_closes_unique_managed_thread_without_local_state(self) -> None:
        config = self.work / "discord"
        config.mkdir()
        (config / "config.json").write_text(json.dumps({
            "schema_version": 1, "enabled": True, "channel_id": self.CHANNEL,
        }), encoding="utf-8")
        (self.work / "archive/issue-42").mkdir(parents=True)
        existing = self.fake.create_thread(
            self.CHANNEL, "Issue #42 · Historical title [abcdef12]",
        )
        self.fake.calls.clear()

        report = self.publisher().process_once()

        self.assertEqual((1, 1, []),
                         (report["threads_adopted"], report["threads_closed"], report["errors"]))
        state = self.state(42, archived=True)
        self.assertEqual(existing["id"], state["thread"]["id"])
        self.assertTrue(state["thread"]["archived"])
        self.assertTrue(state["thread"]["locked"])
        self.assertEqual(["thread-adopted", "thread-closed"],
                         [action["action"] for action in report["actions"]])

    def test_archived_worklog_does_not_choose_between_duplicate_managed_threads(self) -> None:
        config = self.work / "discord"
        config.mkdir()
        (config / "config.json").write_text(json.dumps({
            "schema_version": 1, "enabled": False, "channel_id": self.CHANNEL,
        }), encoding="utf-8")
        (self.work / "archive/issue-42").mkdir(parents=True)
        first = self.fake.create_thread(self.CHANNEL, "Issue #42 · First [aaaaaaaa]")
        second = self.fake.create_thread(self.CHANNEL, "Issue #42 · Second [bbbbbbbb]")
        self.fake.calls.clear()

        report = self.publisher().process_once()

        self.assertIn("multiple managed Discord threads", report["errors"][0]["error"])
        self.assertFalse((self.work / "archive/issue-42/discord/state.json").exists())
        self.assertFalse(self.fake.threads[first["id"]]["archived"])
        self.assertFalse(self.fake.threads[second["id"]]["archived"])

    def test_archived_worklog_records_confirmed_absence_and_does_not_rescan(self) -> None:
        config = self.work / "discord"
        config.mkdir()
        (config / "config.json").write_text(json.dumps({
            "schema_version": 1, "enabled": True, "channel_id": self.CHANNEL,
        }), encoding="utf-8")
        (self.work / "archive/issue-42").mkdir(parents=True)

        first = self.publisher().process_once()
        self.assertEqual([], first["errors"])
        self.assertEqual("not-created", self.state(42, archived=True)["thread_lifecycle"])
        self.assertEqual((True, "no Discord thread was created"), can_delete_archived(self.work, 42))
        self.assertEqual(1, sum(call[0] == "list_threads" for call in self.fake.calls))

        self.fake.calls.clear()
        second = self.publisher().process_once()
        self.assertEqual([], second["errors"])
        self.assertEqual([], self.fake.calls)

    def test_archived_thread_closes_even_when_global_publication_is_disabled(self) -> None:
        self.configure(42)
        self.event(42)
        self.publisher().process_once()
        archive = self.work / "archive"
        archive.mkdir()
        (self.work / "issue-42").rename(archive / "issue-42")
        config_path = self.work / "discord/config.json"
        config = json.loads(config_path.read_text(encoding="utf-8"))
        config["enabled"] = False
        config_path.write_text(json.dumps(config), encoding="utf-8")
        report = self.publisher().process_once()
        self.assertEqual((1, []), (report["threads_closed"], report["errors"]))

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

    def test_configured_archived_issue_requires_discovery_before_deletion(self) -> None:
        config = self.work / "discord"
        config.mkdir()
        (config / "config.json").write_text(json.dumps({
            "schema_version": 1, "enabled": False, "channel_id": self.CHANNEL,
        }), encoding="utf-8")
        (self.work / "archive/issue-42").mkdir(parents=True)
        self.assertEqual((False, "Discord thread discovery has not been reconciled"),
                         can_delete_archived(self.work, 42))

    def test_unreconciled_thread_creation_blocks_deletion(self) -> None:
        directory = self.work / "archive/issue-42/discord"
        directory.mkdir(parents=True)
        (directory / "state.json").write_text(json.dumps({
            "schema_version": 1,
            "issue": 42,
            "issue_instance_id": "a" * 32,
            "issue_title": "Test issue 42",
            "pending_thread": {"channel_id": self.CHANNEL,
                               "name": "Issue #42 · Test issue 42 [aaaaaaaa]"},
        }), encoding="utf-8")
        self.assertEqual((False, "Discord thread creation is not reconciled"),
                         can_delete_archived(self.work, 42))

    def test_secret_permissions_and_local_check_do_not_expose_token(self) -> None:
        self.configure(42)
        secrets_dir = self.work / "discord"
        secrets_dir.mkdir(exist_ok=True)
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
        secrets_dir.mkdir(mode=0o700, exist_ok=True)
        secrets_dir.chmod(0o700)
        secrets = secrets_dir / "secrets.json"
        secrets.write_text(json.dumps({"schema_version": 1, "bot_token": "private"}), encoding="utf-8")
        secrets.chmod(0o600)
        checked = subprocess.run(
            [sys.executable, "-m", "ai_evo_skills.cli", "work", "discord", "check"],
            cwd=self.root, text=True, capture_output=True, check=False,
        )
        self.assertEqual(0, checked.returncode, checked.stderr)
        self.assertEqual([], json.loads(checked.stdout)["errors"])
        (self.work / "archive/issue-43").mkdir(parents=True)
        self.publisher().process_once()
        deletion = subprocess.run(
            [sys.executable, "-m", "ai_evo_skills.cli", "work", "discord", "can-delete", "--issue", "43"],
            cwd=self.root, text=True, capture_output=True, check=False,
        )
        self.assertEqual(0, deletion.returncode, deletion.stderr)
        self.assertTrue(json.loads(deletion.stdout)["allowed"])


if __name__ == "__main__":
    unittest.main()
