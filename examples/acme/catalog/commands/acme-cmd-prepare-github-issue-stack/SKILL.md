---
name: acme-cmd-prepare-github-issue-stack
description: Convert a ready technical plan into an ordered local stacked Git layer manifest without creating branches or changing code.
metadata:
  ai-evo-kind: command
  ai-evo-version: "1.0"
  ai-evo-recipe-only: false
---

# Prepare a GitHub issue stack

## Purpose

Convert a ready technical plan into an ordered local stacked Git layer manifest without creating branches or changing code.

## Interface

```yaml ai-evo-interface
output-schema: references/output.schema.json
execution-policy:
  workspace: read-only
  network: disabled
  capabilities: [acme.git-stack-plan]
inputs:
  technical_plan: { required: true, description: "Ready technical plan with work items in dependency order." }
  issue_number: { required: true, description: "GitHub issue number associated with the stack." }
  issue_title: { required: true, description: "Issue title used for branch names." }
  base_branch: { required: true, description: "Stack base branch specified by the developer." }
```

## Procedure

Receive a `ready` technical plan, issue number and title, and base branch. Verify that work items follow dependency order, then use `.ai-evo-prj/scripts/acme-git-stack-plan plan` with the worktree context to produce deterministic branch names and parents. Map each work item to one entry with `base_branch`, `parent_branch`, `branch`, and `sequence`. Do not create branches, commits, pushes, or PRs.

Return only schema-valid JSON. If the plan is not `ready`, dependencies form a cycle, or a work item cannot be mapped to a layer, fail without inventing Git coordinates.

## Expected output

An ordered JSON manifest with `base_branch`, `parent_branch`, `branch`, and `sequence` for each work item, matching `references/output.schema.json` exactly.

## Constraints

Do not create branches, commits, pushes, or PRs or invent Git coordinates.

## Success criteria

Every work item in the ready plan has exactly one layer with consistent dependencies.

## Examples

```text
$acme-cmd-prepare-github-issue-stack
```
