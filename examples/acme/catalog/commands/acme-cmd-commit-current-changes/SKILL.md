---
name: acme-cmd-commit-current-changes
description: >-
  Apply a ready plan and create one local commit with exactly the current changes. Do not prepare the plan,
  change content, or verify stack structure.
metadata:
  ai-evo-kind: command
  ai-evo-version: "1.0"
  ai-evo-recipe-only: false
---

# Apply a planned commit

## Purpose

Create the commit described by a validated plan, failing if branch, OID, or changes no longer match.

## Interface

```yaml ai-evo-interface
output-schema: references/output.schema.json
execution-policy:
  workspace: read-write
  network: auto
  capabilities:
  - acme.git-commit
  deny-capabilities:
  - git.remote-write
  - github.remote-write
input-schema: references/input.schema.json
output-template: references/output.tpl.json
output-markdown: references/output.md.tpl
execution: references/execution.json
```

## Procedure

1. With a resolved handoff, perform step 2 onward directly. Otherwise plan the command and apply received mode, policy, inputs, and profile.
2. Require a plan matching `.ai-evo-prj/skills/catalog/commands/acme-cmd-prepare-commit-current-changes/references/output.schema.json`. Do not reconstruct missing fields. For `skipped`, return `status` and `reason` unchanged without writing.
3. For a ready plan, from the application root run `.ai-evo-prj/scripts/acme-git-local commit '<JSON>'`, passing the full plan as one quoted JSON data argument. Do not run `git add` or `git commit` directly or add helper options.
4. If `paths` is set, insert it into JSON as a list of unique repository-relative paths and update plan `files` to describe exactly that subset; the helper leaves other changes unstaged. The helper revalidates message, branch, OID, identity, paths, and hashes before touching the index. It stages only planned files, verifies staged content, and creates one commit with the approved message while running configured hooks. It offers no amend, push, Git configuration, or hook bypass.
5. Propagate output and errors unchanged. A failure after staging can leave local effects: retain diagnostics and check state before retrying, without reset or automatic second commit.
6. On success return the helper JSON with `status: committed`, `oid`, `branch`, and `issue`. Structural stack verification belongs to the next command.

## Expected output

Output matching [references/output.schema.json](references/output.schema.json). The engine extracts and validates one JSON document before delivery. Surrounding text around a single fenced block is accepted; multiple candidates, malformed JSON, or schema violations fail the step. Preserve native artifacts and diagnostics.

JSON with `status: committed` and the created OID, or the plan's `skipped` state.

## Constraints

- Do not reinterpret or update the plan during execution.
- Do not change file content or Git configuration.
- Before operations that rewrite messages, check `core.commentChar`. Report configurations that would remove `#<number>` subjects without changing them. The validator rejects lines beginning with the configured fixed comment character because Git would strip them during message cleanup.
- Do not amend, push, tag, branch, release, or bypass hooks.

## Success criteria

- The commit is created from exactly the state and content fixed in the plan.
- Git and hooks complete successfully.

## Examples

```text
$acme-cmd-commit-current-changes commit_plan="<ready JSON>"
```

### Validated completion

For current-AI execution, finalize the resolved plan and native output with
`runtime command finalize --plan plan.json --input native.stdout --artifacts-dir result-01`.
Return stdout only on exit 0; exit 3 is a pause. Preserve artifacts and never repeat
effects merely to correct formatting. Delegated execution finalizes automatically.
