---
name: acme-recipe-08-submit-github-stack
description: Create or update linked draft pull requests for a published stack and synchronize their metadata.
metadata: { ai-evo-kind: recipe, ai-evo-version: "1.0" }
---

# Submit GitHub stack pull requests

## Purpose

Create or update linked pull requests after publication and upstream configuration, keep all in draft, and update titles and descriptions from work actually performed.

## Interface

Inputs, steps, and outputs are defined in [recipe.yaml](recipe.yaml). See the [recipe guide](../../../acme-recipes.md) for attributes and phase transitions.

## Procedure

Use only after successful recipe 07. Explicit recipe invocation with `submit_authorized: "true"` authorizes only creation or updates of pull requests for the active stack. The step runs `gh stack submit --auto`: new PRs are created as drafts without an interactive editor, and already open PRs are converted to draft if needed. Before submit, draft conversion, or a PR edit, show a summary table and await confirmation for that remote command alone. Update each layer's title and description from its incremental diff and verification evidence without changing other GitHub metadata.

Plan with `.ai-evo/bin/ai-evo-skills runtime recipe plan acme-recipe-08-submit-github-stack --adapter <current-adapter>` and the received inputs. Follow `.ai-evo/docs/recipe-runtime.md`: advance with `runtime recipe advance`, execute only the resolved step, and preserve each result in full. Stop at the first error; on completion return the output unchanged.

## Expected output

The `outputs.result` value defined in `recipe.yaml`, preserved in full in the session worklog.

## Constraints

Do not open PRs as ready for review, add reviewers or comments, or merge, rebase, sync, or force push. Do not create or update PRs without explicit authorization.

## Success criteria

Each stack branch has a linked draft pull request whose title and description reflect its verified work.

## Examples

```text
$acme-recipe-08-submit-github-stack submit_authorized="true"
```
