---
name: acme-cmd-record-github-issue-base
description: Verify and record the declared base branch for an issue before plan revision.
metadata:
  ai-evo-kind: command
  ai-evo-version: "1.0"
  ai-evo-recipe-only: false
---

# Record the issue base branch

## Purpose

Record an explicit, verified base branch for the active issue without selecting one from the current checkout implicitly.

## Interface

```yaml ai-evo-interface
execution-policy:
  workspace: read-write
  network: disabled
  deny-capabilities:
  - git.remote-write
  - github.remote-write
input-schema: references/input.schema.json
output-schema: references/output.schema.json
output-template: references/output.tpl.json
output-markdown: references/output.md.tpl
execution: references/execution.json
```

## Procedure

1. Confirm the owning developer's explicit branch choice and resolve the current issue attempt from the worklog. Do not infer the base from `HEAD` or a remote default.
2. Verify that `base_branch` is a valid local branch ref, points to a commit, and is consistent with the configured project trunk or an explicitly approved alternate base. Record the full ref and commit OID as evidence.
3. Before writing, inspect any existing `issue-base.json` in the active attempt. If it declares another branch or OID, stop and request a decision; never overwrite it silently.
4. Write `issue-base.json` atomically in that attempt, including the issue number, attempt, declared branch, resolved ref and verified OID. Reread it and verify the recorded values. Report the path and evidence.

## Expected output

The declared base branch, verified OID, active attempt and location of `issue-base.json`.

## Constraints

- Do not create a branch, change `HEAD`, push, or edit the technical plan.
- Do not record a base branch without explicit developer selection and local ref verification.

## Success criteria

The active attempt has a verified `issue-base.json` matching the developer's declaration.

## Examples

```text
$acme-cmd-record-github-issue-base issue="42" base_branch="main"
```

### Validated completion

For current-AI execution, finalize the resolved plan and native output with
`runtime command finalize --plan plan.json --input native.stdout --artifacts-dir result-01`.
Return stdout only on exit 0; exit 3 is a pause. Preserve artifacts and never repeat
effects merely to correct formatting. Delegated execution finalizes automatically.
