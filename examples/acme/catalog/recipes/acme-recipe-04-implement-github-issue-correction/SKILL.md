---
name: acme-recipe-04-implement-github-issue-correction
description: Correct an unpublished or reviewed-and-published local implementation with additional commits.
metadata:
  ai-evo-kind: recipe
  ai-evo-version: "1.0"
---

# Correct a local GitHub issue implementation

## Purpose

Correct a committed implementation before publication or after review of the current published OID without reusing the native Claude session.

## Interface

Inputs, steps, and outputs are defined in [recipe.yaml](recipe.yaml). See the [recipe guide](../../../acme-recipes.md) for sessions and phase transitions.

## Procedure

The resolver proposes this after a successful `implement_issue` checkpoint without `publish_branch`, or after a completed phase 05 review of the current published OID, and only when the developer supplies nonempty `correction_instructions`. In the latter case it updates the implementation report to current history and links the review in `source_review`. The recipe opens an independent session, records an incomplete checkpoint, publishes the branch by fast-forward push, and preserves the new `remote_oid` in the final result. It does not alter the original phase 04 session's plan or journal.

Plan with `.ai-evo/bin/ai-evo-skills runtime recipe plan acme-recipe-04-implement-github-issue-correction --adapter <current-adapter>` and resolved inputs. Follow `.ai-evo/docs/recipe-runtime.md`: advance only the resolved step and stop at the first error. Push is confined to `publish_branch`.

## Expected output

The `outputs.result` value from `recipe.yaml`: an updated implementation report with every branch commit relative to the parent and clearly distinguished corrections.

## Constraints

Do not run `gh stack init`, `gh stack add`, rebase, or amend. Do not write remotely outside `publish_branch`.

## Success criteria

The final checkpoint preserves an implementation-contract report with all branch commits and distinguishable corrections.

## Examples

```text
$acme-recipe-04-implement-github-issue-correction correction_instructions="Fix the test with JsonDb."
```
