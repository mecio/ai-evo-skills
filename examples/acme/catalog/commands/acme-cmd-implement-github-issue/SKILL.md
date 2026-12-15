---
name: acme-cmd-implement-github-issue
description: Implement an executable issue on a stacked Git branch with pre-tests, code changes, consolidation, and logical commits.
metadata:
  ai-evo-kind: command
  ai-evo-version: "1.0"
  ai-evo-recipe-only: false
---

# Implement a GitHub issue

## Purpose

Implement an executable issue on a stacked Git branch with pre-tests, code changes, consolidation, and logical commits.

## Interface

```yaml ai-evo-interface
output-schema: references/output.schema.json
execution-policy:
  workspace: read-write
  network: enabled
  capabilities:
  - acme.git-prepare-branch
  - acme.git-commit
  - github.auth-status
  - github.repo-view
  - github.issue-view
  deny-capabilities:
  - git.remote-write
  - github.remote-write
input-schema: references/input.schema.json
output-template: references/output.tpl.json
output-markdown: references/output.md.tpl
execution: references/execution.json
```

## Procedure

Read the named issue with `gh` and perform only previously described and approved work, pre-tests, changes, and consolidation tests. `base_branch` is always the stack trunk. When `previous_review` is set, read it only as context: close only findings named in `developer_instructions` or the layer body, and report verified but still open findings in `open_decisions`. When `layer` is set, validate its JSON: its `parent_branch` is the immediate parent and its `base_branch` must match the received trunk. Implement only that layer's `body`; create its branch with `gh stack add` using the suffix from `acme-git-stacked-branch-name --sequence <sequence> --item <title>`. `L0` starts at trunk; later layers start at their own `parent_branch`. Otherwise retain the existing `gh stack init` or `gh stack add` flow. From a clean worktree, perform pre-tests, code changes, and consolidation tests in that order. For tests crossing a driver, identifier, or model, use JsonDb with JSON fixtures when it supports the real query, avoiding stubs or mocks of those components. State limits for unsupported queries and isolate only that boundary. Create all and only necessary logical commits, each with a subject beginning `#<issue> `. Run planned suites, preserve evidence, and return branch, parent, ordered commits, tests, and limits; include `layer_id` for a layer. If the issue is ambiguous or needs work outside the description, stop and ask the developer one question at a time. Do not push, submit, or perform remote writes: recipe 04 delegates the initial push to a separate, verifiable command.

## Expected output

JSON matching [references/output.schema.json](references/output.schema.json) with branch coordinates, commits, tests, open decisions, limits, and a Markdown `report`. For a layer include `layer_id` and `sequence` equal to `layer.sequence`. For an issue without a layer, `sequence` may be omitted; publication records `0`.

## Constraints

Stay within approved work; do not push, submit, or write remotely.

## Success criteria

Pre-tests, changes, and consolidation have evidence and commits for the same issue.

## Examples

```text
$acme-cmd-implement-github-issue
```

### Validated completion

For current-AI execution, finalize the resolved plan and native output with
`runtime command finalize --plan plan.json --input native.stdout --artifacts-dir result-01`.
Return stdout only on exit 0; exit 3 is a pause. Preserve artifacts and never repeat
effects merely to correct formatting. Delegated execution finalizes automatically.
