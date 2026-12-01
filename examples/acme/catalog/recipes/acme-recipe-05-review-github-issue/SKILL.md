---
name: acme-recipe-05-review-github-issue
description: Review an issue implementation against the parent of its stacked branch.
metadata: { ai-evo-kind: recipe, ai-evo-version: "1.0" }
---

# Review a GitHub issue

## Purpose

Review an issue implementation against the parent of its stacked branch.

## Interface

Inputs, steps, and outputs are defined in [recipe.yaml](recipe.yaml). See the [recipe guide](../../../acme-recipes.md) for attributes and phase transitions.

## Procedure

Use this after recipe 04. Before planning or recovering it, invoke `acme-cmd-prepare-git-recipe-branch issue="<issue>"` for the recipe's issue. It reads the published branch from the worklog, restores or rebuilds the stack, and performs one fast-forward pull, even when the recipe starts on another computer. Review all logical issue commits on the current branch; when `base` is absent, commands resolve the stacked parent. For a `stacked` layer, `work_specification` holds layer JSON and bounds review and verification to its objective, scope, and criteria. Save the verified review both in an incomplete checkpoint and `issue-<number>-review.md`. A review requiring corrections remains evidence for the developer and next layer. Final verification checks layer base, parent, branch, sequence, logical commits, and worktree.

If trunk has advanced, `verify_layer` cannot return `verified`: complete rebase, push, and republication recording through the resumption recipe before rerunning review.

An incomplete `verify_review` checkpoint stays immutable. On rerun, the report opens `05-review-attempt-02` and links the earlier review as evidence rather than overwriting its artifact. When `previous_review` comes from a correction after phase 05, the new review explicitly checks closure of each named finding as well as the rest of the branch.

Plan with `.ai-evo/bin/ai-evo-skills runtime recipe plan acme-recipe-05-review-github-issue --adapter <current-adapter>` and the received inputs. Follow `.ai-evo/docs/recipe-runtime.md`: advance with `runtime recipe advance`, execute only the resolved step, and preserve each result in full. Stop at the first error; on completion return the output unchanged.

If `worklog_session_name` or `worklog_session_input` is absent, resolve it before planning using the convention in the [recipe guide](../../../acme-recipes.md). Do not ask the developer for values deducible from phase context.

## Expected output

The `outputs.result` value defined in `recipe.yaml`, preserved in full in the session worklog.

## Constraints

Follow declared step inputs, order, and policy. Do not start the next phase automatically or retry failed remote writes.

## Success criteria

Planned steps finish without errors and the final checkpoint preserves the result in the requested session.

## Examples

```text
$acme-recipe-05-review-github-issue
```
