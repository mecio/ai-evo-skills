---
name: acme-recipe-07-push-github-stack
description: Republish a verified local stack and reconfirm upstreams after checking remote refs.
metadata: { ai-evo-kind: recipe, ai-evo-version: "1.0" }
---

# Publish a GitHub stack

## Purpose

Republish an already verified branch chain and link each local branch to the matching remote ref with the same OID, without creating or updating pull requests.

## Interface

Inputs, steps, and outputs are defined in [recipe.yaml](recipe.yaml). See the [recipe guide](../../../acme-recipes.md) for attributes and phase transitions.

## Procedure

Use only after recipe 05 for a single issue or final stacked layer, or after recipe 06 for an epic. Recipe 04 has already saved each branch after its first commit. Explicit invocation of recipe 07 with `publication_authorized: "true"` authorizes final republication of the verified stack when needed. Before push, show the summary table required by directives and await confirmation for that command. Then verify remote refs and OIDs and reconfirm matching local upstreams. If push or verification fails, preserve evidence and do not retry or create pull requests.

Plan with `.ai-evo/bin/ai-evo-skills runtime recipe plan acme-recipe-07-push-github-stack --adapter <current-adapter>` and the received inputs. Follow `.ai-evo/docs/recipe-runtime.md`: advance with `runtime recipe advance`, execute only the resolved step, and preserve each result in full. Stop at the first error; on completion return the output unchanged.

## Expected output

The `outputs.result` value defined in `recipe.yaml`, preserved in full in the session worklog.

## Constraints

Do not run `gh stack submit`, `gh pr`, force push, sync, rebase, merge, or other remote operations beyond the authorized push. Do not publish without explicit authorization.

## Success criteria

The verified stack matches the remote and each configured local upstream points to its matching verified-OID remote ref.

## Examples

```text
$acme-recipe-07-push-github-stack publication_authorized="true"
```
