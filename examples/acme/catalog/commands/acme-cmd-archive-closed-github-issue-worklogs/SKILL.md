---
name: acme-cmd-archive-closed-github-issue-worklogs
description: Check local-worklog issues on GitHub and archive directories for closed issues.
metadata: { ai-evo-kind: command, ai-evo-version: "1.0", ai-evo-recipe-only: false }
---

# Archive closed issue worklogs

## Purpose

Move main worklogs for closed GitHub issues with no active local work under `.ai-evo-work/archive/`, retaining their complete history for inspection.

## Interface

```yaml ai-evo-interface
output-schema: references/output.schema.json
execution-policy:
  workspace: read-write
  network: enabled
  capabilities:
  - acme.github-issue-worklogs-archive
input-schema: references/input.schema.json
output-template: references/output.tpl.json
output-markdown: references/output.md.tpl
execution: references/execution.json
```

## Procedure

From the application checkout, run `.ai-evo-prj/scripts/acme-archive-closed-github-issue-worklogs archive` with one JSON object containing `dry_run`. The helper considers only canonical top-level `.ai-evo-work/issue-<number>` directories, reads each issue's state with `gh` in the same repository, and plans all moves before changing the worklog. If a root contains sub-issues under any `attempt-*/subissues/issue-<number>`, a closed parent is archivable only when every distinct sub-issue is also `CLOSED`. With `dry_run: false`, move each eligible root to `.ai-evo-work/archive/issue-<number>`. Keep open main issues and epics with open sub-issues in place.

GitHub reads do not hold the global worklog lock and have a 20-second timeout per issue. Before reading, the helper snapshots local paths and metadata. Just before moving, it briefly acquires the shared lock and refuses the operation if the snapshot changed. If GitHub reports an issue closed but local sessions or supervisor remain `active`, keep the root in place with reason `active-worklog` and report coordinates in `local_blockers`. Never alter session, assignment, or supervisor-run state; its owner must explicitly finish or interrupt it before retrying archival.

Do not examine `issue-pending*` roots or archived content. Nested sub-issues are checked as a condition of the epic root, not moved separately. If a GitHub read fails, a path is a symlink, or a destination already exists, stop before moving directories. Each rename is atomic; if a later move fails, the helper attempts rollback of earlier moves.

## Expected output

JSON with `dry-run` or `archived` status, aggregate counts, and one entry per main issue including GitHub state, checked sub-issues, any open sub-issues, reason, action, source, and destination.

## Constraints

- Do not delete or change worklog content.
- Do not change issues, branches, pull requests, or other remote data.
- Do not overwrite an existing archive directory.
- Do not move directories when `dry_run` is omitted or true.
- Do not archive worklogs that changed during remote verification or still have active local work.

## Success criteria

Every top-level issue was checked. In apply mode, closed issues without open sub-issues or active local work are under `archive`; others remain at the root with an explicit reason.

## Examples

```text
/acme-cmd-archive-closed-github-issue-worklogs dry_run="true"

/acme-cmd-archive-closed-github-issue-worklogs dry_run="false"
```

### Validated completion

For current-AI execution, finalize the resolved plan and native output with
`runtime command finalize --plan plan.json --input native.stdout --artifacts-dir result-01`.
Return stdout only on exit 0; exit 3 is a pause. Preserve artifacts and never repeat
effects merely to correct formatting. Delegated execution finalizes automatically.
