---
name: acme-cmd-design-work-test-coverage
description: Design missing test coverage for one work item without modifying files.
metadata:
  ai-evo-kind: command
  ai-evo-version: "1.0"
  ai-evo-recipe-only: false
---

# Design test coverage

## Purpose

Design missing test coverage for one work item without modifying files.

## Interface

```yaml ai-evo-interface
execution-policy:
  workspace: read-only
  network: auto
input-schema: references/input.schema.json
output-schema: references/output.schema.json
output-template: references/output.tpl.json
output-markdown: references/output.md.tpl
execution: references/execution.json
```

## Procedure

Read the work item, quality directives, existing tests, and affected code. Identify uncovered behavior and design only the tests needed before the change: suites, files, fixtures, baselines, positive and negative cases, and regressions. For each case crossing a driver, identifier, or model, check whether JsonDb supports the real query. If it does, plan JSON fixtures and real components instead of stubs or mocks. Otherwise state the limit and the single boundary to isolate. If current coverage is sufficient, explain with evidence. Return an actionable coverage plan. Do not modify code, tests, Git, or remote services.

## Expected output

A plan with needed suites, files, fixtures, baselines, and test cases, or evidence that coverage is already sufficient.

## Constraints

Do not modify code, tests, Git, or remote services.

## Success criteria

The plan ties missing tests to work-item behavior without duplicating existing coverage.

## Examples

```text
$acme-cmd-design-work-test-coverage
```

### Validated completion

For current-AI execution, finalize the resolved plan and native output with
`runtime command finalize --plan plan.json --input native.stdout --artifacts-dir result-01`.
Return stdout only on exit 0; exit 3 is a pause. Preserve artifacts and never repeat
effects merely to correct formatting. Delegated execution finalizes automatically.
