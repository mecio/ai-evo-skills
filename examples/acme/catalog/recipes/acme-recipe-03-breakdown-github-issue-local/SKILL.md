---
name: acme-recipe-03-breakdown-github-issue-local
description: Break down and record an issue locally without creating sub-issues or changing GitHub.
metadata: { ai-evo-kind: recipe, ai-evo-version: "1.0" }
---

# Local breakdown of a GitHub issue

## Purpose

Produce and record a `single` or `stacked` breakdown for a workflow that prohibits remote effects.

## Interface

Inputs, steps, and outputs are defined in [recipe.yaml](recipe.yaml). The supervisor receives canonical inputs from the recipe 03 report and adds `allowed_modes` from its policy.

## Procedure

Plan with `.ai-evo/bin/ai-evo-skills runtime recipe plan acme-recipe-03-breakdown-github-issue-local --adapter <current-adapter>` and structured inputs from the supervisor. Drive the plan with `runtime recipe advance` and preserve outputs in full. The breakdown command may choose only modes in `allowed_modes`; if analysis requires an epic with independent sub-issues, it must stop so the supervisor produces a handoff. Record the approved plan directly in the worklog without invoking the GitHub creation command.

## Expected output

The receipt for the local breakdown persisted in the phase 03 session.

## Constraints

Do not create issues, labels, branches, or other remote artifacts. Do not turn a necessary epic into `single` or `stacked` to avoid the handoff.

## Success criteria

The worklog contains a valid `single` or `stacked` breakdown and the report can propose the next local phase.

## Examples

```text
$acme-recipe-03-breakdown-github-issue-local
```
