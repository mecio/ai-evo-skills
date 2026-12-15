---
name: acme-cmd-repair-github-issue-workspace
description: Restore tooling and runtime links in an isolated worktree already assigned to an issue.
metadata:
  ai-evo-kind: command
  ai-evo-version: "1.0"
  ai-evo-recipe-only: false
---

# Repair an issue workspace

## Purpose

Restore managed AI Evo links after the coordinator changes.

## Interface

```yaml ai-evo-interface
output-schema: references/output.schema.json
execution-policy:
  workspace: read-write
  network: disabled
  capabilities:
  - acme.issue-workspace-repair
  deny-capabilities:
  - git.remote-write
  - github.remote-write
input-schema: references/input.schema.json
output-template: references/output.tpl.json
output-markdown: references/output.md.tpl
execution: references/execution.json
```

## Procedure

From the coordinator checkout, run the capability with `issue` and `worklog_session_name`. The helper reads the attempt's immutable manifest, verifies the recorded coordinator and worktree, then realigns `.ai-evo`, `.ai-evo-prj`, `.ai-evo-skills.yaml`, `.ai-evo-work`, and available skill targets. It does not manage application runtimes, dependencies, or tooling.

## Expected output

An updated manifest with provisioning and a UTC repair timestamp. For `workspace_mode: current`, return `repair: not-required` without changing the checkout.

## Constraints

Do not change branches, commits, worklogs, or remote references or replace unmanaged local resources.

## Success criteria

The assigned worktree again uses tooling and dependencies consistent with the recorded coordinator.

## Examples

```text
$acme-cmd-repair-github-issue-workspace issue="12637" worklog_session_name="issue-12637/attempt-01/05-review-attempt-01"
```

### Validated completion

For current-AI execution, finalize the resolved plan and native output with
`runtime command finalize --plan plan.json --input native.stdout --artifacts-dir result-01`.
Return stdout only on exit 0; exit 3 is a pause. Preserve artifacts and never repeat
effects merely to correct formatting. Delegated execution finalizes automatically.
