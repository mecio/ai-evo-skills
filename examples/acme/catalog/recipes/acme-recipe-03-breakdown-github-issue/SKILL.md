---
name: acme-recipe-03-breakdown-github-issue
description: Decide and apply the breakdown of a technical issue into GitHub sub-issues only after explicit approval.
metadata: { ai-evo-kind: recipe, ai-evo-version: "1.0" }
---

# Break down a GitHub issue

## Purpose

Decide and apply a technical issue breakdown into GitHub sub-issues only after explicit approval.

## Interface

Inputs, steps, and outputs are defined in [recipe.yaml](recipe.yaml). See the [recipe guide](../../../acme-recipes.md) for attributes and phase transitions.

## Procedure

Use this after technical analysis. For a unitary issue, record a map without remote operations. For several independent tasks, discuss and obtain approval of the breakdown, then label the parent `epic` and create child sub-issues. Sequential work in one component may be recorded as `stacked` without GitHub writes. The persisted result contains IDs and URLs or layers for later phases.

To replace a completed breakdown, pass `new_workflow_attempt="true"` and a nonempty `reason`. The resolver opens a new attempt of phase 03 only, reusing completed analysis from the current attempt. Do not use this if the attempt has sessions needing recovery or has already created remote sub-issues.

Plan with `.ai-evo/bin/ai-evo-skills runtime recipe plan acme-recipe-03-breakdown-github-issue --adapter <current-adapter>` and the received inputs. Follow `.ai-evo/docs/recipe-runtime.md`: advance with `runtime recipe advance`, execute only the resolved step, and preserve each result in full. Stop at the first error; on completion return the output unchanged.

If `worklog_session_name` or `worklog_session_input` is absent, resolve it before planning using the convention in the [recipe guide](../../../acme-recipes.md). Do not ask the developer for values deducible from phase context.

## Expected output

The `outputs.result` value defined in `recipe.yaml`, preserved in full in the session worklog.

## Constraints

Follow declared step inputs, order, and policy. Do not start the next phase automatically or retry failed remote writes.

## Success criteria

Planned steps finish without errors and the final checkpoint preserves the result in the requested session.

## Examples

```text
$acme-recipe-03-breakdown-github-issue
```
