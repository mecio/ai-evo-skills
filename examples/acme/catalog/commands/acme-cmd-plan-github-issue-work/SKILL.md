---
name: acme-cmd-plan-github-issue-work
description: Turn approved technical analysis of a GitHub issue into small, verifiable work items without changing code or Git.
metadata:
  ai-evo-kind: command
  ai-evo-version: "1.0"
  ai-evo-recipe-only: false
---

# Technical work plan for a GitHub issue

## Purpose

Turn approved technical analysis of a GitHub issue into small, verifiable work items without changing code or Git.

## Interface

```yaml ai-evo-interface
output-schema: references/output.schema.json
execution-policy:
  workspace: read-only
  network: auto
input-schema: references/input.schema.json
output-template: references/output.tpl.json
output-markdown: references/output.md.tpl
execution: references/execution.json
```

## Procedure

Receive approved technical analysis and the base branch. Read only the necessary code and return JSON matching `references/output.schema.json`.

Each work item needs one responsibility, clear boundaries, explicit dependencies, and a test strategy. If the plan needs more than five items, a product decision, or an unbounded scope, return `user-decision-required` instead of creating an artificial stack. Do not create branches, files, commits, or remote changes.

## Expected output

A ready JSON plan with one to five work items, or `user-decision-required` with blocking questions, matching `references/output.schema.json` exactly.

## Constraints

Do not create branches, files, commits, or remote changes.

## Success criteria

Each item has an explicit responsibility, dependencies, criteria, and tests; open decisions prevent `ready` status.

## Examples

```text
$acme-cmd-plan-github-issue-work
```

### Validated completion

For current-AI execution, finalize the resolved plan and native output with
`runtime command finalize --plan plan.json --input native.stdout --artifacts-dir result-01`.
Return stdout only on exit 0; exit 3 is a pause. Preserve artifacts and never repeat
effects merely to correct formatting. Delegated execution finalizes automatically.
