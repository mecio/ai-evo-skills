---
name: acme-recipe-00-design-github-issue
description: Design and create an issue through a direct recipe with explicit developer approval.
metadata: { ai-evo-kind: recipe, ai-evo-version: "1.0" }
---

# Design and create a GitHub issue

## Purpose

Design an issue in a direct AI command and create it on GitHub only after explicit developer approval.

## Interface

Inputs, steps, and outputs are defined in [recipe.yaml](recipe.yaml). See the [recipe guide](../../../acme-recipes.md) for attributes and phase transitions.

## Procedure

Use this direct recipe at the start of the flow. Its `design_issue` command holds the AI dialogue, proposes title and description, obtains text approval, then separate explicit authorization for remote creation. These approvals are inside that command, not managed conversation turns. The recipe has no `dialogue` area or `conversation_phase` input, so it is not a target for `handoffs.issue_creation` or `!new-issue`. The recipe returns the new issue number and URL; it does not analyze code, create branches, or change the worktree. Its session uses `issue-pending` only until planning recipe 01 or 02; the verified resolver then promotes it to `issue-<number>/attempt-01/00-design-attempt-<nn>`. If another pending creation exists, use the first free `issue-pending-<n>` root with `n >= 2`.

Plan with `.ai-evo/bin/ai-evo-skills runtime recipe plan acme-recipe-00-design-github-issue --adapter <current-adapter>` and the received inputs. Follow `.ai-evo/docs/recipe-runtime.md`: advance with `runtime recipe advance`, execute only the resolved step, and preserve each result in full. Stop at the first error; on completion return the output unchanged.

If `worklog_session_name` or `worklog_session_input` is absent, resolve it before planning using the convention in the [recipe guide](../../../acme-recipes.md). Do not ask the developer for values deducible from phase context.

## Expected output

The `outputs.result` value defined in `recipe.yaml`, preserved in full in the session worklog.

## Constraints

Follow declared step inputs, order, and policy. Do not start the next phase automatically or retry failed remote writes.

## Success criteria

Planned steps finish without errors and the final checkpoint preserves the result in the requested session.

## Examples

```text
$acme-recipe-00-design-github-issue
```
