---
name: acme-cmd-squash-git-stack-preview
description: Create a temporary local branch with one commit and the final tree of an Acme stack or branch.
metadata:
  ai-evo-kind: command
  ai-evo-version: "1.0"
  ai-evo-recipe-only: false
---

# Local squash preview of a Git stack

## Purpose

Create a temporary local view without checkout for quickly reviewing a branch or stack result against the configured trunk.

## Interface

```yaml ai-evo-interface
output-schema: references/output.schema.json
execution-policy:
  workspace: read-write
  network: disabled
  capabilities: [acme.git-squash-stack-preview]
  deny-capabilities: [git.remote-write, github.remote-write]
inputs:
  issue: { required: true, description: "Issue number associated with the branch or stack." }
  working_directory: { default: "", description: "Git root; empty uses the worktree recorded in the issue worklog." }
  branch: { default: "", description: "Source local branch; empty uses the latest tip recorded by workflow or worklog." }
  preview_branch: { default: "", description: "Temporary local branch; empty uses tmp/<issue>-squash." }
  replace_existing: { default: "false", description: "true replaces the branch only when it is already a preview of the same issue." }
```

## Procedure

1. From the coordinator checkout run `.ai-evo-prj/scripts/acme-squash-git-stack-preview create '<JSON>'` with all inputs as one quoted JSON object. Return its JSON unchanged.
2. If `working_directory` is empty, the helper uses the worktree recorded for the issue's latest attempt; otherwise it must identify exactly one Git root. If `branch` is empty, read the latest branch from the worklog rather than inferring it from a name or current branch.
3. The helper reads `stack_remote` and context trunk from `skills/config/acme-git-branches.yaml`. Without writing, it checks clean worktree, local source branch, merge base, and `preview_branch` availability. `replace_existing=true` is permitted only when the existing commit's first paragraph matches that of this issue's preview and the branch has no upstream.
4. Use `git commit-tree` to create one commit with the source tip tree and merge base as parent, then create the local branch without checkout. Verify identical tree, one commit above base, shortstat, no upstream, and unchanged current branch, `HEAD`, index, and worktree. On error after creation, delete the new branch or atomically restore its previous OID.

## Expected output

JSON matching [references/output.schema.json](references/output.schema.json) with preview coordinates, statistics, suggested review commands, and a local cleanup command.

## Constraints

- Do not check out, rebase, amend, reset, push, run `gh stack`, or perform remote Git/GitHub operations.
- Do not change stack branches, worklogs, upstreams, index, or worktree content.
- The commit has no `Co-Authored-By` lines; the preview branch gets no upstream.
- Never overwrite an existing preview branch without `replace_existing=true` and message verification.

## Success criteria

The temporary branch has exactly one commit above the merge base and the source tree, and the returned cleanup command can delete it without having changed the current checkout.

## Examples

```text
$acme-cmd-squash-git-stack-preview issue="12822"
$acme-cmd-squash-git-stack-preview issue="12822" branch="feature/.../01_layer" preview_branch="tmp/12822-l1-squash"
```
