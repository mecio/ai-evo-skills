# GitHub issue recipes

Each recipe performs a bounded phase and saves its result under `.ai-evo-work/<worklog_session_name>/`. The developer reviews the final artifact and chooses the next recipe.

## Flow

| Phase | Recipe | When to use it |
|---:|---|---|
| 00 | `acme-recipe-00-design-github-issue` | Direct AI dialogue, then approved issue creation; managed conversation phases are not included. |
| 01 | `acme-recipe-01-refine-github-issue` | Optionally improve an existing or newly created issue. |
| 02 | `acme-recipe-02-analyze-github-issue-code` | Analyze the issue, instructions, and code. |
| 03 | `acme-recipe-03-breakdown-github-issue` | Decide whether the issue stays whole, becomes an epic, or uses stacked layers. |
| 04 | `acme-recipe-04-implement-github-issue` | Implement an executable issue and immediately publish its stacked branch. |
| 04 | `acme-recipe-04-implement-github-issue-correction` | Explicitly correct an implementation checkpoint that has not been published. |
| 05 | `acme-recipe-05-review-github-issue` | Review the branch against its stack parent. |
| 06 | `acme-recipe-06-verify-github-epic-stack` | For epics only: verify all completed sub-issues. |
| 07 | `acme-recipe-07-push-github-stack` | On explicit request: republish and verify the full stack after review. |
| 08 | `acme-recipe-08-submit-github-stack` | On explicit request: create or update draft pull requests for the stack. |
| bridge | `acme-recipe-rebase-and-republish-github-stack` | When remote trunk or a parent layer has advanced: simulate, or with explicit authorization rebase, republish, and record affected layers. |
| bridge | `acme-recipe-resume-github-issue-workflow` | When the report requires recovery of a published branch; this is not a workflow phase. |

An unsplit issue follows `00 → 02 → 03 → 04 → 05`. After the `implement_issue` checkpoint and before the push, it may add one or more `04-correction` sessions, then continue with `05`. An epic follows `00 → 02 → 03`, then `04 → 05` for each sub-issue in dependency order, and finally `06`; with explicit authorization it may end with `07 → 08`. A `stacked` issue follows `00 → 02 → 03`, then for each ordered layer `adopt | (04 → 05, persisted review)`. It may add `04-correction` within the same layer before publication.

## Common attributes

All recipes receive these attributes:

| Attribute | Purpose |
|---|---|
| `worklog_session_name` | Human-readable, stable, relative session path under `.ai-evo-work/`. |
| `worklog_session_input` | Immutable JSON object with the phase inputs; makes recovery reproducible. |
| `command_executor` | Optional. `current` uses the AI planning the AI and GitHub steps. Steps that call local scripts with project capabilities remain on Claude. |

Each invocation uses `.ai-evo/bin/ai-evo-skills runtime recipe plan <recipe-name> --adapter <current-adapter>`. The adapter is required even when a recipe is started by the resumption bridge. For recipes 01 through 06, `runtime recipe plan` runs the workflow resolver before validating inputs. Recipe 04 must publish the newly committed branch and save evidence in the worklog, except for a correction session explicitly opened from an unpublished implementation checkpoint. After a completed review 05 or epic verification 06, the report proposes recipe 07 with the resolved verification report and always requires `publication_authorized`. After 07 it similarly proposes 08 and requires `submit_authorized`.

The `input-resolver.with` block also passes the literal name of the planned recipe: the runtime requires `recommended_recipe` to match it. When there is no local session, recipes 01 and 02 may therefore start directly from an existing issue. Without network access, the resolver returns respectively `issue-<number>/attempt-01/01-refine-attempt-01` or `issue-<number>/attempt-01/02-analyze-attempt-01`, plus a `worklog_session_input` containing `issue` and any `developer_instructions`. Recipes 03 through 06 remain explicitly blocked because they need artifacts from earlier phases. The `acme-cmd-analyze-github-issue` step checks the issue's existence and open status by reading GitHub.

After recipe 00, recipe 01 or 02 may receive `issue="pending"` and `issue_number="<created number>"`. Before proposing the new session, the resolver checks offline the `create_issue` checkpoint of the sole completed session in an `issue-pending` or `issue-pending-<n>` root containing that number. It atomically moves the session to `issue-<number>/attempt-01/00-design-attempt-<nn>`. It updates `session_name` and `session_slug` in the session and checkpoints, preserves the `output` and `output_sha256` of `create_issue`, recalculates checkpoint file SHA-256 values in the index, and records the old name in `previous_session_name`. It removes empty pending directories, then proposes `01-refine` or `02-analyze`; `creation_session` in the new immutable input always points to the new path. If exactly one matching creation is absent, the session is incomplete, or the destination contains a different checkpoint, the resolver stops without moving anything. A later report with `issue="pending"` recognizes an already moved session and does not create duplicates.

Sessions moved manually with legacy `issue-pending` references remain readable. To normalize them explicitly and idempotently, run `acme-report-github-issue-workflow migrate --issue <number>` from the worktree root. Migration does not change checkpoint `output` or `output_sha256`. For every other transition to recipe 02, including after a 00 or 01 already recorded under the real issue, the resolver still supplies `issue_number` with the resolved number; analysis never receives an empty value.

Given an existing session, the resolver selects the next recipe, retrieves artifacts and available common attributes, and reports only inputs still needed. Explicit input overrides resolved input, which in turn overrides the recipe default. Recipe 00 is excluded because the issue does not yet exist.

For a main issue, always use the canonical path:

```text
issue-<number|pending>/attempt-<nn>/<recipe>-<action>-attempt-<nn>
```

For a sub-issue produced by epic breakdown:

```text
issue-<epic>/attempt-<nn>/subissues/issue-<sub-issue>/<recipe>-<action>-attempt-<nn>
```

For one layer of a `stacked` issue:

```text
issue-<number>/attempt-<nn>/layers/L<k>/04-implement-attempt-<nn>
issue-<number>/attempt-<nn>/layers/L<k>/04-correction-attempt-<nn>
issue-<number>/attempt-<nn>/layers/L<k>/05-review-attempt-<nn>
```

`<recipe>` is the two-digit recipe number, `<action>` is the canonical phase action, and every `<nn>` is a two-digit counter. Actions are `design`, `refine`, `analyze`, `breakdown`, `implement`, `correction`, `review`, `verify-epic`, `push`, and `submit`. The attempt immediately under the issue identifies the epic workflow; the final attempt identifies a phase within it. Recipe 00 uses `pending` until issue creation returns a number.

Examples:

```text
issue-pending/attempt-01/00-design-attempt-01
issue-pending-2/attempt-01/00-design-attempt-01
issue-12553/attempt-01/01-refine-attempt-01
issue-12553/attempt-01/02-analyze-attempt-01
issue-12553/attempt-01/subissues/issue-12554/02-analyze-attempt-01
issue-12553/attempt-02/02-analyze-attempt-01
```

`worklog_session_input` holds the resolved functional phase inputs, including `issue` and any developer constraints. A sub-issue adds `epic_issue`, `epic_attempt`, `epic_analysis_session`, and `breakdown_session`; a layer adds `layer_id`, `layer_sequence`, `breakdown_session`, and `analysis_session`. This makes lineage verifiable outside the folder structure. Do not reuse a completed session for a new attempt with different inputs.

The trunk depends on the worktree context resolved by `acme-worktree-context`, for example `legacy` or `current`. The resolver uses that trunk for L0 and implementation comparisons; it reports a local stack that declares a different trunk.

`developer_instructions` received by recipe 04 are part of the immutable implementation specification. Recipe 05 for the same issue or layer receives them as `implementation_instructions`. Together with the layer body, they define the authorized review scope.

## Resuming a session

First identify the completed phase by reading `.ai-evo-work/<session>/context.md` and `session.json`. The record with `complete: true` contains the output for the next phase; phase 02 analysis is also saved as `issue-<number>-analysis.json`.

Do not rerun a completed phase. Start the next recipe with a new `worklog_session_name` and pass the final artifact as input. For example, after `issue-12540/attempt-01/02-analyze-attempt-01`, start phase 03 with its analysis and a new session `issue-12540/attempt-01/03-breakdown-attempt-01`.

When breakdown changes, recipe 03 may explicitly open a new workflow attempt: use `new_workflow_attempt="true"` and a nonempty `reason`. For #12549, after `issue-12549/attempt-01/03-breakdown-attempt-01` in `single` mode, the resolver reuses attempt-01 analysis 02 and proposes `issue-12549/attempt-02/03-breakdown-attempt-01` to record the new `stacked` map. A new attempt is allowed only if the current one has no active or failed sessions and has not already created epic sub-issues.

If a phase is incomplete or fails, first check Git status and remote effects that already happened. When a checkpoint or immutable input records a published branch, first invoke `acme-cmd-prepare-git-recipe-branch` with the issue number. The command reads publication checkpoints, selects the correct checkout, recovers or rebuilds the stack, and updates the branch only by fast-forward. Do not use stack synchronization tools during recovery. Reuse the same `worklog_session_name` only with the same functional inputs. If the issue, base branch, or constraints change, create a new session and record the reason in its `worklog_session_input`.

Recipes with persistent effects first record an incomplete checkpoint. If a later step fails while the session is `active`, the coordinator records a checkpoint with `outcome: failed` and `complete: false` when it has the error, then stops. To resume, recover the original recipe plan and runtime journal or complete the checkpoint; do not automatically repeat effects that can already be verified.

There is an explicit exception for phase 04: when `04-implement` is `active`, the last successful checkpoint is `implement_issue`, and `publish_branch` does not exist, the developer may invoke the correction recipe with nonempty `correction_instructions`. The resolver opens a sibling `04-correction-attempt-<nn>` session and preserves `implementation_session`, branch, parent, and phase 04 output in its immutable input. The original 04 remains `active` as evidence of the unpublished commit; the resolver treats the completed correction as the latest valid phase. A correction still `active` after `correct_implementation` may produce another correction session. This path is unavailable after publication or review.

AI Evo runtime can also recover an already verified step prefix only when it retains the original plan and runtime journal. Use `runtime recipe recover` with fresh evidence that dependencies are unchanged. Recovery does not automatically recreate issues, branches, commits, or worklog files. After a Codex command failure, its native session may be resumed only if the plan declares session reuse; Claude currently does not support this resumption through `runtime command execute`.

### Optional local squash preview

When the issue branch has at least one commit, `acme-cmd-squash-git-stack-preview` can create a temporary branch with one commit above the merge base and the same tree as the selected tip. It does not check out, change the stack or worklog, or publish anything. Use the returned `cleanup_command` after review.

A local session left `active` may be closed with `acme-cmd-abandon-github-issue-session` only if no remote steps completed. To open a new attempt despite already published branches or pull requests, recipes 01 and 02 require `new_workflow_attempt="true"`, `supersede_published="true"`, and a reason together.

## Issue attributes

| Attribute | Format | When needed |
|---|---|---|
| `issue` | Number (`"12541"`) or GitHub URL | Recipes 01, 02, 04, and 05. |
| `problem_description` | Free text | Recipe 00. |
| `developer_instructions` | Free text | Additional constraints for refinement, analysis, or implementation (recipes 01, 02, and 04). |
| `base_branch` | Git branch name | Recipe 04; overrides any base proposed in the issue. |
| `correction_instructions` | Nonempty free text | Correction recipe 04; bounds the additional authorized changes. |
| `layer` | JSON with `id`, `sequence`, `title`, `body`, `dependencies` | Recipe 04 for a `stacked` issue; limits implementation to the layer. |
| `base` | Optional stacked parent name | Recipe 05; the stack parent is resolved when empty. |
| `branch` | Published branch name recorded by the preceding recipe | Recipe 05; supports stack recovery before review. |
| `issue_analysis` | JSON from recipe 02 | Recipe 03. |
| `stack_layer` | JSON with `base_branch`, `parent_branch`, `branch`, `sequence` | Recipe 05. |
| `epic_analysis` | JSON from recipe 02 for the main issue | Recipe 06. |
| `epic_breakdown` | JSON from recipe 03 | Recipe 06. |
| `verification_evidence` | Sub-issue reports and records | Recipe 06. |

## Examples

### Unsplit issue

```text
$acme-recipe-02-analyze-github-issue-code \
  issue="12540" \
  developer_instructions="Do not change public behavior." \
  worklog_session_name="issue-12540/attempt-01/02-analyze-attempt-01" \
  worklog_session_input='{"issue":"12540","developer_instructions":"Do not change public behavior."}'

$acme-recipe-04-implement-github-issue \
  issue="12540" \
  base_branch="main" \
  developer_instructions="" \
  worklog_session_name="issue-12540/attempt-01/04-implement-attempt-01" \
  worklog_session_input='{"issue":"12540","base_branch":"main","developer_instructions":""}'
```

### Correction before push

```text
$acme-recipe-04-implement-github-issue-correction \
  issue="12589" \
  correction_instructions="Use JsonDb for acceptPrivacy()/getCurrentUserPrivacy() and isolate only the queueing in pushTreatsHit()." \
  worklog_session_name="issue-12589/attempt-01/04-correction-attempt-01" \
  worklog_session_input='<input resolved by the resolver>'
```

The resolver fills in `branch`, `parent_branch`, and `implementation_report` from the phase 04 checkpoint. The correction does not create or initialize Git layers, rewrite commits, or publish. It returns all commits relative to the parent; `publish_branch` remains the recipe's only remote write.

### Epic and sub-issue

```text
$acme-recipe-03-breakdown-github-issue \
  issue_analysis='<JSON analysis of issue 12540>' \
  worklog_session_name="issue-12540/attempt-01/03-breakdown-attempt-01" \
  worklog_session_input='{"issue":"12540","analysis_session":"issue-12540/attempt-01/02-analyze-attempt-01"}'

$acme-recipe-04-implement-github-issue \
  issue="12541" \
  base_branch="main" \
  worklog_session_name="issue-12540/attempt-01/subissues/issue-12541/04-implement-attempt-01" \
  worklog_session_input='{"issue":"12541","epic_issue":"12540","epic_attempt":1,"breakdown_session":"issue-12540/attempt-01/03-breakdown-attempt-01","base_branch":"main"}'
```

Recipe 04 creates the stacked branch as a consequence of implementation. On that same branch it performs pre-tests, coding, consolidation tests, and all logical commits needed for the issue. It does not push or run `gh stack submit`.

### Stacked issue by layer

```text
$acme-recipe-04-implement-github-issue \
  issue="12549" \
  base_branch="feature/0.0_#12549_example/00_countryresolution" \
  layer='{"id":"L1","sequence":1,"title":"GDPR","body":"...","dependencies":["L0"]}' \
  worklog_session_name="issue-12549/attempt-02/layers/L1/04-implement-attempt-01" \
  worklog_session_input='{"issue":"12549","layer_id":"L1","layer_sequence":1,"analysis_session":"issue-12549/attempt-02/02-analyze-attempt-01","breakdown_session":"issue-12549/attempt-02/03-breakdown-attempt-01","base_branch":"feature/0.0_#12549_example/00_countryresolution"}'
```

To adopt an existing layer, such as `L0` of #12549 on branch `.../00_countryresolution`, open `attempt-02` with a `stacked` breakdown and use the adoption recipe proposed by the resolver. Explicit developer confirmation is required. Adoption verifies only local Git state and records a phase 04 checkpoint with `origin: "pre-existing"`.
