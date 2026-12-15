---
name: acme-cmd-recover-interrupted-implementation
description: Reconcile an interrupted implementation against its recorded checkpoint before resuming work.
metadata:
  ai-evo-kind: command
  ai-evo-version: "1.0"
  ai-evo-recipe-only: false
---

# Recover an interrupted implementation

## Purpose

Establish which implementation steps completed before an interruption and resume only the remaining work.

## Interface

```yaml ai-evo-interface
execution-policy:
  workspace: read-write
  network: disabled
  deny-capabilities:
  - git.remote-write
  - github.remote-write
input-schema: references/input.schema.json
output-schema: references/output.schema.json
output-template: references/output.tpl.json
output-markdown: references/output.md.tpl
execution: references/execution.json
```

## Procedure

1. Verify that the session belongs to the issue and that the assigned worktree is the current checkout. Read the supervisor assignment, recipe journal, implementation checkpoint, and current Git status. Stop if any record is missing or inconsistent.
2. Compare completed steps with their recorded outputs. Check for any remote effects before acting; this command must not publish or repeat a remote effect.
3. Resume through the recipe runtime from the verified checkpoint. Run only the next ready step, keeping its complete output and the existing session identity. If the runtime cannot prove a safe next step, report the discrepancy and request a decision.
4. Report the verified completed prefix, remaining work, Git state, and any action taken.

## Expected output

A recovery report that identifies the verified checkpoint and either the resumed step or the reason work remains paused.

## Constraints

- Do not create a new workflow attempt or rewrite completed journal entries.
- Do not prepare a branch, push, create a PR, or infer missing checkpoint data.

## Success criteria

The next step follows the existing journal and verified checkpoint without repeating completed work.

## Examples

```text
$acme-cmd-recover-interrupted-implementation issue="42" worklog_session_name="issue-42/attempt-01/04-implement-attempt-01"
```

### Validated completion

For current-AI execution, finalize the resolved plan and native output with
`runtime command finalize --plan plan.json --input native.stdout --artifacts-dir result-01`.
Return stdout only on exit 0; exit 3 is a pause. Preserve artifacts and never repeat
effects merely to correct formatting. Delegated execution finalizes automatically.
