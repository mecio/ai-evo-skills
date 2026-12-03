# Discord issue activity publisher

[Back to the README](../README.md)

The Discord publisher is a process separate from recipe execution. When globally enabled, it creates or recovers
one Discord thread for each active issue, publishes confirmed activity records in sequence and stores delivery
state beside that issue. Discord downtime never changes a recipe transition or an activity event.

The publisher uses the Discord REST API directly. The client is an injected interface, so the complete state
machine can be tested offline with a fake client. The optional configuration encryption commands use
`cryptography`.

## Private layout

Resolve the work root through the checkout's `.ai-evo` marker; do not copy a workstation-specific absolute path
into configuration. The supported layout is:

```text
.ai-evo-work/
├── integrations/
│   ├── connectors/
│   │   ├── github/config.json
│   │   └── discord/
│   │       ├── accounts.json
│   │       ├── secrets.json
│   │       ├── config.json
│   │       ├── secrets.json.enc
│   │       ├── config.json.enc
│   │       └── .activity-control.lock
│   └── sessions/claude/<session-id>.json
├── issue-42/
│   ├── activity/
│   │   ├── events.jsonl
│   │   └── current.json
│   └── discord/
│       └── state.json
└── archive/
    ├── issue-37/
    ├── generica/
    │   └── issue-38/
    └── release/
        └── 18.19.0/
            └── issue-39/
```

Bot credentials and the destination Forum are configured once for the workspace. Thread identity and delivery
position move with each issue. There is no global issue/thread index that can retain a removed issue.
Keep `integrations/connectors/discord/secrets.json`, `integrations/connectors/discord/config.json`, `integrations/connectors/discord/accounts.json`, `integrations/connectors/github/config.json` and the local `.activity-control.lock` out of Git. If
`.ai-evo-work` is itself a Git repository, ignore those paths in its own `.gitignore`; a rule in the application
repository does not control a symlinked work repository. If either JSON file was tracked earlier, remove it from
the index while retaining the local copy.

## Discord bot token

The project may declare the optional provider in `.ai-evo-prj/setup.yaml`:

```yaml
version: "1.0"
setups:
  - id: discord-publisher
    required: false
```

A global Discord configuration also activates this setup automatically. When starting Discord for the first time,
select the provider explicitly:

```sh
.ai-evo/bin/ai-evo-skills workspace setup --provider discord-publisher
```

On an older worklog, `workspace setup` moves `connectors/` or the global `discord/`
directory into `integrations/connectors/` after confirming the publisher and conversation bridge are stopped.
It also moves `claude-activity/` session bindings into `integrations/sessions/claude/`.

It creates `.ai-evo-work/integrations/connectors/discord` with mode `0700` and a
`.ai-evo-work/integrations/connectors/discord/secrets.json` skeleton with mode `0600`:

```json
{
  "schema_version": 1,
  "bot_token": null
}
```

Obtain the token through the authorized Discord administration process, replace `null` with the JSON string value
using a private editor, and rerun `workspace setup`. Do not put the token in a command-line argument, repository, log or
message. The synchronizer validates the result and repairs both permission modes without printing or overwriting the
secret.

To continue the current analysis without Discord:

```sh
.ai-evo/bin/ai-evo-skills workspace setup --skip discord-publisher
```

The skip applies only to that invocation, writes nothing and is checked again next time. See the generic
[setup synchronization contract](setup-sync.md). The publisher rejects group- or world-readable secret directories
and files, symbolic links, unexpected fields, multiline tokens and malformed JSON. It never includes the token or
the secret-file contents in messages, reports or diagnostics.

Select the destination for all active issues with `.ai-evo-work/integrations/connectors/discord/config.json`:

```json
{
  "schema_version": 1,
  "enabled": true,
  "channel_id": "123456789012345678",
  "activity_muted": false
}
```

`enabled: true` creates one thread per active issue in the selected channel, including issues without activity yet.
Set `enabled: false` to stop creating threads and publishing activity. There is no per-issue `config.json`.
`activity_muted` is optional and defaults to `false`. Use the activity commands below to change it while the
publisher is running; they update the global file atomically.
The publisher reads the GitHub issue title through the authenticated `gh` CLI in the application checkout and
names each thread `Issue #<number> · <issue title> [<instance suffix>]`. The name is normalized and the title is
truncated as needed to stay within Discord's 100-character limit. It generates the eight-character suffix before
the first remote call and stores both the title and suffix in issue state, so the exact name survives restarts and
lets it recover a thread created just before a process crash. A new worklog instance for a reused issue number
receives a different suffix. Existing number-only threads are renamed in place, preserving their Discord id and
message history. The cached title is not refreshed on every publisher pass.

Run the publisher from the application checkout with `gh` authenticated for that repository. Failure to read a
title stops creation or migration for that issue and leaves the other issue feeds independent.

The file must contain `enabled` and a valid Discord snowflake `channel_id` even while disabled. Merely creating an
issue or activity feed never enables publication. The channel ID is separate from `secrets.json`.

## Encrypted copies for Git

Keep the plaintext `secrets.json` and `config.json` ignored by Git. To create committable encrypted copies of both
files, run from the project root:

```sh
.ai-evo/bin/ai-evo-skills work discord config encrypt
```

The command prompts for a password of at least 6 characters. It writes `integrations/connectors/discord/secrets.json.enc` and
`integrations/connectors/discord/config.json.enc` atomically with mode `0600`; it retains the plaintext files for the local publisher.
The files use a random salt with scrypt and authenticated AES-256-GCM encryption. Repeating `encrypt` with the same
password and unchanged JSON leaves existing encrypted files untouched. The `.enc` files may be added to the
`.ai-evo-work` Git repository. Run `encrypt` again after editing the token, channel configuration or global activity
mute before committing updated ciphertext.

To restore both local JSON files from the encrypted copies:

```sh
.ai-evo/bin/ai-evo-skills work discord config decrypt
```

Decryption verifies both files before writing either plaintext file. Existing different plaintext is preserved;
pass `--force` to replace it. Decrypt requires the publisher to be stopped. Encrypt accepts `--force` to replace
encrypted copies when intentionally changing passwords. Neither command prints JSON values or passwords.
On a checkout containing only the `.enc` files, decrypt first and then run `workspace setup` to validate the restored
configuration. Decrypt sets the private directory to `0700` and plaintext files to `0600`. If `workspace setup` already
created a token skeleton before encrypted copies were added, use `decrypt --force` to replace it. With encrypted
copies already present, `workspace setup` points to this section and leaves the plaintext files absent.
The requested non-interactive form is `config encrypt --password 'YOUR-LONG-PASSPHRASE'` (and likewise for
`decrypt`). A password in an argument can appear in shell history and process listings. Use the interactive prompt
or `--password-stdin` when that exposure matters.

The parent may be a guild text, announcement, forum or media channel. Text and announcement parents receive a
public thread; forum and media parents receive a post whose starter message contains the issue title and description,
even before activity events exist. For a Forum, leave required
tags disabled because the publisher does not assign tags. Unsupported channel types fail without changing local
delivery state.

## Local state

`state.json` is publisher-owned and must not be edited. A typical confirmed state is:

```json
{
  "schema_version": 1,
  "issue": 42,
  "issue_title": "Useful issue title",
  "issue_instance_id": "45e0c5f3667a4936b6b18d3accc196fc",
  "thread": {
    "id": "234567890123456789",
    "channel_id": "123456789012345678",
    "name": "Issue #42 · Useful issue title [45e0c5f3]",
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
the condition and never silently creates a replacement. Changing the global `channel_id` after an
association exists is also an explicit recovery error; the publisher does not silently migrate or abandon a thread.

Messages contain only modeled event fields: concise activity, status, session, recording time and the recipe
and command when applicable. Forum and media posts start with the issue title and description, issue number,
repository, a clickable `https://github.com/<owner>/<repository>/issues/<number>` link and milestone.
Activity events are always published in the compact format. Restoring an issue creates a new post with a new
starter message; existing threads retain their original messages.

The publisher reads `issue-metadata.json` from the resolved issue root. Schema version 1 requires `issue`,
`repository` in `owner/name` form and `milestone`; optional `title` and `body` values are preferred when present.
Otherwise the publisher obtains the title and description for the post from GitHub before creating it,
then pins both values in issue-local Discord state. A string milestone is shown as inline code, an explicit `null`
is shown as `none`, and a missing file omits repository, link and milestone for legacy worklogs. Metadata text is
normalized, escaped and bounded with the other fields; it is not part of the delivery key. A direct command note
has an empty `recipe` and a non-empty `command`; its message shows the command without a recipe line. Raw command
output and secrets are not part of the feed. REST sends disable all mention parsing.

An activity event may carry one validated canonical GitHub `pull_request_url`. The publisher renders it as a
clickable `Pull request:` line. The PR submit command records one `completed` note with a stable logical note id
after each newly created PR has been reread and verified; updating an already existing PR does not claim a new
publication. The activity event remains local and the normal publisher process performs Discord delivery.

The event section (and the first line of every compact message) uses a colored circle for a command or step and a
colored square for a recipe start or end:
🔵/🟦 `started`, 🟡/🟨 `progress`, 🟢/🟩 `completed`, 🔴/🟥 `failed`, 🟣/🟪 `waiting` (developer decision needed).
The activity name is bold, while the issue number and status remain plain text.
For example, `🟣 Issue #42 · **approve_change** · waiting` marks a step awaiting a decision. The shape distinguishes
the recipe container from its steps; the color shows its state at a glance.

## Run and diagnose

Check or repair developer-local prerequisites:

```sh
.ai-evo/bin/ai-evo-skills workspace setup
```

Validate local files without contacting Discord:

```sh
.ai-evo/bin/ai-evo-skills work discord check
```

Perform one convergence pass and exit nonzero if any issue fails:

```sh
.ai-evo/bin/ai-evo-skills work discord once
```

For a controlled first pass, select one issue without changing the global channel configuration:

```sh
.ai-evo/bin/ai-evo-skills work discord once --issue 42
```

This option processes only that issue for this invocation. Normal `once` and `run` still process all issues.

For an HTTP 429 response, the REST client reads Discord's `retry_after` response field and `Retry-After` header,
waits for the longest valid duration, then retries the same request automatically. A single request is retried at
most five times so a malformed or persistently limited endpoint cannot loop forever. The issue delivery cursor and
pending marker remain unchanged while waiting; if Discord accepted an uncertain send, normal marker reconciliation
still prevents an immediate duplicate on the next publisher pass.

Start the publisher in the background:

```sh
.ai-evo/bin/ai-evo-skills work discord start --interval 5 --max-backoff 60
.ai-evo/bin/ai-evo-skills work discord status
.ai-evo/bin/ai-evo-skills work discord restart
.ai-evo/bin/ai-evo-skills work discord stop
```

The detached publisher writes its output to `.ai-evo-work/integrations/connectors/discord/runtime/publisher.log`.
`run` remains available for foreground use with an external service manager. It handles `SIGINT` and `SIGTERM`,
holds an exclusive lock on the private Discord configuration directory, and refuses a second publisher for the
same work root. Successful idle polls produce no output; failures are reported on stderr without secrets and use exponential backoff. The event
reader caches unchanged files, and issues with no new event or lifecycle transition make no Discord call.

## Global activity mute

From the project root, use:

```sh
.ai-evo/bin/ai-evo-skills work discord activity mute
.ai-evo/bin/ai-evo-skills work discord activity status
.ai-evo/bin/ai-evo-skills work discord activity unmute
```

Mute affects all issues. Activity notes and automatic recipe events continue to append to the local feed. While
muted, the publisher skips their Discord delivery and does not create new threads for active issues. On unmute it
marks any remaining muted activity as skipped, including events recorded while the publisher was stopped. Only
events recorded afterward are delivered. `state.json` keeps a separate `skipped_activity` cursor for these events;
the confirmed `delivery` cursor still means Discord accepted a message. An uncertain pending delivery may already
have reached Discord before mute; the mute clears its pending retry rather than sending it again.

The commands use a local lock shared with publisher passes, so a toggle takes effect after any pass already in
progress finishes. Archived issues still receive destructive thread reconciliation while activity is muted. Mute
does not alter the issue feed. `enabled: false` is a separate activity-publication switch and does not prevent
deletion of threads whose worklogs are archived.

## Archive, restore and deletion

Directory position is the lifecycle source of truth:

- `.ai-evo-work/issue-42/` is active. When the global publisher is enabled, it has an open, unlocked thread and publishes new events.
- `.ai-evo-work/archive/issue-42/` is archived. It never publishes events and permanently deletes its associated
  Discord thread; the complete activity history remains in the local worklog.
- moving the directory back creates a new Discord thread and resumes publication from the confirmed local cursor.

Archived issue roots may be direct children of `archive/` or grouped under real category directories such as
`archive/generica/` and `archive/release/<version>/`. Discovery is recursive through category directories but stops
at each `issue-N` root, so nested sub-issue worklogs are not mistaken for independent archived roots.

`once` and every `run` pass also reconcile archived worklogs that do not yet have issue-local Discord state. The
publisher lists the configured Forum once, recognizes current AI Evo names with an eight-hex-character instance
suffix and the historical number-only name, and adopts a thread only when exactly one of them matches the archived
issue number. It persists the association before deleting the thread, then records
`thread_lifecycle: deleted`. No match is recorded as `thread_lifecycle: not-created`. Multiple matches are an
explicit recovery error: the publisher leaves every candidate unchanged until an operator identifies the
canonical association. Unrecognized or unrelated Forum threads are never adopted or deleted.

Each new `once` invocation repeats discovery for archived worklogs recorded as `not-created`, so it can recover a
thread that was previously unavailable or used the historical number-only name. A long-running `run` process
remembers a successful scan and repeats it when the set of unresolved archived issues changes, rather than on
every polling interval.

Archiving remains local and succeeds while Discord is unavailable. The publisher retains the last confirmed remote
association and retries deletion later. A Discord `404` confirms that a previously recorded thread is already
absent, making retry after a lost delete response idempotent. The bot requires View Channel, Read Message History,
Send Messages in Threads, Create Public Threads and Manage Threads as applicable to the configured parent.

Before any supported workflow permanently deletes an archived worklog, require:

```sh
.ai-evo/bin/ai-evo-skills work discord can-delete --issue 42
```

The command exits successfully only when no thread was created or `state.json` confirms remote deletion.
When Discord is configured, an archived worklog without `state.json` is unresolved until `once` or `run` performs
the Forum discovery described above. The command rejects that condition, an unresolved thread-creation window and
any thread whose deletion is not confirmed. Core deletion workflows must call the same `can_delete_archived`
predicate. Direct filesystem removal bypasses this guard and is unsupported.

Archive or restore can race a poll. The publisher rechecks that the issue is still active immediately before every
send; once it observes the archived location it performs lifecycle reconciliation only. It never reads archived
activity as a publication backlog.

## Recovery

Use these rules rather than editing `state.json` casually:

- HTTP 429 rate limit: the client waits for Discord's advertised `retry_after` and retries automatically; if the
  bounded retries are exhausted, leave the issue in place and retry later.
- Other network/API failure: leave the issue in place and retry; local events and pending state are intact.
- Permission failure: grant the required Discord permissions, then rerun `once` or leave `run` active.
- Inaccessible recorded thread: restore permission and retry. A confirmed Discord `404` is treated as successful
  deletion; other access errors preserve the association.
- Corrupt cursor or state: restore the issue-local file from backup and run `check`; do not delete it to force a
  new thread.
- Duplicate stable thread names: identify the canonical thread and repair state explicitly before restarting.
- Archived issue awaiting thread deletion: keep its directory under `archive/`; worklog deletion remains blocked until
  `can-delete` succeeds.

No real Discord call is required by the test suite. Live activation still requires a server, parent channel,
enabled global configuration, bot token and permissions. The first `once` pass can create a thread for every
active issue, so review the active issue count before starting it.
