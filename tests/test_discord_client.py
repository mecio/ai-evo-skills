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

    def test_forum_thread_gets_neutral_starter_message(self) -> None:
        requests = []
        thread = {"id": self.THREAD, "parent_id": self.CHANNEL, "name": "Issue #42 [abc12345]",
                  "thread_metadata": {"archived": False, "locked": False}}

        def open_request(request, timeout):
            requests.append(request)
            self.assertEqual(15.0, timeout)
            return Response({"type": 15} if request.method == "GET" else thread)

        client = DiscordRestClient("private-token")
        with patch("urllib.request.urlopen", side_effect=open_request):
            created = client.create_thread(self.CHANNEL, thread["name"])
        self.assertEqual(self.THREAD, created["id"])
        payload = json.loads(requests[1].data)
        self.assertEqual("AI Evo issue activity thread.", payload["message"]["content"])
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
