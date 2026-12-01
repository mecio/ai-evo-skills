---
name: acme-recipe-rebase-and-republish-github-stack
description: Simulate or complete rebase, atomic push, and 04r recording when trunk or a parent layer advances.
metadata: { ai-evo-kind: recipe, ai-evo-version: "1.0" }
---

# Rebase and republish a GitHub stack

## Purpose

Handle the 04r bridge caused by remote trunk advancement or correction of an intermediate layer, keeping simulation, explicitly authorized push, and new-OID recording in one flow.

## Interface

Inputs, steps, and outputs are defined in [recipe.yaml](recipe.yaml). `publication_authorized` is required: false requests simulation only; true authorizes the atomic push and subsequent 04r recording.

## Procedure

Use this recipe for `stack-rebase-required`. When the report names `parent_branch`, rebase and republish only that child and its descendants.

With `publication_authorized=false`, return `stack-rebase-simulated` without changing branches, worktrees, or remote refs. With `publication_authorized=true`, perform verified rebase and atomic push, align local trunk and layers, record republication through the existing 04r command, and return the next report.

Plan with `.ai-evo/bin/ai-evo-skills runtime recipe plan acme-recipe-rebase-and-republish-github-stack --adapter <current-adapter>` and the received inputs. Follow `.ai-evo/docs/recipe-runtime.md`: advance with `runtime recipe advance`, execute only the resolved step, and preserve the result in full.

## Expected output

`outputs.result`: simulation, conflict, block, or updated report after 04r recording.

## Constraints

Do not infer authorization from earlier requests. Do not push unless `publication_authorized` is literally true. Do not create or change pull requests or run submit, sync, or remote merge.

## Success criteria

Simulation leaves refs unchanged. Authorized execution ends with aligned remote and local stacks, recorded 04r checkpoints, and a report indicating the next workflow step.

## Examples

```text
$acme-recipe-rebase-and-republish-github-stack issue="12724" publication_authorized="false"
$acme-recipe-rebase-and-republish-github-stack issue="12724" publication_authorized="true"
```
