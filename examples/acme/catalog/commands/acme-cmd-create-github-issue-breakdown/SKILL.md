---
name: acme-cmd-create-github-issue-breakdown
description: Apply an epic label and create GitHub sub-issues from an approved, authorized breakdown.
metadata:
  ai-evo-kind: command
  ai-evo-version: "1.0"
  ai-evo-recipe-only: false
---

# Create a GitHub issue breakdown

## Purpose

Apply an epic label and create GitHub sub-issues from an approved, authorized breakdown.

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

For `mode: single`, return a map without changing GitHub. For `mode: stacked`, make no GitHub calls and return a map with `parent_issue` and `layers`. Each layer retains `id`, `title`, `body`, `dependencies`, numeric `sequence` order, and any `existing_branch`.

For `mode: epic`, require `remote_authorized: true` and resolve `<owner>/<repo>` only with `.ai-evo/bin/ai-evo-github-read repo-view`, never from Git remote. Read `gh api repos/<owner>/<repo>/labels/epic` to verify the label exists. Before each remote write, display the directive-required table with target, command, remote effect, affected data or metadata, and possible recovery, then await explicit confirmation for that command alone.

Apply the label without removing existing labels:

```bash
gh api -X POST repos/<owner>/<repo>/issues/<n>/labels -f "labels[]=epic"
```

For each item in dependency order, write approved title and body to private temporary files, for example using `umask 077` and `mktemp`; never pass them inline. Write the title without a final newline, for example `printf '%s' "<title>" > <title-file>`. Show a table and obtain confirmation before issue creation:

```bash
gh api -X POST repos/<owner>/<repo>/issues -F title=@<title-file> -F body=@<body-file>
```

Keep both `number` and `id` from the response: `id` is the internal identifier, not the issue number. Show another table and obtain new confirmation before linking the issue to its parent:

```bash
gh api -X POST repos/<owner>/<repo>/issues/<parent>/sub_issues -F sub_issue_id=<id>
```

Include references to already created dependencies in the body. If linking fails, report the created but unlinked issue without automatic retry. Finally reread `gh api repos/<owner>/<repo>/issues/<parent>/sub_issues` and verify the list. Never automatically repeat a failed remote write.

## Expected output

A JSON map with number and URL of the parent issue and created sub-issues, matching `references/output.schema.json` exactly.

## Constraints

Do not change GitHub in `single` or `stacked` mode or automatically retry failed writes.

## Success criteria

Every created sub-issue matches an approved item and preserves its dependencies.

## Examples

```text
$acme-cmd-create-github-issue-breakdown
```

### Validated completion

For current-AI execution, finalize the resolved plan and native output with
`runtime command finalize --plan plan.json --input native.stdout --artifacts-dir result-01`.
Return stdout only on exit 0; exit 3 is a pause. Preserve artifacts and never repeat
effects merely to correct formatting. Delegated execution finalizes automatically.
