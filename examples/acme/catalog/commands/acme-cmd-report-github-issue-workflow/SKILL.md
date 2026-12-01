---
name: acme-cmd-report-github-issue-workflow
description: Find an issue's latest checkpoint and recommend the next recipe with resolved inputs.
metadata:
  ai-evo-kind: command
  ai-evo-version: "1.0"
  ai-evo-recipe-only: false
---

# Resume a GitHub issue workflow

## Purpose

Identify the phase of a started workflow and produce only the next executable step without requiring the developer to remember recipe names, sessions, or intermediate artifacts.

## Interface

```yaml ai-evo-interface
output-schema: references/output.schema.json
execution-policy:
  workspace: read-write
  network: disabled
  capabilities: [acme.workflow-report]
inputs:
  issue: { required: true, description: "Issue number with or without #, or pending." }
  issue_number: { default: "", description: "Actual issue number required when issue is pending." }
  requested_recipe: { required: true, description: "Recipe being planned by the runtime." }
  developer_instructions: { default: "", description: "Initial developer constraints to include in the first attempt worklog." }
  workspace_mode: { default: "", description: "Workspace mode declared by the coordinator; current is the default in Acme supervisor profiles." }
  correction_instructions: { default: "", description: "Explicit corrections for an unpublished phase 04 session." }
  new_workflow_attempt: { default: "", description: "true lets recipes 01, 02, or 03 open a new attempt." }
  supersede_published: { default: "", description: "true authorizes a new attempt 01 or 02 even when the current one published branches or PRs." }
  reason: { default: "", description: "Required reason when new_workflow_attempt is true." }
```

## Procedure

Run `.ai-evo-prj/scripts/acme-report-github-issue-workflow report --issue '<issue>' --issue-number '<issue_number>' --requested-recipe '<requested_recipe>' --developer-instructions '<developer_instructions>' --workspace-mode '<workspace_mode>' --correction-instructions '<correction_instructions>' --new-workflow-attempt '<new_workflow_attempt>' --supersede-published '<supersede_published>' --reason '<reason>'` from the worktree root. Return the script's JSON unchanged. The command selects the latest workflow attempt, reads only its checkpoints and artifacts, and returns a recommended recipe, session to open, already determinable inputs, and a copyable `suggested_invocation`.

If no local session exists, stay offline: do not check GitHub. For recipe 01 or 02, return the requested recipe and canonical `issue-<number>/attempt-01` inputs. For recipes 03–06, return `manual-assessment-required`, because earlier phase artifacts cannot be inferred.

To continue after recipe 00, use `issue: "pending"` and `issue_number: "<created number>"`. Find exactly one completed recipe 00 under `issue-pending` or `issue-pending-<n>` whose `create_issue` checkpoint contains that number. Before proposing 01 or 02, atomically move it to `issue-<number>/attempt-01/00-design-attempt-<nn>`. Normalize internal references, preserve checkpoint `output` and `output_sha256`, and record the old name in `previous_session_name`. Then `creation_session` in the new input points to the canonical path. If already there with the same checkpoint, continue without duplication. If ambiguous, incomplete, or conflicting at the destination, stop without moving anything.

For sessions moved manually in the past, `migrate --issue '<number>'` explicitly and idempotently normalizes `session_name`, `session_slug`, checkpoints, and index without changing checkpoint outputs.

With `new_workflow_attempt: "true"` and requested recipe 01, require `reason`, open `attempt-<max+1>/01-refine-attempt-01`, and record `previous_attempt`, `reason`, and `superseded_session` in immutable input. The issue index retains the supersession link without changing earlier sessions or artifacts. With requested recipe 02, if the latest attempt was opened by a return to 01, propose 02 in that same attempt; otherwise open `attempt-<max+1>/02-analyze-attempt-01` with the same lineage. Reject either return if the current attempt has incomplete sessions, created sub-issues, published branches, or created pull requests.

With `supersede_published: "true"`, `new_workflow_attempt: "true"`, and a nonempty reason, recipes 01 and 02 may also supersede an attempt with remote effects. The index preserves branch names and OIDs and observed pull-request coordinates. Do not close PRs or delete remote branches. An `active` local session that should not resume must first be explicitly closed with `acme-cmd-abandon-github-issue-session`.

With `new_workflow_attempt: "true"` and requested recipe 03, require `reason`, reuse the latest completed phase 02 analysis from the current attempt, and propose `attempt-<max+1>/03-breakdown-attempt-01`. Block this if sessions need recovery or an epic breakdown already created sub-issues. Do not invalidate remote effects.

For requested correction recipe 04, recognize either a successful local checkpoint or a completed review on the current OID. Reopen review after a published correction. For an intermediate layer, first require rebase and republication of its descendants only. A later publication 07 or submit 08 does not hide correction sessions; block 08 if the verified report does not match the current remote OID. Explicit `correction_instructions` remain the only input that cannot be inferred.

For `input-required`, ask only for fields in `missing_inputs`. For `branch-recovery-required`, start `acme-recipe-resume-github-issue-workflow` to recover and rerun the report. For `stack-rebase-required`, the branch was recovered but trunk advanced: run `acme-recipe-rebase-and-republish-github-stack` first in simulation and then only with explicit authorization for the atomic remote update. `stack-republish-required` identifies the recipe that verifies patch IDs and records new OIDs before proceeding. For `manual-assessment-required`, do not invent a next step. Do not start the suggested recipe; this command advises, while starting work remains an explicit developer choice.

## Expected output

JSON matching [references/output.schema.json](references/output.schema.json).

## Constraints

Do not change Git or GitHub or execute recipes. `report` writes only to the local worklog when promoting a verified pending recipe 00 or recording authorized attempt supersession in the issue index. `migrate` writes only metadata of an already moved recipe 00.

## Success criteria

For a completed checkpoint, the developer receives exactly one next recipe and its resolved inputs.

## Examples

```text
$acme-cmd-report-github-issue-workflow issue="12553" requested_recipe="acme-recipe-02-analyze-github-issue-code"

$acme-cmd-report-github-issue-workflow issue="pending" issue_number="12553" requested_recipe="acme-recipe-02-analyze-github-issue-code"
```
