---
name: acme-recipe-06-verify-github-epic-stack
description: Verify a stack of completed sub-issues against its epic.
metadata: { ai-evo-kind: recipe, ai-evo-version: "1.0" }
---

# Verify an epic stack

## Purpose

Verify a stack of completed sub-issues against its epic.

## Interface

Inputs, steps, and outputs are defined in [recipe.yaml](recipe.yaml). See the [recipe guide](../../../acme-recipes.md) for attributes and phase transitions.

## Procedure

Use this only when recipe 03 created an epic with sub-issues. Compare the parent analysis, sub-issue map, and layer evidence. An unsplit issue ends with recipe 05 instead.

Plan with `.ai-evo/bin/ai-evo-skills runtime recipe plan acme-recipe-06-verify-github-epic-stack --adapter <current-adapter>` and the received inputs. Follow `.ai-evo/docs/recipe-runtime.md`: advance with `runtime recipe advance`, execute only the resolved step, and preserve each result in full. Stop at the first error; on completion return the output unchanged.

If `worklog_session_name` or `worklog_session_input` is absent, resolve it before planning using the convention in the [recipe guide](../../../acme-recipes.md). Do not ask the developer for values deducible from phase context.

## Expected output

The `outputs.result` value defined in `recipe.yaml`, preserved in full in the session worklog.

## Constraints

Follow declared step inputs, order, and policy. Do not start the next phase automatically or retry failed remote writes.

## Success criteria

Planned steps finish without errors and the final checkpoint preserves the result in the requested session.

## Examples

```text
$acme-recipe-06-verify-github-epic-stack
```
