# Discord issue activity publisher

[Back to the README](../README.md)

The Discord publisher is a process separate from recipe execution. It reads the issue activity feed, creates or
recovers one Discord thread for each explicitly enabled issue, publishes confirmed JSONL records in sequence and
stores delivery state beside that issue. Discord downtime never changes a recipe transition or an activity event.

The implementation uses the Discord REST API directly and has no third-party runtime dependency. The client is an
injected interface in the publisher, so the complete state machine can be tested offline with a fake client.

## Private layout

Resolve the work root through the checkout's `.ai-evo` marker; do not copy a workstation-specific absolute path
into configuration. The supported layout is:

```text
.ai-evo-work/
├── discord/
│   └── secrets.json
├── issue-42/
│   ├── activity/
│   │   ├── events.jsonl
│   │   └── current.json
│   └── discord/
│       ├── config.json
│       └── state.json
└── archive/
    └── issue-37/
        ├── activity/
        └── discord/
            ├── config.json
            └── state.json
```

Only bot credentials are global. Issue enablement, channel selection, thread identity and delivery position move
with the issue. There is no global issue/thread index that can retain a removed issue.

## Discord bot token

Declare the optional provider in `.ai-evo-prj/setup.yaml` when the project wants Discord prepared before the first
issue enables it:

```yaml
version: "1.0"
setups:
  - id: discord-publisher
    required: false
```

An enabled issue configuration also activates this setup automatically. Run the generic synchronizer:

```sh
.ai-evo/bin/ai-evo-skills setup-sync
```

Unless Discord is skipped for this run, it creates `.ai-evo-work/discord` with mode `0700` and a
`.ai-evo-work/discord/secrets.json` skeleton with mode `0600`:

```json
{
  "schema_version": 1,
  "bot_token": null
}
```

Obtain the token through the authorized Discord administration process, replace `null` with the JSON string value
using a private editor, and rerun `setup-sync`. Do not put the token in a command-line argument, repository, log or
message. The synchronizer validates the result and repairs both permission modes without printing or overwriting the
secret.

To continue the current analysis without Discord:

```sh
.ai-evo/bin/ai-evo-skills setup-sync --skip discord-publisher
```

The skip applies only to that invocation, writes nothing and is checked again next time. See the generic
[setup synchronization contract](setup-sync.md). The publisher rejects group- or world-readable secret directories
and files, symbolic links, unexpected fields, multiline tokens and malformed JSON. It never includes the token or
the secret-file contents in messages, reports or diagnostics.

Enable an individual issue with `.ai-evo-work/issue-42/discord/config.json`:

```json
{
  "schema_version": 1,
  "enabled": true,
  "channel_id": "123456789012345678",
  "thread_name": "Issue 42 — OAuth login"
}
```

`thread_name` is optional and may contain 1–80 characters on one line. The publisher appends an eight-character
instance suffix generated before the first remote call. The resulting exact name is stable across restart and
lets the publisher recover a thread created immediately before a process crash. A new worklog instance for a
reused issue number receives a different suffix and does not reopen the old issue's thread.

The file must contain `enabled` and a valid Discord snowflake `channel_id` even while disabled. Merely creating an
issue, activity feed or `discord/` directory never enables publication. Coordinates remain per issue rather than
in the global secret file.

The parent may be a guild text, announcement, forum or media channel. Text and announcement parents receive a
public thread; forum and media parents receive a post with a neutral starter message. Unsupported channel types
fail without changing local delivery state.

## Local state

`state.json` is publisher-owned and must not be edited. A typical confirmed state is:

```json
{
  "schema_version": 1,
  "issue": 42,
  "issue_instance_id": "45e0c5f3667a4936b6b18d3accc196fc",
  "thread": {
    "id": "234567890123456789",
    "channel_id": "123456789012345678",
    "name": "Issue 42 — OAuth login [45e0c5f3]",
    "archived": false,
    "locked": false,
    "confirmed_at": "2026-11-26T14:35:00Z"
  },
  "delivery": {
    "last_sequence": 18,
    "last_event_id": "issue-42/attempt-01:step:review:completed",
    "last_message_id": "345678901234567890"
  }
}
```

Before thread creation, the publisher atomically writes `pending_thread` with the exact channel id and stable name;
it removes that record only after saving the confirmed association. Before a send, it atomically writes
`pending_delivery` with the next sequence, event id and stable
SHA-256 delivery key. It updates `delivery` and removes the pending record only after Discord returns the message
id. State writes use a same-directory temporary file, `fsync`, atomic replacement and directory `fsync`; a broken
or inconsistent cursor stops only that issue.

The activity reader uses `events.jsonl`, never `current.json`, and validates schema, issue and contiguous sequence.
Within a long-running service it reads only appended bytes. A final record without its newline is retained as an
incomplete tail and is not published until the writer finishes it.

## Delivery and duplicate guarantee

Each Discord message contains a non-secret marker derived from issue, session and event id. When a prior
`pending_delivery` exists, the publisher searches messages newer than the last confirmed message:

- if it finds the marker, it advances the cursor without sending;
- if it does not find the marker, it retries the send;
- if Discord history cannot be read, it leaves the pending record unchanged and retries later.

This covers the critical case where Discord accepted a message but the process terminated before saving the
cursor. The practical guarantee depends on Discord retaining and returning the message history. Manual message
deletion can cause a replacement message, and a copied marker can be mistaken for the original; therefore this is
not an unconditional exactly-once claim. The service never advances a cursor from an unconfirmed send response.

Thread creation has the analogous recovery mechanism: the issue instance id is saved before the API call and the
publisher searches active and public archived threads for the exact stable name before creating one. Multiple
matches are an explicit recovery error. If a recorded thread is deleted or inaccessible, the publisher reports
the condition and never silently creates a replacement. Changing an issue's configured `channel_id` after an
association exists is also an explicit recovery error; the publisher does not silently migrate or abandon a thread.

Messages contain only modeled event fields: concise activity, status, session, recording time and the recipe
and command when applicable. A direct command note has an empty `recipe` and a non-empty `command`; its message
shows the command without a recipe line. Raw command output and secrets are not part of the feed. REST sends
disable all mention parsing.

## Run and diagnose

Check or repair developer-local prerequisites:

```sh
.ai-evo/bin/ai-evo-skills setup-sync
```

Validate local files without contacting Discord:

```sh
.ai-evo/bin/ai-evo-skills discord-publisher check
```

Perform one convergence pass and exit nonzero if any issue fails:

```sh
.ai-evo/bin/ai-evo-skills discord-publisher once
```

Run a foreground polling service:

```sh
.ai-evo/bin/ai-evo-skills discord-publisher run --interval 5 --max-backoff 60
```

`run` handles `SIGINT` and `SIGTERM`, holds an exclusive lock on the private Discord configuration directory,
and refuses a second publisher for the same work root. An external service manager may restart it. Successful idle
polls produce no output; failures are reported on stderr without secrets and use exponential backoff. The event
reader caches unchanged files, and issues with no new event or lifecycle transition make no Discord call.

## Archive, restore and deletion

Directory position is the lifecycle source of truth:

- `.ai-evo-work/issue-42/` is active. An enabled issue has an open, unlocked thread and publishes new events.
- `.ai-evo-work/archive/issue-42/` is archived. It never publishes events and converges the existing thread to
  `archived: true, locked: true`.
- moving the directory back restores the same thread with `archived: false, locked: false` and resumes from the
  confirmed cursor.

Archiving remains local and succeeds while Discord is unavailable. The publisher retains the last confirmed remote
state and retries archive+lock later. Repeating close or reopen operations is idempotent. The bot requires View
Channel, Read Message History, Send Messages in Threads, Create Public Threads and Manage Threads as applicable to
the configured parent.

Before any supported workflow permanently deletes an archived worklog, require:

```sh
.ai-evo/bin/ai-evo-skills discord-publisher can-delete --issue 42
```

The command exits successfully only when no thread was created or `state.json` confirms both archived and locked.
It rejects an unresolved thread-creation window and any open thread. Core deletion workflows must call the same
`can_delete_archived` predicate. Direct filesystem removal bypasses this guard and is unsupported.

Archive or restore can race a poll. The publisher rechecks that the issue is still active immediately before every
send; once it observes the archived location it performs lifecycle reconciliation only. It never reads archived
activity as a publication backlog.

## Recovery

Use these rules rather than editing `state.json` casually:

- Network/API failure: leave the issue in place and retry; local events and pending state are intact.
- Permission failure: grant the required Discord permissions, then rerun `once` or leave `run` active.
- Inaccessible recorded thread: restore access or perform an explicit, reviewed state migration. Automatic thread
  replacement is intentionally forbidden.
- Corrupt cursor or state: restore the issue-local file from backup and run `check`; do not delete it to force a
  new thread.
- Duplicate stable thread names: identify the canonical thread and repair state explicitly before restarting.
- Archived issue awaiting closure: keep its directory under `archive/`; permanent deletion remains blocked until
  `can-delete` succeeds.

No real Discord call is required by the test suite. Live activation still requires a server, parent channel,
enabled issue configuration, bot token and permissions, and should be performed only with authorization.
