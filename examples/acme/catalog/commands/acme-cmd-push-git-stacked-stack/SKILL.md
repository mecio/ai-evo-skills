---
name: acme-cmd-push-git-stacked-stack
description: Publish branches of a verified local stack with gh stack push without creating or updating pull requests.
metadata:
  ai-evo-kind: command
  ai-evo-version: "1.0"
  ai-evo-recipe-only: false
---

# Publish a Git stack

## Purpose

Publish branches of a verified local stack with `gh stack push` without creating or updating pull requests.

## Interface

```yaml ai-evo-interface
execution-policy:
  workspace: read-write
  network: enabled
  capabilities: [git.remote-write]
  deny-capabilities: [github.remote-write]
inputs:
  verification_report: { required: true, description: "`verified` report from recipe 05 or `accepted` report from recipe 06 for the stack to publish." }
  publication_authorized: { required: true, description: "Must be literally true; confirms the developer-requested remote push." }
```

## Procedure

Accept `publication_authorized` only when it is literally `true`; otherwise stop without remote operations. Check that `verification_report` attests `verified` or `accepted`, the worktree is clean, and the current branch belongs to the verified stack. Before `gh stack push`, display the directive-required table with remote, stack branches, command, effect, and possible recovery, then await explicit confirmation for this push alone. Run only `gh stack push`; do not run `gh stack submit`, `gh pr`, `git push`, `sync`, `rebase`, or other remote commands. Report published branches. The next command configures upstreams. If the push fails, retain diagnostics without automatic retry or claiming PRs exist.

## Expected output

A report of published branches, or diagnostics for a failed push.

## Constraints

Use only `gh stack push` to publish. Do not create PRs, configure upstreams, or retry automatically.

## Success criteria

The verified stack is published without claiming nonexistent PRs.

## Examples

```text
$acme-cmd-push-git-stacked-stack
```
