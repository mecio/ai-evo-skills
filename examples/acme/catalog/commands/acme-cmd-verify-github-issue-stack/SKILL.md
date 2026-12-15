---
name: acme-cmd-verify-github-issue-stack
description: Verify a local stack against its specification, technical plan, and available evidence without writing.
metadata:
  ai-evo-kind: command
  ai-evo-version: "1.0"
  ai-evo-recipe-only: false
---

# Final verification of a GitHub issue

## Purpose

Verify a local stack against its specification, technical plan, and available evidence without writing.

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

Compare the specification, technical plan, local commits, and diff from the base branch. Verify that every work item has test evidence and every requirement has coverage. Return `accepted`, `correction-required`, or `user-decision-required` with specific evidence and remaining limits. Do not change code, Git, or remote services. Do not repeat documented tests when code is unchanged.

`issue_analysis`, `technical_plan`, and `base_branch` are required; `verification_evidence` is optional.

## Expected output

An `accepted`, `correction-required`, or `user-decision-required` report with evidence and limits.

## Constraints

Do not change code, Git, or remote services or repeat documented tests on unchanged code.

## Success criteria

The report links requirements and work items to commits, diffs, and evidence, identifying every gap.

## Examples

```text
$acme-cmd-verify-github-issue-stack
```

### Validated completion

For current-AI execution, finalize the resolved plan and native output with
`runtime command finalize --plan plan.json --input native.stdout --artifacts-dir result-01`.
Return stdout only on exit 0; exit 3 is a pause. Preserve artifacts and never repeat
effects merely to correct formatting. Delegated execution finalizes automatically.
