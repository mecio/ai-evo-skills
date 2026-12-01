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
  capabilities: [acme.issue-analysis-record]
inputs:
  session_name: { required: true, description: "Relative .ai-evo-work session path." }
  analysis: { required: true, description: "Ready JSON analysis from acme-cmd-analyze-github-issue-code." }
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
