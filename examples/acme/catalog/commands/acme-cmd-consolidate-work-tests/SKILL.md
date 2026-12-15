---
name: acme-cmd-consolidate-work-tests
description: Complete and run tests for one implemented work item without creating commits.
metadata:
  ai-evo-kind: command
  ai-evo-version: "1.0"
  ai-evo-recipe-only: false
---

# Consolidate work-item tests

## Purpose

Complete and run tests for one implemented work item without creating commits.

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

Receive the specification, pre-implementation coverage report, and implementation report. Update or add only tests, fixtures, and support needed to demonstrate acceptance criteria and corrected regressions. For paths crossing a driver, identifier, or model, keep or introduce JsonDb with JSON fixtures when it supports the query, so the real flow is covered. Use stubs or mocks only for a documented SQL or boundary limitation. Run the suites required by directives and the work item, including pre-implementation tests. Report files, commands, results, criteria covered, and limits. Do not change application code, create commits, or publish Git.

## Expected output

A report of test files, executed commands, results, covered criteria, and limits.

## Constraints

Change only tests, fixtures, and supporting test code; do not create commits.

## Success criteria

Pre-implementation and consolidation tests are run, with any failures documented.

## Examples

```text
$acme-cmd-consolidate-work-tests
```

### Validated completion

For current-AI execution, finalize the resolved plan and native output with
`runtime command finalize --plan plan.json --input native.stdout --artifacts-dir result-01`.
Return stdout only on exit 0; exit 3 is a pause. Preserve artifacts and never repeat
effects merely to correct formatting. Delegated execution finalizes automatically.
