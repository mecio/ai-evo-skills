---
name: acme-cmd-configure-git-stack-upstreams
description: Verify remote refs and OIDs of a newly published stack and configure matching local upstreams.
metadata:
  ai-evo-kind: command
  ai-evo-version: "1.0"
  ai-evo-recipe-only: false
---

# Configure Git stack upstreams

## Purpose

Link each published local branch to its matching remote branch only after verifying that their OIDs match.

## Interface

```yaml ai-evo-interface
execution-policy:
  workspace: read-write
  network: enabled
input-schema: references/input.schema.json
output-schema: references/output.schema.json
output-template: references/output.tpl.json
output-markdown: references/output.md.tpl
execution: references/execution.json
```

## Procedure

1. Require a successful `publication_report`, a clean worktree, an active local stack, and `ensure_upstream_after_publish: true` in `skills/config/acme-git-branches.yaml`. If the flag is `false`, return `skipped: upstream-not-required` without changing Git configuration.
2. Read `stack_remote` from the same configuration; do not infer it from the current branch. Create a private temporary directory under `/tmp` and generate a manifest with `.ai-evo-prj/scripts/acme-git-stack-upstreams inspect --remote <stack_remote> --output <manifest>`.
3. Check every manifest entry: the remote ref must exist and its OID must match the local OID. If any entry is ineligible, do not invoke `apply`; report the manifest and stop without partially configured upstreams.
4. Run `.ai-evo-prj/scripts/acme-git-stack-upstreams apply --manifest <manifest>`. The helper rechecks stack, remote URL, and OIDs before setting `branch.<name>.remote` and `branch.<name>.merge`.
5. Report the inspection manifest, application result, and final upstream for every branch. On failure, retain diagnostics and do not automatically repeat the push or application.

## Expected output

A report of remote, inspected branches, local and remote OIDs, configured upstreams, or the reason for skipping or failure.

## Constraints

- Do not push, submit, create pull requests, rebase, or merge.
- Do not configure an upstream when the remote ref and local OID differ.
- Do not change the remote, branch names, or stack metadata.

## Success criteria

Each published stack branch tracks only its verified matching branch on the configured `stack_remote`.

## Examples

```text
$acme-cmd-configure-git-stack-upstreams publication_report="<successful push>"
```

### Validated completion

For current-AI execution, finalize the resolved plan and native output with
`runtime command finalize --plan plan.json --input native.stdout --artifacts-dir result-01`.
Return stdout only on exit 0; exit 3 is a pause. Preserve artifacts and never repeat
effects merely to correct formatting. Delegated execution finalizes automatically.
