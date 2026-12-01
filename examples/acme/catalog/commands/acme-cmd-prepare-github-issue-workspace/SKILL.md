---
name: acme-cmd-prepare-github-issue-workspace
description: Prepare and record the current checkout or an isolated worktree for an issue workflow attempt.
metadata:
  ai-evo-kind: command
  ai-evo-version: "1.0"
  ai-evo-recipe-only: false
---

# Prepare an issue workspace

## Purpose

Assign a persistent working directory to the entire issue attempt before implementation.

## Interface

```yaml ai-evo-interface
output-schema: references/output.schema.json
execution-policy:
  workspace: read-write
  network: disabled
  capabilities: [acme.issue-workspace-prepare]
  deny-capabilities: [git.remote-write, github.remote-write]
inputs:
  issue: { required: true, description: "Issue number." }
  base_branch: { required: true, description: "Local trunk where work starts." }
  workspace_mode: { required: true, description: "current or isolated." }
  worklog_session_name: { required: true, description: "Canonical session identifying the attempt." }
```

## Procedure

From the coordinator checkout root, run `acme.issue-workspace-prepare` with one JSON object containing `issue`, `base_branch`, `workspace_mode`, and `worklog_session_name`. Return its JSON unchanged.

With `current`, the assigned directory is the current checkout. With `isolated`, the helper idempotently creates or recovers `.sub-worktrees/issues/issue-<n>/attempt-<nn>` detached from the local trunk OID. It links only AI Evo resources available in the coordinator (`.ai-evo`, project, worklog, and skill directories). Project-specific capabilities remain responsible for application dependencies, runtimes, and tooling.

## Expected output

A schema-valid assignment including the absolute `working_directory` for later steps.

## Constraints

Do not create a functional branch, commit, or write remotely.

## Success criteria

The assigned directory is a valid Git root and contains only managed links to AI Evo resources.

## Examples

```text
$acme-cmd-prepare-github-issue-workspace issue="12637" base_branch="master" workspace_mode="isolated" worklog_session_name="issue-12637/attempt-01/04-implement-attempt-01"
```
