---
name: acme-cmd-report-github-issue-work-summary
description: Consolidate an issue worklog and local Git state into a verifiable final summary.
metadata:
  ai-evo-kind: command
  ai-evo-version: "1.0"
  ai-evo-recipe-only: false
---

# Summarize local issue work

## Purpose

Aggregate outcomes recorded in the current attempt and check whether the supervisor profile's target has been met, without reassessing implementation or producing remote effects.

## Interface

```yaml ai-evo-interface
output-schema: references/output.schema.json
execution-policy:
  workspace: read-only
  network: disabled
  capabilities:
  - acme.workflow-summary
input-schema: references/input.schema.json
output-template: references/output.tpl.json
output-markdown: references/output.md.tpl
execution: references/execution.json
```

## Procedure

From the checkout root, run `.ai-evo-prj/scripts/acme-supervisor-github-issue-workflow summarize --issue '<issue>' --profile '<profile>'` and return its JSON unchanged. The command reads the latest attempt, verifies hashes of used outputs, aggregates implementation, review, commits, tests, limits, and open decisions, and compares the last commit with the recorded worktree HEAD. For a remote profile, it also verifies stack publication and PR receipts, including only PRs confirmed and verified as draft. Report remote effects separately.

## Expected output

JSON matching [references/output.schema.json](references/output.schema.json), including a Markdown summary in `report`.

## Constraints

Do not change worklogs, code, or Git or access the network.

## Success criteria

The result distinguishes `completed-local`, `completed-draft-prs`, missing requirements, open decisions, and violations of the selected policy.

## Examples

```text
$acme-cmd-report-github-issue-work-summary issue="1234" profile="supervised-local"
```

### Validated completion

For current-AI execution, finalize the resolved plan and native output with
`runtime command finalize --plan plan.json --input native.stdout --artifacts-dir result-01`.
Return stdout only on exit 0; exit 3 is a pause. Preserve artifacts and never repeat
effects merely to correct formatting. Delegated execution finalizes automatically.
