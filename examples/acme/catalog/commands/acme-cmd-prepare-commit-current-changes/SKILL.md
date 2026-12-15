---
name: acme-cmd-prepare-commit-current-changes
description: >-
  Prepare and validate one commit plan for all current local changes. Read only; do not change the index or commit.
metadata:
  ai-evo-kind: command
  ai-evo-version: "1.0"
  ai-evo-recipe-only: false
---

# Prepare a commit of current changes

## Purpose

Fix branch, initial OID, files, content, and message for the commit command to apply without reinterpreting changes.

## Interface

```yaml ai-evo-interface
output-schema: references/output.schema.json
execution-policy:
  workspace: read-write
  network: auto
  capabilities:
  - acme.git-inspect
  - acme.git-validate-message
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
2. From the application root, run `.ai-evo-prj/scripts/acme-git-local inspect`. The helper reads branch, OID, Git identity, and changed or untracked files with hashes; it excludes ignored files and rejects changed submodules. Read diffs and history through the permitted Git read wrapper, not generic Bash.
3. If `work_specification` is set, require `ready` status and derive the issue; if `issue` is also set, require a match. Accept a positive integer with optional `#`; when absent, derive it from the branch only if unambiguous. Do not reconstruct missing identity or state.
4. With no changes, return only `status: skipped` and `reason`, and only with `allow_no_changes=true`; otherwise fail. Examine the full diff and prepare an English subject `#<number> <title>` of at most 72 characters and a body covering every file, without trailers, signatures, or AI attribution.
5. Run `.ai-evo-prj/scripts/acme-git-local validate-message '<JSON>'` with only positive integer `issue` and full `message` as one quoted JSON data argument. The helper validates in memory without temporary files or a commit. Propagate errors; do not bypass the validator.
6. Return `status: ready`, `issue`, unchanged snapshot fields `branch`, `initial_oid`, `git_identity`, and `files`, followed by `summary`, `risks`, `missing_verifications`, and the validated `message`. Each file has `path`, `change` (`added`, `modified`, `deleted`), and content `sha256`; deletions have null hash. Renames are a deletion plus addition. Do not change index, files, or configuration.

## Expected output

Output matching [references/output.schema.json](references/output.schema.json). The engine extracts and validates one JSON document before delivery. Surrounding text around a single fenced block is accepted; multiple candidates, malformed JSON, or schema violations fail the step. Preserve native artifacts and diagnostics.

A self-contained JSON plan with `status: ready`, or `status: skipped` only when authorized and no changes exist.

## Constraints

- Include all and only inventoried local changes.
- Do not change the index, files, or Git configuration.
- Do not request approval; the recipe decides whether and when to apply the plan.

## Success criteria

- The plan unambiguously identifies initial state, content, and commit message.
- The message meets issue, language, length, and no-AI-attribution rules.

## Examples

```text
$acme-cmd-prepare-commit-current-changes issue="1234" allow_no_changes="false"
```

### Validated completion

For current-AI execution, finalize the resolved plan and native output with
`runtime command finalize --plan plan.json --input native.stdout --artifacts-dir result-01`.
Return stdout only on exit 0; exit 3 is a pause. Preserve artifacts and never repeat
effects merely to correct formatting. Delegated execution finalizes automatically.
