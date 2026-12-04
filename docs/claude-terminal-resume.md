# Resume a recipe from Claude in the terminal

Use this procedure when a recipe started from a Discord conversation pauses for a question, error or context guard and you want to continue from Claude Code in a terminal or JetBrains. Resume the recipe through its catalog and worklog. Do not edit `events.jsonl`, `current.json`, the recipe journal or `conversations/control.json` by hand.

## 1. Check shared state

From the application worktree containing `.ai-evo` and pointing to the same `.ai-evo-work`, check the conversation, workflow and delegation:

```sh
.ai-evo/bin/ai-evo-skills work conversations status --adapter discord
.ai-evo/bin/ai-evo-skills work autopilot status --issue 12905
```

`conversations status` describes the Discord turn and its owner; `autopilot status` describes delegation for the current attempt. Neither command proves that a Claude process is still alive. For workflow state, use the activity notes shown by `!status` or read the local worklog. A `started` event without an outcome marks a recorded open step, not proof of a running process.

Discord retains conversation ownership during this resume. Do not use `!take`, `/take` or `work conversations cli --issue`, and do not edit `conversations/control.json`. Claude runs the recipe from the coordinator worktree and writes to the same worklog, while Discord remains the owning channel for answers, approvals and decisions. `autopilot enable` changes delegation only for the current attempt; it does not transfer ownership.

If the attempt does not yet have an autopilot goal, choose one explicitly. For a recipe that may publish a draft PR:

```sh
.ai-evo/bin/ai-evo-skills work autopilot enable \
  --issue 12905 --goal draft-pr --source cli
```

For branch push only, use `--goal branch-only`. If this is a historical record without a goal, use:

```sh
.ai-evo/bin/ai-evo-skills work autopilot migrate-goal \
  --issue 12905 --goal draft-pr
```

The command rejects an attempt that is no longer active or has a conflicting goal. Enabling autopilot records consent; it does not start the recipe.

## 2. Prepare Claude in the correct worktree

Install the hooks once in each worktree where Claude runs:

```sh
.ai-evo/bin/ai-evo-skills work activity install-claude-hooks
```

Open Claude from the coordinator checkout selected by the conversation. If a context binding exists, verify it before another transition. Verification requires values from the binding and worklog:

```sh
.ai-evo/bin/ai-evo-skills work conversations context verify \
  --repository-root "$PWD" \
  --issue 12905 \
  --worklog-session-name '<session>' \
  --expected-coordinator-root '<coordinator-checkout>' \
  --expected-context-id '<context-id>' \
  --expected-trunk-ref '<trunk-ref>'
```

A `verified` response permits conversation management without changing its owner. An `unbound` or `mismatch` response requires resolving the binding through the owning channel before resuming. Claude's launch directory alone does not select the worktree. Do not bypass an ownership error with a local take.

## 3. Ask Claude to resume the verified prefix

Give Claude an explicit request in the terminal, naming the issue, recipe and reason for the pause. For example:

```text
Resume acme-recipe-04-implement-github-issue for issue 12905 from the existing worklog and journal.
Reread the last verified result. Do not repeat completed steps or invent a new attempt.
Before each transition, use runtime recipe advance. Run only the ready step and retain its full output.
If a context guard or remote effect fails, record a waiting/failed activity note with the reason and stop.
```

Claude must plan the recipe with the current adapter and use `runtime recipe advance` to get the next step. Do not use `runtime command execute` on an unresolved plan or copy an activity token manually from another attempt. If the plan returns `activity.note_context`, the hooks associate the Claude session automatically. Otherwise, run this from Claude's Bash tool:

```sh
.ai-evo/bin/ai-evo-skills work activity bind-claude --context '<note_context>'
```

## 4. Write activity notes during the resume

For notes tied to a step, use the context returned by the plan and a stable logical ID. Notes are local; the Discord publisher delivers them in a separate process:

```sh
.ai-evo/bin/ai-evo-skills work activity note \
  --context '<note_context>' \
  --note-id resume-check \
  --status progress \
  --message 'Resumed from the Claude terminal after verifying the context'
```

Use `waiting` for a required decision, `failed` for an observed problem and `completed` only after verifying the outcome. Keep the same `--note-id` and message when retrying the same observation. Writes are idempotent, and a conflict is reported without changing the worklog. Do not include raw output, secrets or credentials in the message.

After the local write, you may check delivery of the specific event:

```sh
.ai-evo/bin/ai-evo-skills work activity delivery \
  --issue 12905 --event-id '<event-id>' --session '<session>'
```

`confirmed` proves local recording of the Discord ID. `local_only` and `pending_confirmation` do not prove that the message is visible yet. Keep only one publisher active for each shared `.ai-evo-work`:

```sh
.ai-evo/bin/ai-evo-skills work discord start
```

## 5. When to stop and hand off

If Claude encounters an approval request or a decision outside the scope of the recipe, leave a `waiting` note and await the expected answer from the owning channel. Do not bypass the guard by changing the owner, manifests or control files. If the Discord wrapper has died but child processes may still be active, verify the process tree before using the issue-specific recovery command:

```sh
.ai-evo/bin/ai-evo-skills work conversations recover --issue 12905
```

Pass `--process-tree-verified-dead` only after manually verifying that all native child processes have exited. This option does not replace owner or assignment verification.

When the recipe finishes, the catalog must record the `completed` transition and any verified PR. Only after the workflow closes should you run `work autopilot complete --issue 12905`, preventing accidental re-enablement of the attempt.

For the detailed planning and journal contract, see [Recipe runtime](recipe-runtime.md). For hooks, see [Claude human-input activity](claude-permission-activity.md). For delegation guards, see [Issue autopilot](autopilot-core.md).
