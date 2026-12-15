---
name: acme-cmd-verify-git-stacked-branch
description: >-
  After commits, verify one local gh stack layer: current branch, parent, commit sequence, clean worktree,
  and stack structure. Do not change Git or verify functional requirements.
metadata:
  ai-evo-kind: command
  ai-evo-version: "1.0"
  ai-evo-recipe-only: false
---

# Verify a stacked layer's structure

## Purpose

Block creation of the next layer when the branch differs from the manifest or stack.

## Interface

```yaml ai-evo-interface
output-schema: references/output.schema.json
execution-policy:
  workspace: read-write
  network: auto
  capabilities:
  - acme.git-verify-branch
  deny-capabilities:
  - git.remote-write
  - github.remote-write
input-schema: references/input.schema.json
output-template: references/output.tpl.json
output-markdown: references/output.md.tpl
execution: references/execution.json
```

## Procedure

1. With a resolved handoff, perform step 2 onward directly. Otherwise plan the command and apply the received mode, policy, and profile.
2. Require a ready specification and take `base_branch`, `parent_branch`, `branch`, and `sequence` literally from it.
3. From the application root, run `.ai-evo-prj/scripts/acme-git-local verify-branch '<JSON>'` with those four fields as one quoted JSON data argument. The helper invokes `acme-git-stack-state` and checks base, parent, position, commit sequence, current branch at the tip, and a clean worktree.
4. Return the helper's JSON unchanged: `status: verified`, full `stack_state`, and `commits` from parent to tip. Each commit has `oid`, `subject`, and `files`. Do not overwrite `stack_state.status`, which describes the worktree. If `stack_state.rebase_required` is true, the helper fails explicitly: a layer needing rebase onto the current trunk cannot be verified or used to create a child layer. If the helper output does not match the schema, fail without changing it. Propagate the first error without fixing Git or running alternative checks.

## Expected output

Output matching [references/output.schema.json](references/output.schema.json), with `commit` as tip and `commits` as the full sequence. The engine extracts and validates one JSON document before delivery. Surrounding prose around one fenced block is accepted; multiple candidates, malformed JSON, or schema violations fail the step. Preserve native artifacts and diagnostics.

A self-contained JSON report with `verified` status, all layer commits, and evidence of the current stack.

## Constraints

- Read only and make no network calls.
- Require at least one layer commit, all after the declared parent.
- Do not correct, check out, restack, or publish.

## Success criteria

Branch, parent, sequence, commits, stack tip, and worktree match the inputs.

## Examples

```text
$acme-cmd-verify-git-stacked-branch work_specification="<ready with base, parent, branch, and sequence>"
```

### Validated completion

For current-AI execution, finalize the resolved plan and native output with
`runtime command finalize --plan plan.json --input native.stdout --artifacts-dir result-01`.
Return stdout only on exit 0; exit 3 is a pause. Preserve artifacts and never repeat
effects merely to correct formatting. Delegated execution finalizes automatically.
