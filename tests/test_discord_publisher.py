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
    GitHubIssueDescriptionResolver,
    GitHubIssueTitleResolver,
    IssueMetadata,
    StateError,
    activity_control_lock,
    activity_mute_status,
    can_delete_archived,
    delivery_key,
    format_event,
    format_issue_starter,
    load_issue_milestone,
    load_secrets,
    publisher_lock,
    set_activity_mute,
    validate_local_workspace,
)
from ai_evo_skills.worklog_paths import locate_issue_worklog


class FakeDiscord:
    def __init__(self) -> None:
        self.threads: dict[str, dict[str, Any]] = {}
        self.messages: dict[str, list[dict[str, str]]] = {}
        self.calls: list[tuple[Any, ...]] = []
        self.next_id = 100000000000000000
        self.fail_send_once = False
        self.accept_then_fail_once = False
        self.fail_set_once = False
        self.fail_delete_once = False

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

    def create_thread(self, channel_id: str, name: str, starter: str = "") -> dict[str, Any]:
        self.calls.append(("create_thread", channel_id, name, starter))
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

    def delete_thread(self, thread_id: str) -> bool:
        self.calls.append(("delete_thread", thread_id))
        if self.fail_delete_once:
            self.fail_delete_once = False
            raise DiscordClientError("temporary delete failure")
        if thread_id not in self.threads:
            return False
        del self.threads[thread_id]
        self.messages.pop(thread_id, None)
        return True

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

    def event(self, issue: int, number: int = 1, *, activity: str | None = None,
              pull_request_url: str | None = None) -> dict[str, Any]:
        return append(self.root, issue, f"issue-{issue}/attempt-01/02-analyze", "acme-recipe-02-analyze",
                      "acme-cmd-analyze", activity or f"step {number}", "completed", f"event-{number}",
                      pull_request_url=pull_request_url)

    def metadata(self, issue: int, milestone: str | None, *, directory: Path | None = None,
                 title: str | None = None, body: str | None = None) -> None:
        directory = directory or self.work / f"issue-{issue}"
        directory.mkdir(parents=True, exist_ok=True)
        value = {
            "schema_version": 1,
            "issue": issue,
            "repository": "acme/project",
            "source": "github",
            "milestone": milestone,
            "observed_at": "2026-11-27T17:04:26Z",
        }
        if title is not None:
            value["title"] = title
        if body is not None:
            value["body"] = body
        (directory / "issue-metadata.json").write_text(json.dumps(value), encoding="utf-8")

    def publisher(self) -> DiscordPublisher:
        return DiscordPublisher(
            self.work, self.fake,
            title_resolver=lambda issue: f"Test issue {issue}",
            description_resolver=lambda issue: f"Test description {issue}",
        )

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
        starter = next(call[3] for call in self.fake.calls if call[0] == "create_thread")
        self.assertEqual("## Issue #42 · Test issue 42", starter.splitlines()[0])
        self.assertIn("!language en|it (default: en)", starter)
        self.assertIn("Test description 42", starter)
        self.assertIn("🟢 Issue #42 · **step 1** · completed", messages[0]["content"])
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

    def test_active_issue_message_contains_full_milestone_title_with_slash(self) -> None:
        self.configure(42)
        self.metadata(42, "release/18.19.0")
        event = self.event(42)

        report = self.publisher().process_once()

        self.assertEqual([], report["errors"])
        starter = next(call[3] for call in self.fake.calls if call[0] == "create_thread")
        message = next(iter(self.fake.messages.values()))[0]["content"]
        self.assertIn("Milestone: `release/18.19.0`", starter.splitlines())
        self.assertIn("GitHub: https://github.com/acme/project/issues/42", starter.splitlines())
        self.assertIn(delivery_key(event), message)

    def test_null_milestone_is_rendered_explicitly(self) -> None:
        self.configure(42)
        self.metadata(42, None)
        self.event(42)

        report = self.publisher().process_once()

        self.assertEqual([], report["errors"])
        starter = next(call[3] for call in self.fake.calls if call[0] == "create_thread")
        self.assertIn("Milestone: none", starter.splitlines())

    def test_issue_starter_is_prepared_without_activity_events(self) -> None:
        self.configure(42)
        self.metadata(42, None, title="Ready issue", body="Description before activity events.")

        report = self.publisher().process_once()

        self.assertEqual((1, 0, []), (report["threads_created"], report["sent"], report["errors"]))
        starter = next(call[3] for call in self.fake.calls if call[0] == "create_thread")
        self.assertIn("Ready issue", starter)
        self.assertIn("Description before activity events.", starter)

    def test_issue_description_is_resolved_when_thread_is_created_without_events(self) -> None:
        self.configure(42)
        self.metadata(42, None)

        report = self.publisher().process_once()

        self.assertEqual((1, 0, []), (report["threads_created"], report["sent"], report["errors"]))
        starter = next(call[3] for call in self.fake.calls if call[0] == "create_thread")
        self.assertIn("Test issue 42", starter)
        self.assertIn("Test description 42", starter)
        self.assertEqual("Test description 42", self.state(42)["issue_description"])

    def test_issue_starter_preserves_description_markdown(self) -> None:
        description = ("Problem statement.\n\n## Scope\n- First item\n- Second item\n\n"
                       "## Acceptance criteria\n- `pytest` passes.")

        starter = format_issue_starter(42, "Fix checkout", description, None)

        self.assertIn("## Issue #42 · Fix checkout\n\n" + description + "\n\nIssue: `#42`", starter)

    def test_issue_starter_precedes_activity_and_later_messages_are_compact(self) -> None:
        self.configure(42)
        self.metadata(
            42, "release/18.19.0", title="Cached issue title",
            body="Cached issue description with acceptance criteria.",
        )
        first = self.event(42, 1)
        second = self.event(42, 2)
        publisher = DiscordPublisher(
            self.work, self.fake,
            title_resolver=lambda _issue: self.fail("cached title should be used"),
            description_resolver=lambda _issue: self.fail("cached body should be used"),
        )

        report = publisher.process_once()

        self.assertEqual((2, []), (report["sent"], report["errors"]))
        messages = next(iter(self.fake.messages.values()))
        intro = next(call[3] for call in self.fake.calls if call[0] == "create_thread")
        self.assertEqual("## Issue #42 · Cached issue title", intro.splitlines()[0])
        self.assertIn("Cached issue description with acceptance criteria.", intro)
        self.assertIn("Issue: `#42`", intro)
        self.assertIn("Repository: `acme/project`", intro)
        self.assertIn("GitHub: https://github.com/acme/project/issues/42", intro)
        self.assertIn("Milestone: `release/18.19.0`", intro)
        self.assertNotIn("🟢 Issue #42", intro)
        self.assertNotIn(delivery_key(first), intro)
        self.assertEqual("🟢 Issue #42 · **step 1** · completed", messages[0]["content"].splitlines()[0])
        self.assertNotIn("Cached issue description", messages[0]["content"])
        compact = messages[1]["content"]
        self.assertEqual("🟢 Issue #42 · **step 2** · completed", compact.splitlines()[0])
        self.assertNotIn("Repository:", compact)
        self.assertNotIn("GitHub:", compact)
        self.assertNotIn("Milestone:", compact)
        self.assertIn(delivery_key(second), compact)

    def test_missing_issue_metadata_omits_milestone_without_blocking_delivery(self) -> None:
        self.configure(42)
        self.event(42)

        report = self.publisher().process_once()

        self.assertEqual((1, []), (report["sent"], report["errors"]))
        message = next(iter(self.fake.messages.values()))[0]["content"]
        self.assertFalse(any(line.startswith("Milestone:") for line in message.splitlines()))
        self.assertFalse(any(line.startswith("Repository:") for line in message.splitlines()))
        self.assertFalse(any(line.startswith("GitHub:") for line in message.splitlines()))

    def test_nested_archived_issue_metadata_is_read_from_resolved_issue_root(self) -> None:
        archived = self.work / "archive/release/18.19.0/issue-42"
        self.metadata(42, "release/18.19.0", directory=archived)

        location = locate_issue_worklog(self.work, 42)

        self.assertIsNotNone(location)
        self.assertFalse(location.active)
        self.assertEqual((True, "release/18.19.0"), load_issue_milestone(location.path, 42))

    def test_milestone_message_near_discord_limit_preserves_final_marker(self) -> None:
        event = {
            "issue": 42,
            "session": "s" * 500,
            "recipe": "r" * 500,
            "command": "c" * 500,
            "activity": "\\*" * 500,
            "status": "completed",
            "recorded_at": "2" * 100,
            "event_id": "near-limit",
        }
        marker = delivery_key(event)

        rendered = format_event(event, marker, milestone=(True, "release/" + "m" * 2000))

        self.assertGreater(len(rendered), 1700)
        self.assertLessEqual(len(rendered), 2000)
        self.assertIn("\nMilestone: `release/", rendered)
        self.assertTrue(rendered.endswith(f"`{marker}`"))

    def test_long_issue_starter_is_bounded_and_event_retains_marker(self) -> None:
        event = {
            "issue": 42,
            "session": "s" * 256,
            "recipe": "r" * 64,
            "command": "c" * 128,
            "activity": "a" * 500,
            "status": "completed",
            "recorded_at": "2026-11-27T10:00:00Z",
            "event_id": "intro-limit",
        }
        marker = delivery_key(event)

        starter = format_issue_starter(42, "t" * 1024, "d" * (64 * 1024),
                                       IssueMetadata("owner/repo", "m" * 1024))
        rendered = format_event(event, marker)

        self.assertLessEqual(len(starter), 2000)
        self.assertTrue(starter.startswith("## Issue #42"))
        self.assertNotIn("## Issue #42", rendered)
        self.assertIn("🟢 Issue #42", rendered)
        self.assertTrue(rendered.endswith(f"`{marker}`"))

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

    def test_nested_archive_categories_are_discovered_without_descending_into_issue_worklogs(self) -> None:
        config = self.work / "discord"
        config.mkdir()
        (config / "config.json").write_text(json.dumps({
            "schema_version": 1, "enabled": True, "channel_id": self.CHANNEL,
        }), encoding="utf-8")
        archived = self.work / "archive/release/18.19.0/issue-42"
        archived.mkdir(parents=True)
        (archived / "attempt-01/subissues/issue-99").mkdir(parents=True)
        existing = self.fake.create_thread(self.CHANNEL, "Issue #42 [aaaaaaaa]")
        self.fake.calls.clear()

        report = self.publisher().process_once(only_issue=42)

        self.assertEqual((1, 1, []),
                         (report["checked"], report["threads_deleted"], report["errors"]))
        self.assertNotIn(existing["id"], self.fake.threads)
        self.assertEqual("deleted", json.loads((archived / "discord/state.json").read_text())["thread_lifecycle"])
        self.assertFalse((archived / "attempt-01/subissues/issue-99/discord").exists())

    def test_can_delete_finds_issue_in_nested_archive_category(self) -> None:
        directory = self.work / "archive/release/18.19.0/issue-42/discord"
        directory.mkdir(parents=True)
        (directory / "state.json").write_text(json.dumps({
            "schema_version": 1, "issue": 42, "thread_lifecycle": "deleted",
        }), encoding="utf-8")
        self.assertEqual((True, "Discord thread deletion is confirmed"),
                         can_delete_archived(self.work, 42))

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

    def test_archive_deletes_thread_while_activity_is_muted(self) -> None:
        self.configure(42)
        self.event(42)
        self.publisher().process_once()
        set_activity_mute(self.work, True)
        archive = self.work / "archive"
        archive.mkdir()
        (self.work / "issue-42").rename(archive / "issue-42")
        report = self.publisher().process_once()
        self.assertEqual((1, 0, []), (report["threads_deleted"], report["sent"], report["errors"]))
        self.assertEqual((True, "Discord thread deletion is confirmed"), can_delete_archived(self.work, 42))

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

    def test_github_description_resolver_uses_checkout_and_ignores_repo_override(self) -> None:
        result = subprocess.CompletedProcess([], 0, stdout=json.dumps({"body": "  Issue body  "}), stderr="")
        with patch.dict(os.environ, {"GH_REPO": "wrong/repository"}), \
                patch("ai_evo_skills.discord_publisher.subprocess.run", return_value=result) as run:
            description = GitHubIssueDescriptionResolver(self.root)(42)
        self.assertEqual("Issue body", description)
        arguments, options = run.call_args
        self.assertEqual(["gh", "issue", "view", "42", "--json", "body"], arguments[0])
        self.assertEqual(self.root, options["cwd"])
        self.assertNotIn("GH_REPO", options["env"])

    def test_incomplete_last_jsonl_record_waits_for_newline(self) -> None:
        self.configure(42)
        activity = self.work / "issue-42/activity"
        activity.mkdir()
        event = {"schema_version": 1, "sequence": 1, "event_id": "partial", "recorded_at": "2026-11-26T10:00:00Z",
                 "issue": 42, "session": "issue-42/attempt-01/a", "recipe": "acme-recipe-a",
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

    def test_archive_deletes_thread_retries_and_blocks_worklog_deletion_until_confirmed(self) -> None:
        self.configure(42)
        self.event(42)
        self.publisher().process_once()
        archive = self.work / "archive"
        archive.mkdir()
        (self.work / "issue-42").rename(archive / "issue-42")
        thread_id = self.state(42, archived=True)["thread"]["id"]
        self.fake.fail_delete_once = True
        failed = self.publisher().process_once()
        self.assertEqual(1, len(failed["errors"]))
        self.assertEqual((False, "Discord thread deletion is not confirmed"),
                         can_delete_archived(self.work, 42))
        deleted = self.publisher().process_once()
        self.assertEqual((1, []), (deleted["threads_deleted"], deleted["errors"]))
        self.assertNotIn(thread_id, self.fake.threads)
        self.assertEqual("deleted", self.state(42, archived=True)["thread_lifecycle"])
        self.assertEqual((True, "Discord thread deletion is confirmed"), can_delete_archived(self.work, 42))

    def test_archived_worklog_adopts_and_deletes_unique_managed_thread_without_local_state(self) -> None:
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
                         (report["threads_adopted"], report["threads_deleted"], report["errors"]))
        state = self.state(42, archived=True)
        self.assertEqual("deleted", state["thread_lifecycle"])
        self.assertNotIn("thread", state)
        self.assertNotIn(existing["id"], self.fake.threads)
        self.assertEqual(["thread-adopted", "thread-deleted"],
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
        self.assertIn(first["id"], self.fake.threads)
        self.assertIn(second["id"], self.fake.threads)

    def test_archived_worklog_records_confirmed_absence_and_does_not_rescan(self) -> None:
        config = self.work / "discord"
        config.mkdir()
        (config / "config.json").write_text(json.dumps({
            "schema_version": 1, "enabled": True, "channel_id": self.CHANNEL,
        }), encoding="utf-8")
        (self.work / "archive/issue-42").mkdir(parents=True)

        publisher = self.publisher()
        first = publisher.process_once()
        self.assertEqual([], first["errors"])
        self.assertEqual("not-created", self.state(42, archived=True)["thread_lifecycle"])
        self.assertEqual((True, "no Discord thread was created"), can_delete_archived(self.work, 42))
        self.assertEqual(1, sum(call[0] == "list_threads" for call in self.fake.calls))

        self.fake.calls.clear()
        second = publisher.process_once()
        self.assertEqual([], second["errors"])
        self.assertEqual([], self.fake.calls)

        existing = self.fake.create_thread(self.CHANNEL, "Issue #42")
        self.fake.calls.clear()
        restarted = self.publisher().process_once()
        self.assertEqual((1, 1, []),
                         (restarted["threads_adopted"], restarted["threads_deleted"], restarted["errors"]))
        self.assertNotIn(existing["id"], self.fake.threads)
        self.assertEqual("deleted", self.state(42, archived=True)["thread_lifecycle"])

    def test_once_reconciles_thread_already_absent_after_lost_delete_confirmation(self) -> None:
        self.configure(42)
        self.event(42)
        self.publisher().process_once()
        thread_id = self.state(42)["thread"]["id"]
        archive = self.work / "archive"
        archive.mkdir()
        (self.work / "issue-42").rename(archive / "issue-42")
        del self.fake.threads[thread_id]
        self.fake.messages.pop(thread_id)
        self.fake.calls.clear()

        report = self.publisher().process_once()

        self.assertEqual((0, 1, []),
                         (report["threads_deleted"], report["reconciled"], report["errors"]))
        self.assertIn(("delete_thread", thread_id), self.fake.calls)
        self.assertEqual("deleted", self.state(42, archived=True)["thread_lifecycle"])

    def test_archived_thread_is_deleted_even_when_global_publication_is_disabled(self) -> None:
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
        self.assertEqual((1, []), (report["threads_deleted"], report["errors"]))

    def test_archive_never_publishes_and_restore_creates_new_thread_at_cursor(self) -> None:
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
        self.assertNotIn(thread_id, self.fake.threads)
        (archive / "issue-42").rename(self.work / "issue-42")
        restored = self.publisher().process_once()
        self.assertEqual((1, 0, 1, []),
                         (restored["threads_created"], restored["threads_reopened"],
                          restored["sent"], restored["errors"]))
        self.assertNotEqual(thread_id, self.state(42)["thread"]["id"])
        self.assertEqual(1, len(self.fake.threads))
        restored_thread = self.state(42)["thread"]["id"]
        starter = [call[3] for call in self.fake.calls if call[0] == "create_thread"][-1]
        self.assertEqual("## Issue #42 · Test issue 42",
                         starter.splitlines()[0])
        self.assertEqual("🟢 Issue #42 · **must wait** · completed",
                         self.fake.messages[restored_thread][0]["content"].splitlines()[0])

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

    def test_pull_request_activity_renders_clickable_url(self) -> None:
        self.configure(42)
        url = "https://github.com/acme/project/pull/321"
        event = self.event(42, activity="Pull request #321 pubblicata", pull_request_url=url)

        report = self.publisher().process_once()

        self.assertEqual((1, []), (report["sent"], report["errors"]))
        message = next(iter(self.fake.messages.values()))[0]["content"]
        self.assertIn(f"Pull request: {url}", message.splitlines())
        self.assertIn(delivery_key(event), message)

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
