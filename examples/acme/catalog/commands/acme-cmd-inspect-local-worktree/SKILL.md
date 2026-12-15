---
name: acme-cmd-inspect-local-worktree
description: Inspect local Git state without a model, network or mutation.
metadata:
  ai-evo-kind: command
  ai-evo-version: "1.0"
  ai-evo-recipe-only: false
---

# Inspect local worktree

## Purpose

Inspect local state without effects.

## Interface

```yaml ai-evo-interface
input-schema: references/input.schema.json
output-schema: references/output.schema.json
execution: references/execution.json
execution-policy:
  workspace: read-only
  network: disabled
  capabilities: [acme.git-inspect]
```

## Procedure

The core runs the fixed local inspection helper and validates its report. No input,
Git mutation, model process or publication is required. Git user identity must exist.

## Expected output

Validated branch, commit, identity and changed files.

## Constraints

No network, mutations or model calls.

## Success criteria

The report matches local Git state.

## Examples

`$acme-cmd-inspect-local-worktree`
