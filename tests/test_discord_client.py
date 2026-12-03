from __future__ import annotations

import io
import json
import unittest
import urllib.error
from unittest.mock import patch

from ai_evo_skills.discord_client import DiscordClientError, DiscordRestClient


class Response:
    def __init__(self, value):
        self.raw = json.dumps(value).encode("utf-8") if value is not None else b""

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return self.raw


class DiscordRestClientTest(unittest.TestCase):
    CHANNEL = "200000000000000000"
    THREAD = "300000000000000000"
    MESSAGE = "400000000000000000"

    def test_list_threads_returns_active_and_archived_threads_only_for_parent(self) -> None:
        other_channel = "200000000000000001"
        archived_id = "300000000000000001"

        def thread(thread_id, parent_id, name, archived):
            return {"id": thread_id, "parent_id": parent_id, "name": name,
                    "thread_metadata": {"archived": archived, "locked": archived}}

        def open_request(request, timeout):
            self.assertEqual(15.0, timeout)
            if request.full_url.endswith(f"/channels/{self.CHANNEL}"):
                return Response({"guild_id": "100000000000000000"})
            if request.full_url.endswith("/guilds/100000000000000000/threads/active"):
                return Response({"threads": [
                    thread(self.THREAD, self.CHANNEL, "Issue #42 [aaaaaaaa]", False),
                    thread("300000000000000002", other_channel, "Other", False),
                ]})
            if f"/channels/{self.CHANNEL}/threads/archived/public" in request.full_url:
                return Response({"threads": [
                    thread(archived_id, self.CHANNEL, "Issue #41 [bbbbbbbb]", True),
                ], "has_more": False})
            raise AssertionError(request.full_url)

        client = DiscordRestClient("private-token")
        with patch("urllib.request.urlopen", side_effect=open_request):
            threads = client.list_threads(self.CHANNEL)
        self.assertEqual([self.THREAD, archived_id], [item["id"] for item in threads])

    def test_send_disables_mentions_and_returns_message_id(self) -> None:
        captured = []

        def open_request(request, timeout):
            captured.append((request, timeout))
            return Response({"id": self.MESSAGE})

        client = DiscordRestClient("private-token")
        with patch("urllib.request.urlopen", side_effect=open_request):
            message_id = client.send_message(self.THREAD, "hello @everyone")
        self.assertEqual(self.MESSAGE, message_id)
        request, timeout = captured[0]
        self.assertEqual(("POST", 15.0), (request.method, timeout))
        self.assertEqual({"content": "hello @everyone", "allowed_mentions": {"parse": []}},
                         json.loads(request.data))
        self.assertEqual("Bot private-token", request.get_header("Authorization"))

    def test_send_guided_message_includes_buttons_and_disables_mentions(self) -> None:
        client = DiscordRestClient("private-token")
        buttons = [{"type": 1, "components": [{"type": 2, "style": 1,
                    "label": "Choose", "custom_id": "ai-evo:command:!choose 0123456789abcdef yes"}]}]
        with patch("urllib.request.urlopen", return_value=Response({"id": self.MESSAGE})) as opened:
            self.assertEqual(self.MESSAGE, client.send_message(self.THREAD, "Choose one", components=buttons))
        payload = json.loads(opened.call_args.args[0].data)
        self.assertEqual(buttons, payload["components"])
        self.assertEqual({"parse": []}, payload["allowed_mentions"])

    def test_rate_limit_waits_for_retry_after_and_retries_same_request(self) -> None:
        waits = []
        limited = urllib.error.HTTPError(
            "https://discord.test", 429, "limited", {"Retry-After": "0.20"},
            io.BytesIO(json.dumps({
                "message": "You are being rate limited.", "retry_after": 0.25, "global": False,
            }).encode("utf-8")),
        )
        client = DiscordRestClient("private-token", sleeper=waits.append)

        with patch("urllib.request.urlopen", side_effect=[limited, Response({"id": self.MESSAGE})]) as opened:
            message_id = client.send_message(self.THREAD, "hello")

        self.assertEqual(self.MESSAGE, message_id)
        self.assertEqual([0.25], waits)
        self.assertEqual(2, opened.call_count)
        requests = [call.args[0] for call in opened.call_args_list]
        self.assertEqual(["POST", "POST"], [request.method for request in requests])
        self.assertEqual(requests[0].data, requests[1].data)

    def test_rate_limit_uses_retry_after_header_when_body_omits_it(self) -> None:
        waits = []
        limited = urllib.error.HTTPError(
            "https://discord.test", 429, "limited", {"Retry-After": "0.75"},
            io.BytesIO(json.dumps({"message": "slow down", "global": True}).encode("utf-8")),
        )
        client = DiscordRestClient("private-token", sleeper=waits.append)

        with patch("urllib.request.urlopen", side_effect=[limited, Response({"id": self.MESSAGE})]):
            self.assertEqual(self.MESSAGE, client.send_message(self.THREAD, "hello"))

        self.assertEqual([0.75], waits)

    def test_rate_limit_retry_count_is_bounded(self) -> None:
        def limited() -> urllib.error.HTTPError:
            return urllib.error.HTTPError(
                "https://discord.test", 429, "limited", {},
                io.BytesIO(json.dumps({"message": "slow down", "retry_after": 0.1}).encode("utf-8")),
            )

        waits = []
        client = DiscordRestClient("private-token", max_rate_limit_retries=1, sleeper=waits.append)
        with patch("urllib.request.urlopen", side_effect=[limited(), limited()]):
            with self.assertRaisesRegex(DiscordClientError, "after 1 automatic retries"):
                client.send_message(self.THREAD, "hello")
        self.assertEqual([0.1], waits)

    def test_forum_thread_gets_issue_starter_message(self) -> None:
        requests = []
        thread = {"id": self.THREAD, "parent_id": self.CHANNEL, "name": "Issue #42 [abc12345]",
                  "thread_metadata": {"archived": False, "locked": False}}

        def open_request(request, timeout):
            requests.append(request)
            self.assertEqual(15.0, timeout)
            return Response({"type": 15} if request.method == "GET" else thread)

        client = DiscordRestClient("private-token")
        with patch("urllib.request.urlopen", side_effect=open_request):
            created = client.create_thread(self.CHANNEL, thread["name"], "## Issue #42\nDescrizione")
        self.assertEqual(self.THREAD, created["id"])
        payload = json.loads(requests[1].data)
        self.assertEqual("## Issue #42\nDescrizione", payload["message"]["content"])
        self.assertEqual([], payload["message"]["allowed_mentions"]["parse"])
        self.assertNotIn("type", payload)

    def test_find_message_reads_history_without_network_library(self) -> None:
        page = [{"id": self.MESSAGE, "content": "`ai-evo:event:" + "a" * 64 + "`"}]
        client = DiscordRestClient("private-token")
        with patch("urllib.request.urlopen", return_value=Response(page)):
            found = client.find_message(self.THREAD, "ai-evo:event:" + "a" * 64, None)
        self.assertEqual(self.MESSAGE, found)

    def test_rename_thread_updates_only_its_name(self) -> None:
        captured = []
        renamed = {"id": self.THREAD, "parent_id": self.CHANNEL, "name": "Issue #42 · Useful title [abc12345]",
                   "thread_metadata": {"archived": False, "locked": False}}

        def open_request(request, timeout):
            captured.append(request)
            return Response(renamed)

        client = DiscordRestClient("private-token")
        with patch("urllib.request.urlopen", side_effect=open_request):
            result = client.set_thread_name(self.THREAD, renamed["name"])
        self.assertEqual(renamed["name"], result["name"])
        self.assertEqual("PATCH", captured[0].method)
        self.assertEqual({"name": renamed["name"]}, json.loads(captured[0].data))

    def test_delete_thread_is_idempotent_for_missing_remote_thread(self) -> None:
        missing = urllib.error.HTTPError(
            "https://discord.test", 404, "not found", {},
            io.BytesIO(json.dumps({"message": "Unknown Channel"}).encode("utf-8")),
        )
        client = DiscordRestClient("private-token")
        with patch("urllib.request.urlopen", side_effect=missing):
            self.assertFalse(client.delete_thread(self.THREAD))

    def test_http_diagnostic_redacts_token(self) -> None:
        token = "private-token"
        error = urllib.error.HTTPError(
            "https://discord.test", 400, "bad", {},
            io.BytesIO(json.dumps({"message": f"rejected {token}"}).encode("utf-8")),
        )
        client = DiscordRestClient(token)
        with patch("urllib.request.urlopen", side_effect=error):
            with self.assertRaisesRegex(DiscordClientError, r"rejected \[redacted\]") as raised:
                client.send_message(self.THREAD, "hello")
        self.assertNotIn(token, str(raised.exception))


if __name__ == "__main__":
    unittest.main()
