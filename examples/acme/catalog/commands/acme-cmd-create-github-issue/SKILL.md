---
name: acme-cmd-create-github-issue
description: Create a GitHub issue exactly from the draft approved and authorized by the developer.
metadata:
  ai-evo-kind: command
  ai-evo-version: "1.0"
  ai-evo-recipe-only: false
---

# Create a GitHub issue

## Purpose

Create a GitHub issue exactly from the draft approved and authorized by the developer.

## Interface

```yaml ai-evo-interface
output-schema: references/output.schema.json
execution-policy:
  workspace: read-write
  network: enabled
  capabilities:
  - github.remote-write
input-schema: references/input.schema.json
output-template: references/output.tpl.json
output-markdown: references/output.md.tpl
execution: references/execution.json
```

## Procedure

1. Validate `issue_draft` against the design schema. Require `creation_authorized: true`; do not fill missing fields or change the title or body.
2. From the repository root, run `gh issue create` exactly once, passing the approved title and body literally as data arguments, without an editor, prompt, template, assignees, labels, or other metadata.
3. Keep the URL returned by GitHub and derive the issue number. If the call fails, report diagnostics and any URL returned; do not retry creation automatically.
4. Return only schema-valid JSON.

## Expected output

JSON with the created issue number and URL, matching `references/output.schema.json` exactly.

## Constraints

- Create only one issue in the current repository.
- Do not change existing issues, pull requests, branches, files, or Git configuration.
- Authorization applies only to the title and description in the received draft.

## Success criteria

Exactly one issue is created with the approved title and body; its number and URL come from GitHub's response.

## Examples

```text
$acme-cmd-create-github-issue
```

### Validated completion

For current-AI execution, finalize the resolved plan and native output with
`runtime command finalize --plan plan.json --input native.stdout --artifacts-dir result-01`.
Return stdout only on exit 0; exit 3 is a pause. Preserve artifacts and never repeat
effects merely to correct formatting. Delegated execution finalizes automatically.
