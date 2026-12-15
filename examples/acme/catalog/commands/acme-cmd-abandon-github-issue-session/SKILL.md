---
name: acme-cmd-abandon-github-issue-session
description: Explicitly close an incomplete local active session, provided it has produced no remote effects.
metadata:
  ai-evo-kind: command
  ai-evo-version: "1.0"
  ai-evo-recipe-only: false
---

# Abandon a local session

## Purpose

Make an `active` session terminal when it should not be resumed, retaining its reason and history without deleting checkpoints or artifacts.

## Interface

```yaml ai-evo-interface
output-schema: references/output.schema.json
execution-policy:
  workspace: read-write
  network: disabled
  capabilities:
  - acme.workflow-session-abandon
input-schema: references/input.schema.json
output-template: references/output.tpl.json
output-markdown: references/output.md.tpl
execution: references/execution.json
```

## Procedure

Run `.ai-evo-prj/scripts/acme-abandon-github-issue-session abandon '<JSON>'`, passing exactly `issue`, `session_name`, and `reason`. Return its JSON unchanged.

## Expected output

JSON matching [references/output.schema.json](references/output.schema.json), with the abandoned session, reason, and timestamp.

## Constraints

The command modifies only `session.json` and `context.md` under the worklog. It rejects already terminal sessions, noncanonical paths, internal symlinks, and sessions with a successful remote step (`publish_branch`, `configure_upstreams`, or `submit_stack`). It does not change Git or GitHub.

## Success criteria

The session has `abandoned` status, a consistent reason and timestamp, and the worklog writer rejects new records.

## Examples

```text
$acme-cmd-abandon-github-issue-session issue="12553" session_name="issue-12553/attempt-01/04-implement-attempt-01" reason="Plan superseded"
```

### Validated completion

For current-AI execution, finalize the resolved plan and native output with
`runtime command finalize --plan plan.json --input native.stdout --artifacts-dir result-01`.
Return stdout only on exit 0; exit 3 is a pause. Preserve artifacts and never repeat
effects merely to correct formatting. Delegated execution finalizes automatically.
