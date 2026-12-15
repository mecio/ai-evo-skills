---
name: acme-cmd-republish-rebased-git-stack
description: Record in the worklog a stack republication already performed after rebase.
metadata: { ai-evo-kind: command, ai-evo-version: "1.0", ai-evo-recipe-only: false }
---

# Record stack republication

## Purpose

Preserve a new immutable `publish_branch` checkpoint after verified manual rebase and push.

## Interface

```yaml ai-evo-interface
execution-policy:
  workspace: read-write
  network: enabled
  capabilities:
  - acme.git-record-republication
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

Run `.ai-evo-prj/scripts/acme-republish-rebased-git-stack republish '<JSON>'` with `issue` and `publication_authorized: true`. The command requires a clean worktree, refreshes remote refs, and requires every local branch to match its upstream. It verifies chain linearity and equality of the `git patch-id --stable` sequence between previously published and rebased commits. It does not push.

If a conflicted rebase was already manually resolved and published, `allow_resolved_conflicts: true` permits differing patch IDs only when commit count, order, and messages are unchanged. The checkpoint records `patch_ids_equivalent: false`, changed-patch commits, and the complete `git range-diff` output.

Only after all checks, record a new session for each affected layer at the first free `04r-republish-attempt-<nn>` with a `publish_branch` checkpoint. Preserve `previous_remote_oid`, `previous_base_oid`, and `patch_ids_equivalent` without touching original checkpoints. Record only layers whose OID was rewritten.

## Expected output

JSON with republished layers and new remote OIDs.

## Constraints

Do not run `gh stack push`, `gh stack sync`, rebase, merge, or push. Without the explicit flag, or when sequence, messages, upstreams, or linearity differ, do not write checkpoints.

## Success criteria

`published_layers()` selects the new checkpoints and a later `prepare` recognizes the linear stack.

## Examples

```text
$acme-cmd-republish-rebased-git-stack issue="12603" publication_authorized="true"
$acme-cmd-republish-rebased-git-stack issue="12603" publication_authorized="true" allow_resolved_conflicts="true"
```

### Validated completion

For current-AI execution, finalize the resolved plan and native output with
`runtime command finalize --plan plan.json --input native.stdout --artifacts-dir result-01`.
Return stdout only on exit 0; exit 3 is a pause. Preserve artifacts and never repeat
effects merely to correct formatting. Delegated execution finalizes automatically.
