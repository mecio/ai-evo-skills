# Acme workflow catalog

This is a copyable GitHub delivery workflow modeled on a production catalog. `acme` is a placeholder namespace;
replace it consistently when adopting the catalog. Each recipe defaults to the invoking AI through
`command_executor=current`; pass an installed adapter ID to select AI and GitHub steps. Explicit script commands run directly in the core; checkpoint recording uses its host handler.
Legacy AI procedures that invoke other helpers still use their declared capability-scoped adapter.

## Install the catalog

Run from the application repository root, with the engine checkout linked as `.ai-evo`.

```bash
# The core environment must already be installed. No network or dependency installation is performed.
.ai-evo/examples/acme/install --project-root "$PWD"
```

The installer initializes both adapters, copies the example catalog/configuration and conversation
mappings, validates, runs `workspace setup`, and publishes native links. Repeating it is a no-op;
customized destination files are rejected before catalog copying. It is an installer for a fresh
example, not an upgrade/merge tool for an adopted project. Existing user entrypoints are preserved
by `workspace init`. To install without an existing `.ai-evo` link, invoke the script by its absolute path.


Before running a recipe, replace every placeholder in `acme-worktrees.yaml` and `acme-git-branches.yaml` with the
project's worktree roots, runtime and lint commands, branch strategy and stack tool. The helpers are copied as a starting
implementation; validate their behavior against the repository before allowing commits, pushes or pull requests.
The Codex broker maps remote publication to `acme-gated-github-effect`. This example helper rejects every
remote effect until the adopting project implements and reviews its own guarded push and PR operations.
The complete legacy workflow still includes AI procedures with capability-scoped helpers on Claude.
The direct script/host subset and local acceptance recipe work with either Codex or Claude without launching either client.
For machine-specific worktree roots, copy `acme-worktrees.local.tpl.yaml` to
`.ai-evo-prj/acme-worktrees.local.yaml`, add the destination to the application `.gitignore`, and set only the
values that differ locally. `acme-worktree-context` merges this ignored file over the shared configuration.

## Workflow

The catalog contains 50 commands and 15 recipes. Recipe steps call specific operations and record immutable
worklog checkpoints; there is no generic workflow-phase command.

| Phase | Recipe | Outcome |
|---|---|---|
| 00 | `acme-recipe-00-design-github-issue` | Direct AI dialogue and approved issue creation. |
| 01 | `acme-recipe-01-refine-github-issue` | Refined requirements. |
| 02 | `acme-recipe-02-analyze-github-issue-code` | Evidence-backed code analysis. |
| 03 | `acme-recipe-03-breakdown-github-issue` | Work-item or stacked-work plan. |
| 03 | `acme-recipe-03-breakdown-github-issue-local` | Local-only breakdown without GitHub writes. |
| 04 | `acme-recipe-04-adopt-github-issue-layer` | Approved adoption of an existing layer. |
| 04 | `acme-recipe-04-implement-github-issue` | Implemented work item and local evidence. |
| 04 | `acme-recipe-04-implement-github-issue-correction` | Correction of an unpublished implementation. |
| 05 | `acme-recipe-05-review-github-issue` | Review and branch verification. |
| 06 | `acme-recipe-06-verify-github-epic-stack` | Epic-level completion evidence. |
| 07 | `acme-recipe-07-push-github-stack` | Authorized publication report. |
| 08 | `acme-recipe-08-submit-github-stack` | Authorized pull-request submission. |
| bridge | `acme-recipe-rebase-and-republish-github-stack` | Atomic stack rebase and authorized republication. |
| bridge | `acme-recipe-resume-github-issue-workflow` | Recover a published branch and resolve the next workflow action. |

Start with phase 00. Each later recipe receives its issue, worklog session and immutable input from the previous
checkpoint through `acme-cmd-report-github-issue-workflow`. Review the resolved input and invoke only the next
appropriate phase. Phases 07 and 08 require explicit publication authorization.
The bundled 00 is a direct recipe: its design command collects both approvals within one AI invocation. It does
not implement managed conversation turns, so the example routing intentionally omits `handoffs.issue_creation`.
Do not expose it through `!new-issue` until the [managed creation adoption checklist](recipe-00-adoption.md)
is implemented and tested. The core's shared `RecipeEntry` and declared area coordinator still apply to this
direct recipe when it is planned from CLI, Codex or Claude.
When the resolver reports `branch-recovery-required`, run the bridge recipe. If the trunk advanced after the
recorded publication, it returns `stack-rebase-required` and recommends the rebase bridge, including when a
corrected intermediate layer requires only its descendants to be rewritten. First run it in simulation mode;
only an explicitly authorized execution may atomically update
the remote stack. The recipe verifies patch equivalence, records the new remote OIDs and allows the workflow to
resume.

The example also includes optional operational helpers: isolated issue workspaces, archival of closed issue
worklogs and policy-driven supervision up to a local result or draft PRs. They remain separate from the core
recipes so projects can adopt them independently. See [post-workflow publishers](post-workflow-publishers.md) for
the contract of optional reports, indexes or deployment triggers that run after a verified outcome.
`acme-cmd-squash-git-stack-preview` creates a temporary, local one-commit view for review without checking it out
or changing the workflow. `acme-cmd-abandon-github-issue-session` terminally closes a local-only active session;
it refuses sessions that already produced remote effects.

`acme-recipes.md` describes the worklog layout and recovery rules. The [authoring guide](../../docs/authoring.md)
describes command and recipe contracts, while [command scripts](../../docs/command-scripts.md) covers helper
ownership and verification.

## Why use recipes and commands

Use a direct prompt for exploration or a one-off fix. Recipes become useful when work changes a repository or
GitHub: they make the approved scope, immutable inputs, checkpoints, tests, publication and recovery evidence
explicit. Commands keep each operation small and verifiable, so another agent can resume from the recorded state
without reconstructing it from conversation history.

## Project conversation

The catalog install above creates the `.ai-evo-prj` layout, including the read-only
issue discussion command, supervisor and a conservative context probe. Start from the
[conversation index example](conversation-routing.example.yaml):

```bash
cp .ai-evo/examples/acme/conversation-routing.example.yaml .ai-evo-prj/skills/config/conversation-routing.yaml
cp .ai-evo/examples/acme/progression.example.yaml .ai-evo-prj/skills/config/progression.yaml
```

The probe makes only the primary Git checkout eligible, and only while `HEAD` is the
`current_trunk` branch in `skills/config/acme-worktrees.yaml` (or its local override).
Run setup and the bridge from that primary checkout.
It returns no automatic issue evidence, so the Assignee selects `primary` with
`!context primary` once per issue. A linked worktree, detached HEAD or a different
branch is ineligible. Adapt the probe if the project needs more than one eligible
coordinator checkout or verified migration from existing issue worklogs. See the
[context protocol](../../docs/conversation-channels.md#context-selection).

`acme-cmd-discuss-github-issue`, `acme-cmd-supervise-github-issue-workflow`, and
`scripts/acme-supervisor-github-issue-workflow` already exist in this example. The
optional `acme-cmd-discuss-project` also exists: uncomment `commands.project_discussion`
in the index to enable `issue-project`. Setup will ask for the project repository and
create or recover its Discord thread. Use `work conversations cli --project` for terminal
access.

The index maps `!plan-info` to
`acme-cmd-report-github-issue-implementation-plan`. This read-only command reports
the latest attempt's completed phase 03 breakdown, or labels a completed phase 02
analysis as `analysis-only`; it does not run the workflow resolver. Projects can replace
`handoffs.implementation_plan` with the exact name of another command or recipe and
the corresponding `kind: cmd` or `kind: recipe`. `!<catalog-skill-name>` needs no
mapping: it resolves the exact name from `catalog/commands`, `catalog/recipes`, or `custom/recipes`. Other bridge
requests use `commands.issue_discussion`, `commands.issue_supervision`, and the optional
`commands.project_discussion` roles. See [catalog skill routing](../../docs/conversation-channels.md#catalog-skill-routing).

The `issue_base_record` handoff points to `acme-cmd-record-github-issue-base`, which verifies an explicitly
chosen local branch before recording `issue-base.json`. The recovery role points to
`acme-cmd-recover-interrupted-implementation`; it reconciles the recorded checkpoint before resuming a step.

After setting the project trunk and configuring the Discord publisher, validate the
catalog and run `work conversations setup --no-start`. For later changes to a `commands` role, stop
the bridge and use `work conversations setup --override --no-start` before restarting it.
Changing only `handoffs.implementation_plan` does not require regenerating private
configuration; the bridge reads it from the project index when invoked.

## Deterministic execution and offline acceptance

All commands declare external input/output contracts, execution metadata and presentation templates.
All recipes use external input schemas and compiled output contracts. Existing Markdown/text protocols
remain text; this does not assert semantic correctness of an AI report. Checkpoint source bytes and
hashes remain unchanged. JSON reports use structured Markdown sections rather than JSON dumps.

| Execution kind | Count | Examples |
| --- | ---: | --- |
| Script | 4 | Workflow resolver, recorded-branch preparation, squash preview, local Git inspection |
| Host | 1 | Byte-preserving worklog recorder |
| AI | 45 | Analysis, review and legacy multi-operation procedures |

`acme-recipe-local-inspection` is the network-free reference path: inspect local Git, record the exact
output through the host recorder, compile the typed result and render Markdown/Discord. No model is
started, even when the invoking adapter is Codex or Claude. Its default checkpoint is an isolated
phase-99 example; choose another session when intentionally recording a different inspection.

```sh
.ai-evo/examples/acme/test-workflows --list
.ai-evo/examples/acme/test-workflows --scenario install
.ai-evo/examples/acme/test-workflows --scenario local-workflow
.ai-evo/examples/acme/test-workflows --all --output-dir /tmp/acme-acceptance-01
```

The permanent runner creates temporary Git projects without remotes. Linux seccomp blocks network
syscalls in workers and descendants; missing isolation fails closed. It uses the installed core Python,
explicit test IDs and the existing process-tree supervisor. Reports include core revision/dirty state,
JSON and Markdown results, logs and isolation proof. Output directories must be new; default reports
are retained under `/tmp`. No full test discovery is performed. The machine report contract is
[`tests/acme_workflows/report.schema.json`](../../tests/acme_workflows/report.schema.json).

The `local-workflow` scenario keeps `work conversations start --adapter test` active during recipe
execution, verifies receipt files, restart and stop without duplicate output. This is not a live
Discord/native-client test. `contracts` checks schemas and both adapter plans; `install` checks
repeatability and refusal to overwrite a customized example. `recovery` checks additive correction
lineage, and `guards` checks denied remote effects and byte-preserving recording.

The GitHub workflow supervisor in this example is still an explicitly declared AI procedure. It is
not a copy of specs-enabu's project-specific durable supervisor lifecycle. Do not label it `host`
until the example implements that protocol and semantic assessment split. Remote effects remain
blocked by the example gated helper; this update does not authorize or implement remote publication.

The example also maps `handoffs.workflow_actions` to a local script. It returns
`none` until Acme defines and verifies a project-specific recovery path. The
core accepts only a current, revalidated action before starting a supervisor
transition.
