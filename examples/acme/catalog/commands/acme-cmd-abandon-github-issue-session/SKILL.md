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
  capabilities: [acme.workflow-session-abandon]
inputs:
  issue: { required: true, description: "Number of the issue owning the session." }
  session_name: { required: true, description: "Full canonical path of the active session." }
  reason: { required: true, description: "Nonempty reason for abandonment." }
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
