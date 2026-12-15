---
name: acme-cmd-rebase-git-stack
description: Simulate or, with explicit authorization, rebase and republish a stack after remote trunk advances.
metadata: { ai-evo-kind: command, ai-evo-version: "1.0", ai-evo-recipe-only: false }
---

# Rebase a published Git stack

## Purpose

Handle `stack-rebase-required` caused by trunk advancement or a published correction to an intermediate layer in a verifiable way. The command supports rebase only without conflicts and while preserving exactly the `git patch-id --stable` sequence.

## Interface

```yaml ai-evo-interface
output-schema: references/output.schema.json
execution-policy:
  workspace: read-write
  network: enabled
  capabilities:
  - acme.git-stack-rebase
  - git.remote-write
  deny-capabilities:
  - github.remote-write
input-schema: references/input.schema.json
output-template: references/output.tpl.json
output-markdown: references/output.md.tpl
execution: references/execution.json
```

## Procedure

Run `.ai-evo-prj/scripts/acme-rebase-git-stack rebase '<JSON>'` with `issue` and `publication_authorized`. The value may be a boolean or the literal string `"true"` or `"false"`.

The command first refreshes stack remote-tracking refs and reruns the report. If the report does not require rebase, return it unchanged. For a corrected intermediate layer, rebase only the named child and its descendants, using the parent's remote OID recorded by the child as the old base.

With `publication_authorized=false`, create a temporary detached worktree, simulate a cascading rebase, and verify linearity, subjects, and patch IDs. Remove the worktree and return `stack-rebase-simulated`; do not move branches, change developer worktrees, or write remote refs. The initial fetch may update remote-tracking refs and simulation may create unreachable Git objects.

With `publication_authorized=true`, repeat the checks, recheck local state and remote refs, then perform one `git push --atomic` with a lease for each affected layer. Only after a verified push, advance local trunk when needed and align local branches and their worktrees. Do not create merge commits, change pull requests, or write the worklog; `acme-cmd-republish-rebased-git-stack` records republication.

## Expected output

JSON matching `references/output.schema.json`: workflow report, simulation, conflict, or blocking diagnostics. A `core.commentChar` other than `;` appears in `warnings` and is not changed.

## Constraints

Push requires `publication_authorized` literally true. Do not run `gh stack push`, `gh stack sync`, submit, remote merge, or PR changes. The only allowed merge is `git merge --ff-only` in a clean trunk worktree after authorized push, and it must fast-forward.

Stop on conflicts, changed patch IDs, local divergence, or a failed lease. If the remote accepts the push but local alignment fails, do not roll back remotely; report OIDs and recovery commands for use only after rechecking state.

If descendant rebase conflicts, return `stack-rebase-conflict` with layer, commit, and files. Resolution is manual and can be recorded by the republication command with its explicit flag. Interruption after push and before alignment may leave local refs at old OIDs. A later simulation may predict different OIDs because of committer dates while preserving patch IDs. Trunk fast-forward may update a clean worktree separate from stack worktrees, but only after authorized push.

## Success criteria

Simulation changes no branch, worktree, or remote ref. Authorized execution atomically publishes all affected layers, aligns local trunk and branches, and produces a `stack-republish-required` report.

## Examples

```text
$acme-cmd-rebase-git-stack issue="12724" publication_authorized="false"
$acme-cmd-rebase-git-stack issue="12724" publication_authorized="true"
```

### Validated completion

For current-AI execution, finalize the resolved plan and native output with
`runtime command finalize --plan plan.json --input native.stdout --artifacts-dir result-01`.
Return stdout only on exit 0; exit 3 is a pause. Preserve artifacts and never repeat
effects merely to correct formatting. Delegated execution finalizes automatically.
