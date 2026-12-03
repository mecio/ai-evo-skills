"""Small Discord REST client used by the issue activity publisher."""
from __future__ import annotations

import json
import math
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable


class DiscordClientError(RuntimeError):
    """A recoverable Discord transport or API failure."""

    def __init__(self, message: str, *, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


def _snowflake(value: str, label: str) -> str:
    if not isinstance(value, str) or not value.isdigit() or not 17 <= len(value) <= 20 or value.startswith("0"):
        raise ValueError(f"invalid Discord {label}")
    return value


class DiscordRestClient:
    """Discord v10 operations needed by the publisher, with no third-party dependency."""

    def __init__(self, token: str, *, api_base: str = "https://discord.com/api/v10", timeout: float = 15.0,
                 max_rate_limit_retries: int = 5,
                 sleeper: Callable[[float], None] | None = None):
        if not isinstance(token, str) or not token or "\n" in token or "\r" in token:
            raise ValueError("invalid Discord bot token")
        if not api_base.startswith(("https://", "http://")):
            raise ValueError("invalid Discord API base URL")
        if (isinstance(max_rate_limit_retries, bool) or not isinstance(max_rate_limit_retries, int)
                or max_rate_limit_retries < 0):
            raise ValueError("max rate limit retries must be a non-negative integer")
        if sleeper is not None and not callable(sleeper):
            raise ValueError("Discord rate limit sleeper must be callable")
        self._token = token
        self._api_base = api_base.rstrip("/")
        self._timeout = timeout
        self._max_rate_limit_retries = max_rate_limit_retries
        self._sleep = sleeper if sleeper is not None else time.sleep

    def _redact(self, value: object) -> str:
        return str(value).replace(self._token, "[redacted]")[:300]

    @staticmethod
    def _retry_after(error: urllib.error.HTTPError, value: Any) -> float | None:
        candidates: list[float] = []
        body_value = value.get("retry_after") if isinstance(value, dict) else None
        for raw in (body_value, error.headers.get("Retry-After") if error.headers else None):
            if isinstance(raw, bool) or raw is None:
                continue
            try:
                seconds = float(raw)
            except (TypeError, ValueError):
                continue
            if math.isfinite(seconds) and seconds >= 0:
                candidates.append(seconds)
        return max(candidates) if candidates else None

    def _request(self, method: str, path: str, payload: dict[str, Any] | None = None,
                 query: dict[str, str | int] | None = None) -> Any:
        url = self._api_base + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        body = None if payload is None else json.dumps(payload, ensure_ascii=True).encode("utf-8")
        rate_limit_retries = 0
        while True:
            request = urllib.request.Request(url, data=body, method=method, headers={
                "Authorization": f"Bot {self._token}",
                "Content-Type": "application/json",
                "User-Agent": "ai-evo-skills-discord-publisher/1",
            })
            try:
                with urllib.request.urlopen(request, timeout=self._timeout) as response:
                    raw = response.read()
                break
            except urllib.error.HTTPError as exc:
                try:
                    detail_value = json.loads(exc.read().decode("utf-8", errors="replace"))
                    detail = (detail_value.get("message", "request rejected")
                              if isinstance(detail_value, dict) else "request rejected")
                except (ValueError, OSError):
                    detail_value, detail = None, "request rejected"
                retry_after = self._retry_after(exc, detail_value) if exc.code == 429 else None
                if retry_after is not None and rate_limit_retries < self._max_rate_limit_retries:
                    rate_limit_retries += 1
                    self._sleep(retry_after)
                    continue
                suffix = (f" after {rate_limit_retries} automatic retries"
                          if exc.code == 429 and rate_limit_retries else "")
                raise DiscordClientError(
                    f"Discord API returned HTTP {exc.code}{suffix}: {self._redact(detail)}",
                    status_code=exc.code,
                ) from exc
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                detail = exc.reason if isinstance(exc, urllib.error.URLError) else exc
                raise DiscordClientError(f"Discord API is unavailable: {self._redact(detail)}") from exc
        if not raw:
            return None
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise DiscordClientError("Discord API returned invalid JSON") from exc

    @staticmethod
    def _thread(value: Any) -> dict[str, Any]:
        if not isinstance(value, dict):
            raise DiscordClientError("Discord API returned an invalid thread")
        thread_id = _snowflake(value.get("id"), "thread id")
        parent_id = _snowflake(value.get("parent_id"), "parent channel id")
        name = value.get("name")
        metadata = value.get("thread_metadata")
        if not isinstance(name, str) or not isinstance(metadata, dict):
            raise DiscordClientError("Discord API returned incomplete thread metadata")
        archived, locked = metadata.get("archived"), metadata.get("locked", False)
        if type(archived) is not bool or type(locked) is not bool:
            raise DiscordClientError("Discord API returned invalid thread state")
        return {"id": thread_id, "parent_id": parent_id, "name": name,
                "archived": archived, "locked": locked}

    def list_threads(self, channel_id: str) -> list[dict[str, Any]]:
        channel_id = _snowflake(channel_id, "channel id")
        channel = self._request("GET", f"/channels/{channel_id}")
        guild_id = channel.get("guild_id") if isinstance(channel, dict) else None
        guild_id = _snowflake(guild_id, "server id")
        found: dict[str, dict[str, Any]] = {}
        active = self._request("GET", f"/guilds/{guild_id}/threads/active")
        if not isinstance(active, dict) or not isinstance(active.get("threads"), list):
            raise DiscordClientError("Discord API returned an invalid active-thread list")
        for raw in active["threads"]:
            thread = self._thread(raw)
            if thread["parent_id"] == channel_id:
                found[thread["id"]] = thread

        before: str | None = None
        while True:
            query: dict[str, str | int] = {"limit": 100}
            if before:
                query["before"] = before
            page = self._request("GET", f"/channels/{channel_id}/threads/archived/public", query=query)
            if not isinstance(page, dict) or not isinstance(page.get("threads"), list):
                raise DiscordClientError("Discord API returned an invalid archived-thread list")
            for raw in page["threads"]:
                thread = self._thread(raw)
                if thread["parent_id"] == channel_id:
                    found[thread["id"]] = thread
            if page.get("has_more") is not True:
                break
            raw_threads = page["threads"]
            metadata = raw_threads[-1].get("thread_metadata") if raw_threads and isinstance(raw_threads[-1], dict) else None
            next_before = metadata.get("archive_timestamp") if isinstance(metadata, dict) else None
            if not isinstance(next_before, str) or not next_before or next_before == before:
                raise DiscordClientError("Discord archived-thread pagination did not advance")
            before = next_before
        return sorted(found.values(), key=lambda item: int(item["id"]))

    def find_threads(self, channel_id: str, name: str) -> list[dict[str, Any]]:
        return [thread for thread in self.list_threads(channel_id) if thread["name"] == name]

    def create_thread(self, channel_id: str, name: str, starter: str) -> dict[str, Any]:
        channel_id = _snowflake(channel_id, "channel id")
        if not isinstance(name, str) or not 1 <= len(name) <= 100:
            raise ValueError("invalid Discord thread name")
        if not isinstance(starter, str) or not 1 <= len(starter) <= 2000:
            raise ValueError("invalid Discord starter message")
        channel = self._request("GET", f"/channels/{channel_id}")
        channel_type = channel.get("type") if isinstance(channel, dict) else None
        payload: dict[str, Any] = {"name": name, "auto_archive_duration": 10080}
        if channel_type in {0, 5}:  # guild text or announcement channel
            payload["type"] = 11  # public thread
        elif channel_type in {15, 16}:  # forum or media channel
            payload["message"] = {
                "content": starter,
                "allowed_mentions": {"parse": []},
            }
        else:
            raise DiscordClientError("configured Discord channel does not support public issue threads")
        value = self._request("POST", f"/channels/{channel_id}/threads", payload)
        return self._thread(value)

    def get_thread(self, thread_id: str) -> dict[str, Any]:
        thread_id = _snowflake(thread_id, "thread id")
        return self._thread(self._request("GET", f"/channels/{thread_id}"))

    def get_channel_guild(self, channel_id: str) -> str:
        channel_id = _snowflake(channel_id, "channel id")
        value = self._request("GET", f"/channels/{channel_id}")
        if not isinstance(value, dict):
            raise DiscordClientError("Discord API returned an invalid channel")
        return _snowflake(value.get("guild_id"), "server id")

    def set_thread_name(self, thread_id: str, name: str) -> dict[str, Any]:
        thread_id = _snowflake(thread_id, "thread id")
        if not isinstance(name, str) or not 1 <= len(name) <= 100:
            raise ValueError("invalid Discord thread name")
        return self._thread(self._request("PATCH", f"/channels/{thread_id}", {"name": name}))

    def set_thread_state(self, thread_id: str, *, archived: bool, locked: bool) -> dict[str, Any]:
        thread_id = _snowflake(thread_id, "thread id")
        return self._thread(self._request("PATCH", f"/channels/{thread_id}", {
            "archived": archived, "locked": locked,
        }))

    def delete_thread(self, thread_id: str) -> bool:
        """Delete a thread, treating an already absent thread as converged."""
        thread_id = _snowflake(thread_id, "thread id")
        try:
            self._request("DELETE", f"/channels/{thread_id}")
        except DiscordClientError as exc:
            if exc.status_code == 404:
                return False
            raise
        return True

    def send_message(self, thread_id: str, content: str,
                     *, components: list[dict[str, Any]] | None = None) -> str:
        thread_id = _snowflake(thread_id, "thread id")
        if not isinstance(content, str) or not 1 <= len(content) <= 2000:
            raise ValueError("invalid Discord message")
        payload: dict[str, Any] = {
            "content": content,
            "allowed_mentions": {"parse": []},
        }
        if components is not None:
            payload["components"] = components
        value = self._request("POST", f"/channels/{thread_id}/messages", payload)
        message_id = value.get("id") if isinstance(value, dict) else None
        return _snowflake(message_id, "message id")

    def messages_after(self, thread_id: str, after_message_id: str | None,
                       *, max_messages: int = 1000) -> list[dict[str, Any]]:
        """Read bounded message history in chronological order for reconnect recovery."""
        thread_id = _snowflake(thread_id, "thread id")
        if after_message_id is not None:
            after_message_id = _snowflake(after_message_id, "message id")
        if not 1 <= max_messages <= 10_000:
            raise ValueError("invalid Discord recovery limit")
        cursor = after_message_id
        before: str | None = None
        collected: list[dict[str, Any]] = []
        while len(collected) < max_messages:
            query: dict[str, str | int] = {"limit": min(100, max_messages - len(collected))}
            if cursor:
                query["after"] = cursor
            elif before:
                query["before"] = before
            page = self._request("GET", f"/channels/{thread_id}/messages", query=query)
            if not isinstance(page, list):
                raise DiscordClientError("Discord API returned an invalid message page")
            parsed: list[dict[str, Any]] = []
            for item in page:
                if not isinstance(item, dict):
                    raise DiscordClientError("Discord API returned an invalid message")
                message_id = _snowflake(item.get("id"), "message id")
                if cursor is None or int(message_id) > int(cursor):
                    parsed.append(item)
            parsed.sort(key=lambda item: int(item["id"]))
            if not parsed:
                break
            collected.extend(parsed)
            if after_message_id is None:
                next_before = parsed[0]["id"]
                if before == next_before:
                    raise DiscordClientError("Discord message recovery cursor did not advance")
                before = next_before
            else:
                next_cursor = parsed[-1]["id"]
                if cursor == next_cursor:
                    raise DiscordClientError("Discord message recovery cursor did not advance")
                cursor = next_cursor
            if len(page) < query["limit"]:
                break
        return sorted(collected, key=lambda item: int(item["id"]))

    def find_message(self, thread_id: str, marker: str, after_message_id: str | None,
                     *, expected_author_id: str | None = None) -> str | None:
        thread_id = _snowflake(thread_id, "thread id")
        if after_message_id is not None:
            after_message_id = _snowflake(after_message_id, "message id")
        if expected_author_id is not None:
            expected_author_id = _snowflake(expected_author_id, "bot user id")
        before: str | None = None
        while True:
            query: dict[str, str | int] = {"limit": 100}
            if before:
                query["before"] = before
            page = self._request("GET", f"/channels/{thread_id}/messages", query=query)
            if not isinstance(page, list):
                raise DiscordClientError("Discord API returned an invalid message list")
            ids: list[str] = []
            for value in page:
                if not isinstance(value, dict):
                    continue
                message_id = value.get("id")
                content = value.get("content")
                try:
                    message_id = _snowflake(message_id, "message id")
                except ValueError:
                    continue
                ids.append(message_id)
                author = value.get("author")
                if (after_message_id is None or int(message_id) > int(after_message_id)) and isinstance(content, str) and marker in content \
                        and (expected_author_id is None or isinstance(author, dict)
                             and author.get("id") == expected_author_id):
                    return message_id
            if len(page) < 100 or not ids:
                return None
            oldest = min(ids, key=int)
            if after_message_id is not None and int(oldest) <= int(after_message_id):
                return None
            if oldest == before:
                raise DiscordClientError("Discord message pagination did not advance")
            before = oldest
