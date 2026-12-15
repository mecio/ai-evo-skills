---
name: acme-cmd-adopt-github-issue-layer
description: Verify and adopt an already implemented local stacked layer into the worklog.
metadata:
  ai-evo-kind: command
  ai-evo-version: "1.0"
  ai-evo-recipe-only: false
---

# Adopt an existing GitHub issue layer

## Purpose

Verify an already implemented stacked layer and produce evidence for a phase 04 checkpoint.

## Interface

```yaml ai-evo-interface
output-schema: references/output.schema.json
execution-policy:
  workspace: read-write
  network: disabled
  deny-capabilities:
  - git.remote-write
  - github.remote-write
input-schema: references/input.schema.json
output-template: references/output.tpl.json
output-markdown: references/output.md.tpl
execution: references/execution.json
```

## Procedure

Require explicit developer confirmation before adoption. From a clean worktree, verify without writing that the branch and its parent exist in the local stack, the trunk is consistent, and `parent..branch` contains at least one commit whose subject begins `#<issue> `. Do not create branches, commits, pushes, or GitHub resources. Return JSON with `origin: "pre-existing"`, `layer_id`, `branch`, `parent_branch`, `base_branch`, and the verified commits. The calling recipe records the result as a complete phase 04 checkpoint.

## Expected output

JSON matching [references/output.schema.json](references/output.schema.json), with layer coordinates and all verified commits.

## Constraints

Do not modify Git or GitHub. Adoption requires explicit developer approval and a clean worktree.

## Success criteria

The branch, parent, trunk, and at least one issue commit are verified so the recipe can save the complete phase 04 checkpoint.

## Examples

```text
$acme-cmd-adopt-github-issue-layer issue="12549" layer='<layer L0>' branch=".../00_countryresolution"
```

### Validated completion

For current-AI execution, finalize the resolved plan and native output with
`runtime command finalize --plan plan.json --input native.stdout --artifacts-dir result-01`.
Return stdout only on exit 0; exit 3 is a pause. Preserve artifacts and never repeat
effects merely to correct formatting. Delegated execution finalizes automatically.
