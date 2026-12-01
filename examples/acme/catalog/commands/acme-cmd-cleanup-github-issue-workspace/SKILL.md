---
name: acme-cmd-cleanup-github-issue-workspace
description: Explicitly remove an isolated issue worktree after checking its local state.
metadata:
  ai-evo-kind: command
  ai-evo-version: "1.0"
  ai-evo-recipe-only: false
---

# Clean up an issue workspace

## Purpose

Remove the isolated worktree recorded for a completed attempt while retaining its branch and worklog.

## Interface

```yaml ai-evo-interface
output-schema: references/output.schema.json
execution-policy:
  workspace: read-write
  network: disabled
  capabilities: [acme.issue-workspace-cleanup]
  deny-capabilities: [git.remote-write, github.remote-write]
inputs:
  issue: { required: true, description: "Issue number." }
  worklog_session_name: { required: true, description: "Canonical session of the attempt to clean up." }
```

## Procedure

From the coordinator checkout, run the capability with `issue` and the `worklog_session_name` of completed recipe 08. The helper checks the final checkpoint, accepts only the recorded deterministic path, requires a clean worktree, and removes it with `git worktree remove`.

## Expected output

A manifest with `status: cleaned` and a UTC cleanup timestamp.

## Constraints

Do not delete the local branch, worklog, or remote references. Do not force removal of local changes.

## Success criteria

The worktree is removed and the manifest retains its historical assignment.

## Examples

```text
$acme-cmd-cleanup-github-issue-workspace issue="12637" worklog_session_name="issue-12637/attempt-01/08-close-attempt-01"
```
