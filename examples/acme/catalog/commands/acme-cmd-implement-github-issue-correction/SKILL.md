---
name: acme-cmd-implement-github-issue-correction
description: Apply explicit corrections as additional commits to an already committed GitHub issue implementation.
metadata:
  ai-evo-kind: command
  ai-evo-version: "1.0"
  ai-evo-recipe-only: false
---

# Correct a GitHub issue implementation

## Purpose

Apply only developer-requested corrections to an implemented branch without resuming the executor's native session or rewriting existing commits.

## Interface

```yaml ai-evo-interface
output-schema: references/output.schema.json
execution-policy:
  workspace: read-write
  network: enabled
  capabilities:
  - acme.git-commit
  - github.auth-status
  - github.repo-view
  - github.issue-view
  deny-capabilities:
  - git.remote-write
  - github.remote-write
input-schema: references/input.schema.json
output-template: references/output.tpl.json
output-markdown: references/output.md.tpl
execution: references/execution.json
```

## Procedure

Verify the worktree is clean and its current branch exactly matches `branch`. Check that `implementation_report` names the same `branch` and `parent_branch`, then list every commit in `parent_branch..branch`. Do not run `gh stack init`, `gh stack add`, rebase, amend, or otherwise rewrite existing commits. Apply only `correction_instructions`. For characterization tests, run the pre-test first or recheck original code behavior. In tests crossing a driver, identifier, or model, use JsonDb with JSON fixtures when it supports the real query; otherwise state the unhandled query limit and isolate only that boundary. Add only logical commits, each with a subject starting `#<issue> `. Run relevant suites. Do not push, submit, or write remotely.

## Expected output

Return implementation-schema JSON matching `references/output.schema.json`. `commits` contains the complete ordered list in `parent_branch..branch`, including original and correction commits. Update `tests`, `open_decisions`, and `limits`; distinguish requested corrections, verification or pre-tests, added commits, and remaining limits in `report`. Include `layer_id` when `layer` is set.

## Constraints

The session is independent of recipe 04 and performs no remote writes.

## Success criteria

The worktree remains on the recorded branch, original commits are unchanged, only requested corrections are committed, and the report contains evidence for relevant suites.

## Examples

```text
$acme-cmd-implement-github-issue-correction issue="12589" branch="feature/..." parent_branch="master" correction_instructions="Use JsonDb."
```

### Validated completion

For current-AI execution, finalize the resolved plan and native output with
`runtime command finalize --plan plan.json --input native.stdout --artifacts-dir result-01`.
Return stdout only on exit 0; exit 3 is a pause. Preserve artifacts and never repeat
effects merely to correct formatting. Delegated execution finalizes automatically.
