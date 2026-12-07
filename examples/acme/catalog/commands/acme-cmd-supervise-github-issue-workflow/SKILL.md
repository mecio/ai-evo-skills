---
name: acme-cmd-supervise-github-issue-workflow
description: Coordinate an issue to a profile target using reports, recipes, exclusive assignment, and persistent checkpoints.
metadata:
  ai-evo-kind: command
  ai-evo-version: "1.0"
  ai-evo-recipe-only: false
---

# Supervise an issue workflow

## Purpose

Take over the report, decision, recipe, and verification loop from the developer until a local conclusion or an explicit recoverable pause.

## Interface

```yaml ai-evo-interface
output-schema: references/output.schema.json
execution-policy:
  workspace: read-write
  network: enabled
  capabilities: [acme.workflow-report, acme.workflow-supervisor-claim, acme.workflow-supervisor-release, acme.workflow-supervisor-decide, acme.workflow-supervisor-record, acme.workflow-summary]
inputs:
  issue: { required: true, description: "Issue number to bring to the profile target." }
  profile: { default: "supervised-local", description: "Profile under skills/supervisors/profiles/; remote profiles require explicit selection." }
  owner: { default: "current-ai", description: "AI name recorded in the assignment; not a unique execution identifier." }
  developer_instructions: { default: "", description: "Initial constraints passed to reports and recipes." }
  input_overrides: { default: "{}", description: "JSON object containing only inputs requested at an earlier pause." }
```

## Procedure

1. Read `.ai-evo-prj/skills/supervisors/README.md`, `config.yaml`, and the selected profile in full. Validate policy with `acme-supervisor-github-issue-workflow validate`, then acquire an assignment with `claim`. Keep the returned `assignment_id` and pass it to every later `record`, `release`, and `summarize --record`. If any `active` assignment exists, stop without changing the workflow. Even the same AI on a later resumption must wait for release and create a new run.
2. Parse `input_overrides` as a JSON object. Accept only keys in the current report's `missing_inputs`. Never accept `publication_authorized=true` or `submit_authorized=true` under a profile denying remote writes. Explicit selection of `supervised-draft-prs` authorizes only remote inputs listed in its `remote_authorization`; the default remains `supervised-local`.
   Treat `developer_instructions` as the current developer request. If it specifies a breakdown mode or layers, compare the proposed items with the recorded analysis before asking for a decision. A controller absent from the analysis is a scope conflict: identify it and offer a corrected proposal or request a scope change. Do not silently substitute `single` for a requested `stacked` breakdown, and do not repeat a generic single-versus-review question after the developer has selected stacked. If the selected breakdown is valid and already approved, carry that decision into the phase 03 recipe inputs; if approval or a material detail is missing, ask only for that item. Preserve the request across report/decision iterations in this invocation.
3. Up to `runtime.max_transitions`, run the report from the checkout root. On the first iteration without a worklog pass the profile's `start.requested_recipe`; always pass `developer_instructions` and `start.workspace_mode`. On later iterations reread real state instead of inferring it from conversation.
4. Save report JSON in a private temporary file and invoke `decide` with issue, profile, and path. Record report and decision with `record`; do not interpret `suggested_invocation`.
5. For `execute-recipe`, confirm assignment is still active by recording the decision, then plan only `decision.recipe` with `.ai-evo/bin/ai-evo-skills runtime recipe plan <recipe> --adapter <current-adapter> --conversation-origin`. In a bridge-owned supervisor turn, the runtime applies the separately selected catalog adapter as the recipe coordinator while preserving explicit step executors; inspect the resolved plan before executing it. Pass structured decision inputs and allowed overrides. When the selected recipe accepts `developer_instructions`, pass the current request through that input, including a selected breakdown. Drive the plan with `runtime recipe advance`, execute only the resolved step, and preserve outputs unchanged. Apply profile effects without broadening them: `supervised-local` sets `publish_branch=false` and finishes before recipes 07 and 08. `supervised-draft-prs` permits declared pushes and runs recipes 07 and 08, but does not authorize force push, ready-for-review, merge, or other remote writes.
6. After each successful recipe, apply its policy's `outcomes.succeeded`. For `reread-report`, record the outcome and return to the report. For `evaluate-review`, read the checkpoint named by `result_handling.checkpoint_step`. If the verified review has no actionable findings, return to the report. For confirmed findings, turn them into specific correction instructions and rerun the report requesting `acme-recipe-04-implement-github-issue-correction` without asking the developer for technical decisions already resolved by review. If the result is ambiguous or needs a product choice, apply `on_ambiguous_result` and hand off. After failure, record diagnostics and outcome, release assignment with a reason, and return `blocked`; do not repeat effects or exceed `max_attempts`.
7. For `request-input` or `handoff`, record state, release assignment, and return missing inputs, reason, and `daily_activity: null`. On `handoff-required`, when the developer must choose between 2–4 concrete paths, also return `decision_request` using the template below. This includes choices that need details in a later question: the button records only the chosen path, so ask for the remaining details after resumption. Keep `decision_request` absent for open-ended questions without defined choices. Use `daily_activity: null` for every other exit too (`blocked`, `incomplete`, or `policy-violation`). A new invocation starts from the worklog and may receive values through `input_overrides`.
8. For `finalize`, invoke `summarize --record` with issue, profile, owner, and `assignment_id`, and use the summary as the sole source of the final message. Boilerplate requires no project daily publisher: always return `daily_activity: null`. A project may attach an idempotent accessory publisher without changing supervisor outcome. If the outcome is neither final state, return the observed state rather than treating it as success. `summarize --record` also finishes the assignment.
9. On `max_transitions`, record and release the assignment, then return `blocked` with reason `transition-limit-reached`.

## Expected output

JSON matching [references/output.schema.json](references/output.schema.json). Completion includes the full summary from the report command; a pause includes missing inputs and resumption coordinates. Compatibility field `daily_activity` stays `null`; publishers are project extensions.

For a choice in a Discord conversation, add this object to the `handoff-required` output (alongside the normal fields):

```json
"decision_request": {
  "question": "Which direction should we take?",
  "options": [
    {"id": "first", "label": "First path", "description": "What choosing this path means and what details are still needed."},
    {"id": "second", "label": "Second path", "description": "What choosing this path means and what details are still needed."}
  ]
}
```

Use stable, distinct option IDs; keep the question under 1000 characters, labels under 80, and descriptions under 300. The bridge renders each option as a button and provides a separate Discuss button. On the next invocation, treat `developer_instructions.selected_option` as the selected path, recheck current evidence, and ask only for details still missing. Do not treat the click as authorization for a remote effect.

For a handoff with supported navigation rather than a choice, use this template instead of prose commands:

```json
"next_actions": ["plan_info", "revise_plan"]
```

Use only `plan_info`, `revise_plan`, `run_menu`, or `status` and include the field only with `handoff-required`, without `decision_request`. The bridge turns these identifiers into buttons for existing commands; a button does not approve the plan or authorize remote effects. Verify the current report before selecting actions.

## Constraints

- Do not infer authorization, decisions, or missing inputs.
- Do not perform remote writes denied by the selected profile or effects outside allowed recipes.
- Under `supervised-draft-prs`, stop after verifying every PR is draft.
- Do not change the recipe from the profile's structured decision.
- Do not retain an active assignment when returning control to the developer.
- Do not set `interrupted` automatically; that manual transition is reserved for crash recovery.

## Success criteria

The supervisor ends with the profile's outcome and a persisted summary, or a pause state resumable without conversation memory.

## Examples

```text
$acme-cmd-supervise-github-issue-workflow issue="1234" profile="supervised-local"
$acme-cmd-supervise-github-issue-workflow issue="1234" profile="supervised-draft-prs"
```
