---
name: acme-cmd-submit-github-stack-prs
description: Create or update draft pull requests for a published stack and synchronize their titles and descriptions with completed work.
metadata:
  ai-evo-kind: command
  ai-evo-version: "1.0"
  ai-evo-recipe-only: false
---

# Submit GitHub stack pull requests

## Purpose

Create or update linked pull requests for a published stack, keep them all in draft, and describe each layer's actual changes and checks.

## Interface

```yaml ai-evo-interface
execution-policy:
  workspace: read-write
  network: enabled
  capabilities:
  - git.remote-write
  - github.remote-write
input-schema: references/input.schema.json
output-schema: references/output.schema.json
output-template: references/output.tpl.json
output-markdown: references/output.md.tpl
execution: references/execution.json
```

## Procedure

1. Accept `submit_authorized` only when literally `true`; otherwise stop without remote operations. Check `publication_report`, `verification_report`, clean worktree, active local stack, and every branch upstream. Do not infer an alternative stack or repository.
2. Before `gh stack submit --auto`, show the directive-required table with repository, branches, command, PRs that may be created or updated, effect, and possible recovery. Await explicit confirmation for this submit alone. Use `--auto` to avoid an interactive editor and create new PRs as drafts; do not use `--open`. Record any already open PR per branch before submit: the command creates missing PRs, updates existing ones, and links stack bases. The difference distinguishes new publication from update.
3. Resolve `<owner>/<repo>` once with `.ai-evo/bin/ai-evo-github-read repo-view`; do not derive it from Git remote. For each stack branch, find exactly one open PR with `gh pr list --head <branch> --state open`; stop on zero or ambiguity. Before any `gh pr ready <url> --undo`, show a new table and await explicit confirmation for that draft conversion alone. If this command fails with the GraphQL Projects (classic) error, document `gh api graphql` with `convertPullRequestToDraft` as an alternative in the report, without running it automatically.
4. As soon as a remote reread confirms a PR that did not exist before submit, if the active handoff has `activity.note_context`, record a best-effort local note with a structured URL:

   ```bash
   .ai-evo/bin/ai-evo-skills work activity note \
     --context '<note_context>' \
     --note-id 'pull-request-<number>-published' \
     --status completed \
     --message 'Pull request #<number> published' \
     --pull-request-url 'https://github.com/<owner>/<repo>/pull/<number>'
   ```

   Use the number and canonical URL just reread from GitHub. The same `note-id` makes resumption idempotent. Do not emit this note for an existing PR that was only updated. Missing activity context or an observational error does not change submit outcome; report diagnostics without repeating the remote write.
5. Generate each title and description from local facts for that layer alone by comparing `parent..branch`. The title concisely summarizes layer commits and retains the issue number when present. The Markdown description contains `## What changes` with observed changes, `## Verification` with report evidence, and `## Stack` with branch and base. Do not claim unproven tests, issues, or behavior. Do not include tokens, credentials, conversation instructions, or full diffs.
6. Write each title and body to private temporary files, for example with `umask 077` and `mktemp`; never pass them inline. Write title without a final newline, for example `printf '%s' "<title>" > <title-file>`. Before each PATCH, show a new table with target, command, remote effect, affected data or metadata, and possible recovery; include URL, title, and description summary. Await explicit confirmation for that command alone, then run only:

   ```bash
   gh api -X PATCH repos/<owner>/<repo>/pulls/<n> -F title=@<title-file> -F body=@<body-file>
   ```

   The PATCH contains only `title` and `body`. After each successful PATCH, reread `gh api repos/<owner>/<repo>/pulls/<n>` and verify `title`, `body`, `draft`, and `base.ref` against expected values. Report resulting URL, draft state, title, and base. If submit, PATCH, or reread fails, retain diagnostics and do not retry automatically.

## Expected output

A report of every stack PR with URL, branch, base, draft state, applied title and description, and evidence used to compose them.

## Constraints

- Use `gh stack submit --auto`, never `--open` or interactive submit.
- Every created or updated PR must be draft.
- Change only title, description, and draft state of PRs in the active stack.
- Do not add reviewers, assignees, labels, milestones, comments, approvals, or merges.

## Success criteria

Every stack branch has exactly one open draft pull request linked to the correct parent, with metadata derived from its incremental diff and verification evidence. Each PR created in this run produces exactly one local note with its canonical URL for the Discord publisher when activity context is available.

## Examples

```text
$acme-cmd-submit-github-stack-prs submit_authorized="true"
```

### Validated completion

For current-AI execution, finalize the resolved plan and native output with
`runtime command finalize --plan plan.json --input native.stdout --artifacts-dir result-01`.
Return stdout only on exit 0; exit 3 is a pause. Preserve artifacts and never repeat
effects merely to correct formatting. Delegated execution finalizes automatically.
