---
name: acme-recipe-01-refine-github-issue
description: Refine an existing GitHub issue with the developer before technical analysis.
metadata: { ai-evo-kind: recipe, ai-evo-version: "1.0" }
---

# Refine a GitHub issue

## Purpose

Refine an existing GitHub issue with the developer before technical analysis.

## Interface

Inputs, steps, and outputs are defined in [recipe.yaml](recipe.yaml). See the [recipe guide](../../../acme-recipes.md) for attributes and phase transitions.

## Procedure

Use this optionally after phase 00 or on an existing issue. Review title and description with the developer; remote updates require explicit authorization. With `issue="pending"` and `issue_number`, the resolver first promotes the verified phase 00 session from the pending path to the real issue path, then creates this session in the same attempt.

Plan with `.ai-evo/bin/ai-evo-skills runtime recipe plan acme-recipe-01-refine-github-issue --adapter <current-adapter>` and the received inputs. Follow `.ai-evo/docs/recipe-runtime.md`: advance with `runtime recipe advance`, execute only the resolved step, and preserve each result in full. Stop at the first error; on completion return the output unchanged.

If `worklog_session_name` or `worklog_session_input` is absent, resolve it before planning using the convention in the [recipe guide](../../../acme-recipes.md). Do not ask the developer for values deducible from phase context.

## Expected output

The `outputs.result` value defined in `recipe.yaml`, preserved in full in the session worklog.

## Constraints

Follow declared step inputs, order, and policy. Do not start the next phase automatically or retry failed remote writes.

## Success criteria

Planned steps finish without errors and the final checkpoint preserves the result in the requested session.

## Examples

```text
$acme-recipe-01-refine-github-issue
```
