---
name: acme-cmd-record-github-issue-breakdown
description: Record the approved or created sub-issue map in the main issue worklog.
metadata:
  ai-evo-kind: command
  ai-evo-version: "1.0"
  ai-evo-recipe-only: false
---

# Record issue breakdown

## Purpose

Record the approved or created sub-issue or layer map in the main issue worklog.

## Interface

```yaml ai-evo-interface
output-schema: references/output.schema.json
execution-policy:
  workspace: read-write
  network: disabled
  capabilities: [acme.issue-breakdown-record]
inputs:
  session_name: { required: true, description: "Relative .ai-evo-work session path." }
  breakdown: { required: true, description: "Map produced by acme-cmd-create-github-issue-breakdown." }
```

## Procedure

Run `.ai-evo-prj/scripts/acme-record-github-issue-breakdown record` with the session and created breakdown JSON. Return its JSON unchanged. The file is `.ai-evo-work/<session>/issue-<number>-breakdown.json`.

## Expected output

Unchanged JSON and an `issue-<number>-breakdown.json` file in the session, matching `references/output.schema.json` exactly.

## Constraints

Write only within the session worklog; do not change GitHub.

## Success criteria

The breakdown map is persisted without alteration.

## Examples

```text
$acme-cmd-record-github-issue-breakdown
```
