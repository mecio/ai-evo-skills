---
name: acme-cmd-prepare-git-recipe-branch
description: Safely recover and update a remote branch already recorded by a recipe, including stacked branches.
metadata:
  ai-evo-kind: command
  ai-evo-version: "1.0"
  ai-evo-recipe-only: false
---

# Prepare a recipe branch

## Purpose

Realign a worktree with a branch already recorded by a recipe before resuming steps on another computer.

## Interface

```yaml ai-evo-interface
output-schema: references/output.schema.json
execution-policy:
  workspace: read-write
  network: enabled
  capabilities: [acme.git-prepare-recipe-branch]
  deny-capabilities: [git.remote-write, github.remote-write]
inputs:
  issue: { required: true, description: "Issue number whose latest attempt contains a publish_branch checkpoint." }
  worklog_session: { default: "", description: "Worklog session to use instead of the latest attempt." }
  branch: { default: "", description: "Optional check: when set, must match the published branch in the worklog." }
```

## Procedure

1. Read successful `publish_branch` checkpoints from the latest attempt in the issue worklog. If present, `worklog_session` limits the read to that session. An explicit `branch` is only a check and must match the recorded stack tip.
2. From the application root, run `.ai-evo-prj/scripts/acme-git-recipe-branch prepare '<JSON>'` with one quoted JSON data argument containing `issue`, `worklog_session`, and `branch`. The helper requires a clean worktree, reads `stack_remote` from configuration, refreshes remote refs, and verifies each published OID.
3. If trunk advanced after publication of the first layer, accept the chain explicitly, return `rebase_required: true` with trunk, OIDs, and merge base, and still check out the branch. Do not automatically rebase. A nonlinear chain is blocking only between layers or with an unrelated parent. If the stack is already tracked, run `gh stack checkout <branch>`. Otherwise verify that every remote ref contains its `remote_oid`, rebuild the trunk-to-layer chain from `parent_branch`, create only missing tracking branches, and use `gh stack init --base <trunk> <layer...>` to adopt them. If no publication checkpoint exists, use `gh stack checkout` for a stack already published through PRs.
4. Check the matching upstream on the configured remote and run only `git pull --ff-only`. Return the helper JSON unchanged. On the first error retain diagnostics and do not try alternative checkouts, merges, rebases, `gh stack sync`, pushes, or worklog changes.

## Expected output

JSON matching [references/output.schema.json](references/output.schema.json) with branch, remote, upstream, action, updated OID, `rebase_required`, `trunk`, `trunk_oid`, and `layer_base_oid`.

## Constraints

- The worklog is authoritative. Do not search branches by naming convention or infer them from `HEAD`.
- Require a clean worktree. Do not create commits, alternative branches, pull requests, or remote writes.
- Do not run `gh stack sync`; it may rebase and push the stack.

## Success criteria

`HEAD` matches the recorded branch, which tracks the matching remote ref and is safely updated by fast-forward.

## Examples

```text
$acme-cmd-prepare-git-recipe-branch issue="123"
$acme-cmd-prepare-git-recipe-branch issue="123" branch="feature/0.0_#123_example/00_work_item"
```
