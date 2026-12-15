---
name: acme-cmd-verify-work-item
description: Run checks for an implemented work item and decide if it is ready for review without commits or remote changes.
metadata:
  ai-evo-kind: command
  ai-evo-version: "1.0"
  ai-evo-recipe-only: false
---

# Verify a work item

## Purpose

Run the planned checks for an implemented work item and decide if it is ready for review without creating commits or remote changes.

## Interface

```yaml ai-evo-interface
execution-policy:
  workspace: read-write
  network: auto
input-schema: references/input.schema.json
output-schema: references/output.schema.json
output-template: references/output.tpl.json
output-markdown: references/output.md.tpl
execution: references/execution.json
```

## Procedure

Read the specification, implementation report, and consolidation report, then run all and only the checks in its `test_plan`. Use the Acme commands for Feature, Unit, or legacy tests when applicable, plus lint or build required by directives. Compare results with acceptance criteria and return `ready-for-review`, `correction-required`, or `user-decision-required`, with commands, results, covered criteria, and limits. Do not change code, create commits, or publish Git.

## Expected output

A `ready-for-review`, `correction-required`, or `user-decision-required` report with commands, results, and covered criteria.

## Constraints

Do not change code, create commits, or publish Git.

## Success criteria

All checks in `test_plan` are run and compared with acceptance criteria.

## Examples

```text
$acme-cmd-verify-work-item
```

### Validated completion

For current-AI execution, finalize the resolved plan and native output with
`runtime command finalize --plan plan.json --input native.stdout --artifacts-dir result-01`.
Return stdout only on exit 0; exit 3 is a pause. Preserve artifacts and never repeat
effects merely to correct formatting. Delegated execution finalizes automatically.
