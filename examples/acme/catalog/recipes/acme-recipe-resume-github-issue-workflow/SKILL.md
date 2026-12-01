---
name: acme-recipe-resume-github-issue-workflow
description: Recover an issue's published branch and recalculate the next workflow step.
metadata: { ai-evo-kind: recipe, ai-evo-version: "1.0" }
---

# Resume a GitHub workflow

## Purpose

Resume an issue from a published checkpoint without requiring the developer to run the technical branch recovery command separately.

## Interface

Inputs, steps, and outputs are defined in [recipe.yaml](recipe.yaml). The only input is `issue`.

## Procedure

Start this recipe when the report returns `branch-recovery-required`. It runs `acme-cmd-prepare-git-recipe-branch`, reruns `acme-cmd-report-github-issue-workflow`, and returns its JSON unchanged. If trunk advanced, recovery still checks out the branch and the report returns `stack-rebase-required`. After manual rebase and push, the report returns `stack-republish-required`. Closing that state requires `publication_authorized: true`; this recipe records republication internally before rerunning the report.

This recipe is a bridge, not a sequential phase. It creates no worklog sessions or checkpoints and performs no rebase, merge, `gh stack sync`, push, or GitHub changes.

## Expected output

The next report JSON with a ready recipe, `stack-rebase-required`, or a blocking diagnosis.

## Constraints

Do not create worklog sessions or checkpoints or perform rebase, merge, `gh stack sync`, push, or GitHub changes.

## Success criteria

The published branch is available locally and output unambiguously identifies the next recipe, needed rebase, or blocking condition.

## Examples

```text
$acme-recipe-resume-github-issue-workflow issue="12603"
```
