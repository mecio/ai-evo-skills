---
name: acme-recipe-04-implement-github-issue
description: Implement an executable issue on a stacked branch with tests and logical commits.
metadata: { ai-evo-kind: recipe, ai-evo-version: "1.0" }
---

# Implement a GitHub issue

## Purpose

Implement an executable issue on a stacked branch with tests and logical commits.

## Interface

Inputs, steps, and outputs are defined in [recipe.yaml](recipe.yaml). See the [recipe guide](../../../acme-recipes.md) for attributes and phase transitions.

## Procedure

Use this for an unsplit main issue, a sub-issue, or a `stacked` layer. With an empty `layer`, behavior is unchanged. With layer JSON, implement only its scope: use the preceding layer branch as `base_branch` (the trunk resolved by `acme-worktree-context` for `L0`), create the branch with `gh stack add` and a suffix from `acme-git-stacked-branch-name`, and return `layer_id` and `branch`. After pre-tests, coding, consolidation, and at least one logical commit, the recipe immediately publishes only that branch to the configured `stack_remote`, verifies its OID, and sets its upstream. This checkpoint makes the layer recoverable from another worktree before review. It does not create or update pull requests. When tests cross a driver, identifier, or model, implementation follows the JsonDb directive: use JSON fixtures and real components for supported queries; document only the boundary to isolate for unsupported ones.

Plan with `.ai-evo/bin/ai-evo-skills runtime recipe plan acme-recipe-04-implement-github-issue --adapter <current-adapter>` and the received inputs. Follow `.ai-evo/docs/recipe-runtime.md`: advance with `runtime recipe advance`, execute only the resolved step, and preserve each result in full. Stop at the first error; on completion return the output unchanged.

If `worklog_session_name` or `worklog_session_input` is absent, resolve it before planning using the convention in the [recipe guide](../../../acme-recipes.md). Do not ask the developer for values deducible from phase context.

## Expected output

The `outputs.result` value defined in `recipe.yaml`, preserved in full in the session worklog.

## Constraints

Follow declared step inputs, order, and policy. Do not start the next phase automatically or retry failed remote writes. The initial branch push is mandatory in recipe 04; recipe 07 remains the explicitly authorized final publication of the full verified stack.

## Success criteria

Planned steps finish without errors and the final checkpoint preserves the result in the requested session.

## Examples

```text
$acme-recipe-04-implement-github-issue
```
