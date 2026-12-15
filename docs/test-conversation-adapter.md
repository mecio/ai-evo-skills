# Local conversation output adapter

The `test` adapter captures structured workflow output locally. It implements the
same `ConversationSink.send(OutboundMessage)` port as Discord, without a network
client, credentials, native model or automatic human approvals. It is an outbound
transport: it does not emulate incoming Discord chat, execute a workflow itself or
answer questions. Run the workflow separately and send its actual presentation.

From an initialized application checkout:

```sh
.ai-evo/bin/ai-evo-skills work conversations start --adapter test
.ai-evo/bin/ai-evo-skills work conversations status --adapter test
.ai-evo/bin/ai-evo-skills work conversations emit --adapter test < result.json
.ai-evo/bin/ai-evo-skills work conversations restart --adapter test
.ai-evo/bin/ai-evo-skills work conversations stop --adapter test
```

For foreground use, replace `start` with `run`; Ctrl-C or SIGTERM drains queued
output and exits. `stop` is for the detached process. Default adapter selection
remains Discord. All lifecycle operations with `--adapter test` use distinct
`conversations/runtime/test.*` files and never stop the Discord process.

`emit` reads a single `OutboundMessage` JSON object from standard input:

```json
{
  "schema_version": 1,
  "channel": {"adapter": "test", "conversation_id": "issue-42"},
  "kind": "workflow_result",
  "text": "## Result\n\n- Local merge completed.",
  "correlation_id": "merge-attempt-1",
  "idempotency_key": "merge-result-1",
  "links": [],
  "actions": []
}
```

Kinds and envelope fields follow `conversation_models.OutboundMessage`. Input
requests retain their structured `actions` (label and command); the collector only
renders them, never executes them. The text should be the Markdown presentation
produced by the workflow/core, rather than a JSON dump.

Under `.ai-evo-work/conversations/test/`:

- `outbox/`: validated, ordered pending envelopes, retained while stopped.
- `received/<message-id>.json`: exact normalized outbound envelope.
- `received/<message-id>.md`: readable text, links and actions.
- `sequence.json` and `delivery.lock`: local transport bookkeeping.

The returned message ID is derived from channel and idempotency key. Identical
replays reuse one receipt; different content with the same identity is rejected.
JSON delivery is durable before Markdown rendering; replay repairs missing Markdown.
Graceful stop drains messages already queued; messages added after the final drain
remain pending for the next start. Invalid files or delivery errors stop the collector
and remain visible in `conversations/runtime/test.log`; they are not silently skipped.

This adapter does not block the network for an independently launched workflow.
Use the catalog's offline scenario runner when network isolation is required.
The permanent `output-adapter` scenario in specs-enabu starts the actual detached
collector, executes the local merge recipe, sends its actual presentation, verifies
both output files, restarts and checks deduplication before stopping.
