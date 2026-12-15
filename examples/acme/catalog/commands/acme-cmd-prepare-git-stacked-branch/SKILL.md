---
name: acme-cmd-prepare-git-stacked-branch
description: >-
  Materialize one local branch already defined by an approved stacked manifest. Do not generate names, change
  code, create commits, or publish the stack.
metadata:
  ai-evo-kind: command
  ai-evo-version: "1.0"
  ai-evo-recipe-only: false
---

# Prepare a planned stacked branch

## Purpose

Create one local branch using exactly the name, parent, and position established by the stack manifest command.

## Interface

```yaml ai-evo-interface
execution-policy:
  workspace: read-write
  network: auto
  capabilities:
  - acme.git-prepare-branch
  deny-capabilities:
  - git.remote-write
  - github.remote-write
input-schema: references/input.schema.json
output-schema: references/output.schema.json
output-template: references/output.tpl.json
output-markdown: references/output.md.tpl
execution: references/execution.json
```

## Procedure

1. With a resolved handoff, perform step 2 onward directly. Otherwise plan the command and apply the received mode, policy, inputs, and profile.
2. Require a ready specification and take `base_branch`, `parent_branch`, `branch`, and `sequence` literally from it. Do not generate or normalize names or install `gh stack`.
3. From the application root, run `.ai-evo-prj/scripts/acme-git-local prepare-branch '<JSON>'`, passing exactly these four fields as one quoted JSON data argument, never as shell code. The helper checks names, local base and parent, clean worktree, current branch, and absence of the new branch. For the first layer it runs only `gh stack init --base <base> <branch>`; for later layers it verifies the parent's stack and runs only `gh stack add <branch>`.
4. The helper requires the created branch to match the declared one and its initial OID to match the parent. Propagate the first error and retain diagnostics; do not repeat a write without checking for partial effects. Do not directly run other Git or `gh` commands.
5. Return only the full branch name from the helper. No push, submit, or sync.

## Expected output

Only the full name of the created branch, usable by later steps.

## Constraints

- Create exactly one local branch per invocation.
- Use only values in the approved manifest.
- Require a clean worktree and do not change base or parent.
- Perform no remote operations.

## Success criteria

`HEAD` is on the returned branch and its initial OID matches the declared parent.

## Examples

```text
$acme-cmd-prepare-git-stacked-branch work_specification="<ready with base, parent, branch, and sequence>"
```

### Validated completion

For current-AI execution, finalize the resolved plan and native output with
`runtime command finalize --plan plan.json --input native.stdout --artifacts-dir result-01`.
Return stdout only on exit 0; exit 3 is a pause. Preserve artifacts and never repeat
effects merely to correct formatting. Delegated execution finalizes automatically.
