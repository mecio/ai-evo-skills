---
name: acme-cmd-breakdown-github-issue
description: Decide with the developer whether to split an issue and prepare independent sub-issues without changing GitHub.
metadata:
  ai-evo-kind: command
  ai-evo-version: "1.0"
  ai-evo-recipe-only: false
---

# Break down a GitHub issue

## Purpose

Decide with the developer whether to split an issue into independent sub-issues or stacked layers, without changing GitHub.

## Interface

```yaml ai-evo-interface
output-schema: references/output.schema.json
execution-policy:
  workspace: read-only
  network: disabled
inputs:
  issue_analysis: { required: true, description: "Ready technical analysis of the main issue." }
  allowed_modes: { default: '["single","epic","stacked"]', description: "JSON array of modes allowed by the coordinator." }
  developer_instructions: { default: "", description: "Developer's selected breakdown, if any; compare it with the analysis." }
```

## Procedure

Receive the ready technical analysis. Interpret `allowed_modes` as a nonempty JSON array and choose only among its declared modes. If the necessary mode is excluded, stop instead of artificially degrading the plan. Evaluate cohesion, dependencies, change boundaries, verifiability, and delivery value. Return `mode: single` for unitary work. Suggest `stacked` when work is sequential in the same component and has no independent delivery value: `items` must contain at least two layers `L0`, `L1`, …, with objective, scope, criteria, and planned tests in each `body`, dependencies on earlier layers, and `existing_branch` when known; keep `remote_authorized` false. Suggest `epic` only when items have independent delivery value, ownership, or schedules; propose self-contained sub-issues in that case. Discuss one decision at a time and obtain approval of the list and order. For an epic, ask separately for remote authorization. Do not create issues or apply labels.
If `developer_instructions` selects a breakdown, validate every item against the analysis and use that selection when valid. If it adds work outside the analysis, stop and identify the conflicting item; do not silently change the scope or revert to `single`. An already approved valid breakdown does not need the same choice asked again.

## Expected output

An approved JSON plan with mode `single`, `epic`, or `stacked`, matching `references/output.schema.json` exactly.

## Constraints

Do not create issues or apply labels during design. Do not return a mode excluded by `allowed_modes`.

Use a read-only tool for local file reads, preferably the executor's native reader. Do not use in-place modification options, including `sed -i`, `perl -i`, or equivalents: even during a read-only phase, these write to files and may require authorization, especially when a path resolves through a symlink outside the authorized worktree.

## Success criteria

The approved breakdown distinguishes plan approval from remote authorization.

## Examples

```text
$acme-cmd-breakdown-github-issue
```
