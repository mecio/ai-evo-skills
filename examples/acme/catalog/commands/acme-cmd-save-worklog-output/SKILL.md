---
name: acme-cmd-save-worklog-output
description: Save a command's output unchanged in an .ai-evo-work session and return it to the caller.
metadata:
  ai-evo-kind: command
  ai-evo-version: "1.0"
  ai-evo-recipe-only: false
---

# Recipe checkpoint

## Purpose

Save a command's output unchanged in an `.ai-evo-work` session and return it to the caller.

## Interface

```yaml ai-evo-interface
execution-policy:
  workspace: read-write
  network: disabled
  capabilities: [acme.worklog-record]
inputs:
  session_name: { required: true, description: "Relative session path under .ai-evo-work." }
  recipe_name: { required: true, description: "Recipe producing the checkpoint." }
  session_input: { required: true, description: "Immutable JSON of session inputs." }
  step_name: { required: true, description: "Recorded step identifier." }
  source_name: { required: true, description: "Command that produced the result." }
  outcome: { required: true, description: "Source command outcome to record." }
  output: { required: true, description: "Full source command output to preserve." }
  expected_output_sha256: { required: true, description: "Output SHA-256 computed by the recipe runtime." }
  error: { required: true, description: "Source command error or null." }
  artifact_name: { default: "", description: "Optional name of a stable artifact to save in the session." }
  complete: { default: "false", description: "Whether the checkpoint completes the session." }
```

## Procedure

When the runtime already has a `ready` transition from `runtime recipe advance`, prefer `.ai-evo-prj/scripts/acme-operation-output-worklog record-from-transition` and pass the full transition on standard input. The helper accepts only `step.uses: acme-cmd-save-worklog-output`, creates temporary files, and returns output byte for byte. Otherwise the logger accepts **file paths**, not inline values, for `--session-input`, `--output`, `--error`, and `--work-context` when supplied. Create a private directory directly under `/tmp` named `ai-evo-worklog-<identifier>`, then:

1. Serialize `session_input` to `session-input.json` and `error` to `error.json` as valid JSON.
2. Write `output` unchanged, including trailing newlines and spaces, to `output.txt`.
3. If supplied, serialize `work_context` to `work-context.json`.
4. Run `.ai-evo-prj/scripts/acme-operation-output-worklog record` locally, passing those paths with their respective options, the directory as `--temporary-directory`, and other inputs under matching option names. If `artifact_name` is set, pass it as `--artifact-name` to save the same output as a stable artifact. Add `--complete` only when `complete` is `true`.
5. Let the logger remove temporary files and return its stdout unchanged.

Do not interpret the output, rerun the source command, or change code or Git.

Required inputs are `session_name`, `recipe_name`, `session_input`, `step_name`, `source_name`, `outcome`, `output`, `error`, and `complete`. `work_context` is optional; omit `--work-context` outside iterations.

## Expected output

Unchanged logger stdout and a checkpoint in the `.ai-evo-work` session.

## Constraints

Do not interpret output, rerun the source command, or change code or Git.

## Success criteria

The checkpoint preserves the received inputs, output, and outcome; the logger finishes without errors.

## Examples

```text
$acme-cmd-save-worklog-output
```
