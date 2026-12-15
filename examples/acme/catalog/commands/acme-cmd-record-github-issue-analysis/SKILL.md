---
name: acme-cmd-record-github-issue-analysis
description: Record a ready technical analysis in the issue-numbered .ai-evo-work session file.
metadata:
  ai-evo-kind: command
  ai-evo-version: "1.0"
  ai-evo-recipe-only: false
---

# Record technical analysis

## Purpose

Record a ready technical analysis in the issue-numbered `.ai-evo-work` session file.

## Interface

```yaml ai-evo-interface
output-schema: references/output.schema.json
execution-policy:
  workspace: read-write
  network: disabled
  capabilities:
  - acme.issue-analysis-record
input-schema: references/input.schema.json
output-template: references/output.tpl.json
output-markdown: references/output.md.tpl
execution: references/execution.json
```

## Procedure

Run `.ai-evo-prj/scripts/acme-record-github-issue-analysis record` with the session name and received JSON analysis. Return the script's JSON unchanged. It creates `.ai-evo-work/<session>/issue-<number>-analysis.json`. Do not change code, Git, or GitHub.

## Expected output

Unchanged script JSON and an `issue-<number>-analysis.json` file in the session, matching `references/output.schema.json` exactly.

## Constraints

Do not change code, Git, or GitHub.

## Success criteria

The session file contains the received analysis and the script output is preserved.

## Examples

```text
$acme-cmd-record-github-issue-analysis
```

### Validated completion

For current-AI execution, finalize the resolved plan and native output with
`runtime command finalize --plan plan.json --input native.stdout --artifacts-dir result-01`.
Return stdout only on exit 0; exit 3 is a pause. Preserve artifacts and never repeat
effects merely to correct formatting. Delegated execution finalizes automatically.
