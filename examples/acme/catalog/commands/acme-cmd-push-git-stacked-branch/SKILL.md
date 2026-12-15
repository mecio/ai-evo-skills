---
name: acme-cmd-push-git-stacked-branch
description: Publish and link a newly implemented stacked branch to the remote without creating pull requests.
metadata:
  ai-evo-kind: command
  ai-evo-version: "1.0"
  ai-evo-recipe-only: false
---

# Immediately publish a stacked branch

## Purpose

Preserve the first committed state of one layer remotely so work can resume from another worktree without relying solely on local metadata or the worklog.

## Interface

```yaml ai-evo-interface
output-schema: references/output.schema.json
execution-policy:
  workspace: read-write
  network: enabled
  capabilities:
  - git.remote-write
  deny-capabilities:
  - github.remote-write
input-schema: references/input.schema.json
output-template: references/output.tpl.json
output-markdown: references/output.md.tpl
execution: references/execution.json
```

## Procedure

1. Verify that `implementation_report` succeeded, identifies one local `branch`, and contains at least one commit. From a clean worktree, verify that `HEAD` is that branch and its OID matches the last reported commit.
2. From the Git root run `.ai-evo-prj/scripts/acme-git-local push-branch '<JSON>'` with only `implementation_report`. The helper resolves `stack_remote` from `.ai-evo-prj/skills/config/acme-git-branches.yaml`; do not infer remote from the current branch. Verify the remote exists and the report's parent is locally available.
3. The helper performs one non-forced publication of the current branch to the matching remote ref and sets its upstream. Do not run additional Git or `gh` commands.
4. Before push, record `parent_oid` as the merge base of branch and direct parent, and `base_oid` as the merge base of branch and declared trunk. For the first layer these are equal even if trunk advanced after branch creation. Reject histories with no common ancestor. Read the remote ref and verify its OID against `HEAD`; on mismatch report the error without retry. Return branch, `parent_branch`, `base_branch`, `sequence`, remote, local and remote OIDs, `parent_oid`, `base_oid`, and configured upstream. `base_branch` and `sequence` describe the layer position already in the implementation report; a single layer has `sequence: 0`.

## Expected output

A report of the published branch, remote, verified OIDs, and local upstream. It is evidence that the worktree can be recovered.

## Constraints

- Only after a successful implementation with at least one commit.
- Publish one branch per invocation and do not create or update pull requests.
- Do not change names, parents, stack metadata, or other remote branches.
- If push fails, retain diagnostics and do not retry automatically.

## Success criteria

The newly implemented local branch has a matching ref with the same OID on the configured remote and tracks it as upstream.

## Examples

```text
$acme-cmd-push-git-stacked-branch implementation_report="<successful implementation>"
```

### Validated completion

For current-AI execution, finalize the resolved plan and native output with
`runtime command finalize --plan plan.json --input native.stdout --artifacts-dir result-01`.
Return stdout only on exit 0; exit 3 is a pause. Preserve artifacts and never repeat
effects merely to correct formatting. Delegated execution finalizes automatically.
