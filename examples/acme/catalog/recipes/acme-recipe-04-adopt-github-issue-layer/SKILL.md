---
name: acme-recipe-04-adopt-github-issue-layer
description: Record a stacked layer implemented before the workflow as a phase 04 checkpoint.
metadata: { ai-evo-kind: recipe, ai-evo-version: "1.0" }
---

# Adopt an existing layer

## Purpose

Record a previously implemented `stacked` layer as a phase 04 checkpoint.

## Interface

Inputs, steps, and outputs are defined in [recipe.yaml](recipe.yaml). See the [recipe guide](../../../acme-recipes.md) for worklog paths and lineage.

## Procedure

Use this recipe only when the resolver finds an implemented layer branch without a phase 04 checkpoint and the developer has explicitly approved adoption. Verify the branch, parent, trunk resolved by `acme-worktree-context`, issue commits, and a clean worktree without remote writes. Record the result with `origin: pre-existing` as a complete phase 04 checkpoint in the layer worklog.

Plan with `.ai-evo/bin/ai-evo-skills runtime recipe plan acme-recipe-04-adopt-github-issue-layer --adapter <current-adapter>` and the received inputs. Follow `.ai-evo/docs/recipe-runtime.md`, execute only the resolved step, and stop at the first error.

## Expected output

The `outputs.result` value defined in `recipe.yaml`, preserved in full in the layer session.

## Constraints

Require explicit developer approval. Do not create branches, commits, pushes, or GitHub resources.

## Success criteria

The layer phase 04 checkpoint contains `origin: "pre-existing"` and verified Git coordinates.

## Examples

```text
$acme-recipe-04-adopt-github-issue-layer issue="12549" layer='<layer L0>' branch=".../00_countryresolution"
```
