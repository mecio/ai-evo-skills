---
name: acme-cmd-rebase-and-republish-github-stack
description: Orchestrate verified rebase, authorized republication, and 04r stack recording.
metadata: { ai-evo-kind: command, ai-evo-version: "1.0", ai-evo-recipe-only: false }
---

# Rebase and record republication

## Purpose

Give the recipe one conditional operation: preserve the rebase command's simulations and blocks unchanged, or record republication in the worklog only after a verified push, including when only descendants of a corrected intermediate layer are affected.

## Interface

```yaml ai-evo-interface
output-schema: references/output.schema.json
execution-policy:
  workspace: read-write
  network: enabled
  capabilities:
  - acme.git-stack-rebase-and-republish
  - git.remote-write
  deny-capabilities:
  - github.remote-write
input-schema: references/input.schema.json
output-template: references/output.tpl.json
output-markdown: references/output.md.tpl
execution: references/execution.json
```

## Procedure

Run `.ai-evo-prj/scripts/acme-rebase-and-republish-github-stack run '<JSON>'`. It invokes `acme-rebase-git-stack` with the same inputs and returns reports, simulations, conflicts, and blocks unchanged.

Only when `publication_authorized` is true and the authorized rebase ends with `stack-republish-required`, invoke `acme-republish-rebased-git-stack`, then rerun the report and return the new workflow state.

## Expected output

JSON valid against the rebase command's contract: workflow report, simulation, conflict, or blocking diagnostics.

## Constraints

Do not record republication after a simulation or blocking diagnosis. Do not perform GitHub operations, submit, remote merge, or additional pushes beyond the atomic push performed by the rebase command.

## Success criteria

With false authorization, no branch or remote ref changes. With true authorization, a successful rebase is published, recorded in 04r, and followed by a report identifying the next step.

## Examples

```text
$acme-cmd-rebase-and-republish-github-stack issue="12724" publication_authorized="false"
$acme-cmd-rebase-and-republish-github-stack issue="12724" publication_authorized="true"
```

### Validated completion

For current-AI execution, finalize the resolved plan and native output with
`runtime command finalize --plan plan.json --input native.stdout --artifacts-dir result-01`.
Return stdout only on exit 0; exit 3 is a pause. Preserve artifacts and never repeat
effects merely to correct formatting. Delegated execution finalizes automatically.
