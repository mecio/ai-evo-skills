---
name: acme-cmd-resume-github-issue-workflow
description: Apply recovery requested by the report and return the next workflow state.
metadata: { ai-evo-kind: command, ai-evo-version: "1.0", ai-evo-recipe-only: false }
---

# Orchestrated workflow resumption

## Purpose

Combine branch checkout and post-rebase republication recording in the resumption recipe.

## Interface

```yaml ai-evo-interface
execution-policy:
  workspace: read-write
  network: enabled
  capabilities:
  - acme.workflow-resume
input-schema: references/input.schema.json
output-schema: references/output.schema.json
output-template: references/output.tpl.json
output-markdown: references/output.md.tpl
execution: references/execution.json
```

## Procedure

The script receives one JSON object `{ "issue": <number|numeric string>, "publication_authorized": <boolean|"true"|"false"> }` and converts both scalar forms before execution. It runs the report first. For `branch-recovery-required`, it recovers the branch with `prepare` and runs the report again. For `stack-republish-required`, it runs `acme-cmd-republish-rebased-git-stack` only with `publication_authorized: true`, then reruns the report. Return the resulting report unchanged.

## Expected output

The report JSON after recovery or recording.

## Constraints

Do not rebase, merge, run `gh stack sync`, or push.

## Success criteria

The developer invokes one bridge recipe and receives the workflow's actual next state.

## Examples

```text
$acme-cmd-resume-github-issue-workflow issue="12603" publication_authorized="true"
```

### Validated completion

For current-AI execution, finalize the resolved plan and native output with
`runtime command finalize --plan plan.json --input native.stdout --artifacts-dir result-01`.
Return stdout only on exit 0; exit 3 is a pause. Preserve artifacts and never repeat
effects merely to correct formatting. Delegated execution finalizes automatically.
