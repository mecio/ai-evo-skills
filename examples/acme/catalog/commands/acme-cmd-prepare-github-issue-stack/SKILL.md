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
  capabilities:
  - acme.git-stack-plan
input-schema: references/input.schema.json
output-template: references/output.tpl.json
output-markdown: references/output.md.tpl
execution: references/execution.json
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

### Validated completion

For current-AI execution, finalize the resolved plan and native output with
`runtime command finalize --plan plan.json --input native.stdout --artifacts-dir result-01`.
Return stdout only on exit 0; exit 3 is a pause. Preserve artifacts and never repeat
effects merely to correct formatting. Delegated execution finalizes automatically.
