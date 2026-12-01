# Changelog

## Unreleased

- Extend issue autopilot to guarded draft PR creation, update and draft conversion. Recheck delegation at
  authorization time through the single-use remote effect gate; preserve old records' narrower operation lists.
- Add issue-scoped epic label, child creation and child linking coordinates to the same single-use gate,
  with parent issue validation and a fresh delegation check at authorization time.
- Add a derived child grant tied to a completed link receipt, reciprocal issue relations and the parent's
  explicit decision identity. Parent revocation or a new decision invalidates child authorization.
- Render the first Discord activity event in every issue thread as an introductory issue card with title,
  description, number, repository, clickable GitHub link and locally cached milestone. Keep the event delivery
  marker and cursor unchanged, use compact formatting for later activity, repeat the card for a restored issue's
  new thread, show `nessuna` for an explicit null milestone and tolerate missing legacy metadata.
- Publish a modeled Discord activity note after each newly created pull request is remotely verified. Validate and
  persist its canonical GitHub URL, render a clickable `Pull request:` line, use stable per-PR note identities and
  avoid reporting ordinary updates of preexisting PRs as new publications.
- Respect Discord HTTP 429 responses in the REST client: parse `retry_after` and `Retry-After`, wait without
  advancing local delivery state, and retry the same request with a bounded attempt count. Add deterministic tests
  with an injected sleeper so the suite never performs real delays.
- Discover issue worklogs through one safe core resolver: preserve legacy direct archives, support recursive
  milestone categories, reject duplicates and archive symlinks, and prevent autopilot or activity logging from
  recreating an archived issue. Reuse the same layout rules for Discord delivery, deletion guards and setup
  detection.
- Reconcile archived worklogs that predate issue-local Discord state: discover a unique AI Evo thread in the
  configured Forum, persist its association, then permanently delete it because the durable history remains in the
  issue worklog. Refuse ambiguous matches, retry unresolved discovery on a new `once`, make remote deletion
  idempotent on Discord `404`, and guard archived worklog deletion until reconciliation has completed.
- Add status-colored circles to command/step Discord activity messages and matching squares to recipe
  transitions, making progress, completion, failures and approval waits distinguishable at a glance.
- Add opt-in Claude hooks for IDE and terminal sessions: bind a native session to an explicit issue or
  activity context, record developer questions and approval waits, and record when the wait ends.
- Show the activity and its status together on the first line of each Discord issue message.
- Expand built-in CLI help at every command level with descriptions of command behavior, inputs, defaults,
  repeatable options and safety guarantees.
- Make `workspace init` idempotent for an equivalent namespace, adapter set and initialization configuration.
  Reject mismatches and incomplete initialized layouts with explicit diagnostics and without modifying files.
- Add launcher-level `core install` and `core update` commands. Installation synchronizes the frozen uv
  environment, while update first fast-forwards the core Git checkout and then synchronizes it; both remain
  usable when the Python environment is missing or stale.
- Reorganize every CLI operation by the area it affects: `catalog` owns validation, creation and profiles;
  `workspace` owns initialization, local setup and native publication; `runtime` owns command and recipe
  planning/execution; `work` owns activity and Discord state. Remove all former top-level command names without
  compatibility aliases, rename skill synchronization to `workspace publish`, and update launch guards,
  templates, examples, documentation and regression tests for the breaking interface.
- Allow direct-command activity notes in the Discord publisher feed: require a command when the recipe is
  empty and render these messages without a recipe line. Cover command planning, local note emission and
  offline publication in one integration test.
- Add a validated activity context to ready recipe steps in both current and delegated execution, including
  materialized `for_each` ids and explicit coordinates for plans that do not carry a session. Add the
  best-effort `activity note --context ... --note-id ...` interface with deterministic logical-note ids,
  explicit payload conflicts, direct-command opt-in, offline tests and runtime documentation.
- Add a standalone Discord issue activity publisher with per-issue enablement and state, atomic delivery cursors,
  crash reconciliation, destructive archived-thread deletion and restore lifecycle, guarded worklog deletion,
  an injectable REST client,
  generic `setup-sync` integration, offline tests and operational documentation. `setup-sync` reconciles declared
  developer-local providers, points missing values to exact guides and supports non-persistent optional skips.
  Recipe execution remains independent of Discord availability.
- Extend the Acme workflow recovery example with chronological supersession, explicit replacement of published
  attempts, submit-time branch OID guards, selective child-stack rebase/republication, a non-destructive squash
  preview and a separate command for abandoning local sessions. Add schemas, documentation and regression tests.
- Add a generic operational-runbooks example with scenario matching, a sample delayed-job runbook and a validated
  structured output contract, without project-specific Enabu content.

## 0.1.0-beta.7

Changes since `0.1.0-beta.6`.
On-disk project protocol remains `1.0`.

- Extend the copyable Acme workflow with correction lineage, atomic stack rebase and republication, isolated issue
  workspaces, safe archival of closed worklogs and optional policy-driven supervision. Add matching capabilities,
  schemas, documentation and regression coverage.

- Harden the Acme GitHub workflow example with recoverable single-branch publication, verified worktree recovery,
  direct recording of ready runtime transitions, explicit adapter selection and REST-based issue/PR metadata writes.
  Support local worktree overrides and partial planned commits, and validate the complete copyable catalog.

- Add `skills/catalog/recipes/_iterations` for nested technical recipes. Validate and expand them through
  parent recipes while excluding them from direct planning and native skill publication. Reject obsolete or
  misspelled catalog collections and report the canonical `_steps` and `_iterations` paths.

- Support array-root output schemas (`json-array`) alongside object contracts, using the same
  ambiguity checks, validation and native artifact preservation. Require matching contract format/type.

- Extend the Acme examples with a coordinator-owned internal step and a local output-check helper.
  Add an isolated recovery demo, real-run recovery instructions and an examples index.

- Make all Claude delegations explicitly non-interactive (`dontAsk`, permission prompts `none`),
  including read-write/auto commands. Preserve scoped grants and deny precedence without granting
  arbitrary shell commands or external directories. Replan existing commands to apply the fix.

- Add `recipe recover --inspect` and verified consecutive-prefix recovery into a new runtime directory.
  Bind checks to source/target snapshots and outputs, stop on the first invalid or unverified step,
  and retain source journal and provenance. Dependency/effect checks remain the coordinator's responsibility.

- Add optional command `output-schema`, snapshotted into execution plans. Execution accepts a
  JSON object or extracts a single fenced JSON block, validates it, and emits only the object.
  Preserve native stdout/stderr and exit diagnostics per attempt; ambiguous, malformed or
  schema-invalid output fails even when the native CLI exits zero. No native output flags required.

- Allow authenticated GitHub reads in the Claude read-only policy through the fixed
  `bin/ai-evo-github-read` wrapper (auth status, repository identity, issue details).
  Keep arbitrary shell/gh commands and edits unavailable; network-disabled policies and profiles
  reject required GitHub capabilities. Commands explicitly declare `capabilities` and optional
  `deny-capabilities`; adapter mappings grant only requested operations. Native denies take precedence,
  and unsupported or conflicting contracts fail planning. Initial support: Claude/read-only.
  Regenerate execution plans to use the new allowlist.

- Add recipe-only step skills under `skills/catalog/recipes/_steps`, with `ai-evo-kind: step`, the
  `<namespace>-step-<name>` naming convention and `create step`. Steps share the command interface but can only
  be resolved through recipes and are not published as directly invocable native skills.
- Require the boolean `ai-evo-recipe-only` metadata key on commands and steps. Commands use `false`; steps use
  `true`.
- Allow commands and steps to carry the same validated, non-symlink `references/` tree supported by recipes.

## 0.1.0-beta.5

Changes since `0.1.0-beta.4`.
On-disk project protocol remains `1.0`.

- Allow recipe-local `references/` trees for coordinator documentation. Require the directory and all nested
  entries to be real files or directories, reject symbolic links and continue rejecting unrelated recipe files.
- Commands and recipes always use the invoking AI and are published to every enabled target. Reject executor
  declarations in command interfaces and at recipe level, including explicit `current`; only recipe steps
  may declare an executor. Update templates, examples and documentation to this contract.
- Allow per-step executor overrides for commands and nested recipes, with local inheritance through nested
  calls. Preserve command policies, adapter-specific profiles, sequential execution and runtime snapshots.
- Validate unknown or disabled step executors before planning or publication, including skipped branches.
- This is an incompatible beta change within on-disk protocol `1.0`. Remove old command and recipe executor
  declarations, move required delegation to calling steps, regenerate plans and synchronize. See
  [executor migration](docs/authoring.md#migrating-existing-executor-declarations).

## 0.1.0-beta.4

Changes since `0.1.0-beta.3`.
On-disk project protocol remains `1.0`.

### Changed

- `create command <name>` now generates `<namespace>-cmd-<name>` in the directory, frontmatter and
  invocation instructions. Pass the short name; already prefixed names are rejected and the complete
  name must fit within 64 characters. Existing command names remain valid.
- Align command templates, authoring documentation and the Acme starter catalog with the `cmd-` marker.

## 0.1.0-beta.3

Changes since `0.1.0-beta.2`.
On-disk project protocol remains `1.0`. Regenerate execution snapshots when adopting these changes.

### Documentation

- Add an `acme` starter catalog with three reusable commands and two recipes, including a conditional security
  review, parameter defaults, explicit skip reporting and copy instructions. Consolidate the bundled examples
  into this catalog and update documentation and integration checks to use it.
- Keep the README focused on the project overview and documentation entry points. Add a first-skill guide
  with installation, a complete `acme` review example and a review/verification recipe illustration.
- Explain how defaults and fixed specializations shorten skill and recipe invocations, with descriptive names
  communicating the built-in target or review focus.
- Move setup, authoring and execution details into dedicated guides; clarify mandatory policy enforcement
  and delegated prompt delivery, and keep release history in the changelog and release notes.

### Changed — breaking recipe naming rule

- Require `<namespace>-recipe-<name>` for shared, personal and nested recipes, including recipe names in
  runtime snapshots. Atomic commands keep `<namespace>-<name>`; no `command-` prefix is added.
- `create recipe <name>` adds the recipe marker in both collections and rejects already prefixed or
  explicitly foreign full names with diagnostics. The complete name must remain at most 64 characters.
- Reject legacy names without rewriting files or introducing aliases. Rename source directories, both
  name fields, nested `uses` references and invocations manually, then regenerate plans and synchronize
  each worktree. `sync` removes obsolete managed links and publishes the new names only.
- Apply the recipe naming convention to bundled examples, schemas, templates, coordinator guidance,
  fixtures and regression tests. See the [migration guide](docs/recipe-naming-migration.md).
- Keep protocol `1.0`: field structures are unchanged; this is an intentionally incompatible beta naming
  validation change released in engine `0.1.0-beta.3`. Migrate legacy recipe names and regenerate execution plans.

### Fixed

- Compose Claude invocation, profile, session and execution-policy arguments into one deterministic
  policy: intersect tool availability and approvals, union denials, and remove duplicate permission controls.
  Preserve the read-only Git wrapper approval while excluding disabled edit, web and agent tools.
- Remove the obsolete Claude `MultiEdit` deny entry and reject unsupported tool mappings during planning.
  Add offline composition/recipe regressions and a live check of successful Git wrapper execution.

- Ignore local JetBrains `.idea` metadata in Git.

- Reject cyclic publication directories and parent aliases with a path-specific CLI diagnostic instead
  of a traceback during initialization, validation, planning and synchronization, before any writes.

- Preserve cyclic or otherwise unresolvable unmanaged links during synchronization without blocking
  unrelated skills. Report collisions with desired skill names before writes, and retain removal of
  dangling managed links whose catalog entries were deleted.

- Reject partial and malformed recipe `with` references wherever the `${{` marker occurs, before
  planning or publication. Preserve complete typed references and ordinary literal inputs.
- Validate command input `required` by presence and boolean type independently of `default`, consistently
  with recipe input definitions. Reject invalid flags even when a fallback is supplied.

- Deliver complete delegated prompts and supervisor requests even when pipe readers are slow.
  Include supervisor startup and input transfer in the execution deadline, and honor cancellation
  before native launch through an explicit startup gate. Preserve process-tree cleanup and caller isolation.

- Share adapter schema and identity checks between `init` and ordinary validation. Reject an adapter ID
  that differs from its filename before initialization writes any project files or ignore rules.

- Apply shared publication-target validation during `init` before any writes, rejecting unusable paths,
  external aliases and overlapping destinations without creating configuration or changing ignore files.

- Maintain generated-link Git ignores for ordinary publication targets changed after `init`, as well
  as symbolic targets. Preserve neighboring user files and read-only dry runs.
- Reject external, non-directory and dangling publication targets during shared validation and planning,
  before synchronization writes. Continue to allow missing directories with a usable parent.

- Isolate delegated process supervision from the caller's child trees so unrelated descendants are
  preserved even when created or orphaned during a step. Keep timeout, cancellation and orphan cleanup.
- Ignore generated publications at the physical destination of symbolic client directories during
  `sync`, including aliases added after initialization, without hiding neighboring user files.

- Allow explicit `when.normalize: trim` to compare native CLI outputs with outer whitespace while preserving
  exact equality by default. Keep original outputs, journals and downstream inputs unchanged. The Acme example
  selects the security review for `changed` even when the client appends a newline.

- Calculate published relative links from the physical client directory, including symbolic client paths.
- Reject publication targets overlapping canonical or personal skill sources before any sync writes.
- Reject empty CLI argument strings in adapter policy translations, consistently with execution plans.

- Reject overlapping publication targets, including filesystem aliases, before synchronization writes.
- Read Linux process identities as bytes so non-UTF-8 process names cannot interrupt timeout cleanup.
- Report non-string skill frontmatter keys with file diagnostics instead of a traceback.

- Supervise delegated Linux process trees as a child subreaper, including detached and double-forked
  orphans. Terminate and reap remaining step descendants on timeout, cancellation and normal completion;
  preserve preexisting unrelated children and use pidfds to avoid PID-reuse signalling races.

- Reject adapter resume templates missing `<session-id>` during validation, consistently with the
  execution snapshot schema, instead of producing unusable plans.

- Reject duplicate YAML keys, including nested policies and skill frontmatter, before values can be
  overwritten. Preserve ordinary aliases and explicit overrides of merged defaults.

- Explicitly use Codex `workspace-write` sandbox for `read-write` commands, including network-disabled runs.
- Report profile resume permission separately from native adapter support. Claude resume is reported as
  unavailable through the core; Codex supports it when permitted by the profile.
- Allow multiple unfinished drafts to be created. Keep storage and name checks during creation and full
  validation before publication/planning. Generate syntactically valid YAML and reject profile TODOs.
- Run an installed engine virtualenv directly, without uv cache locks or bytecode writes in read-only
  sandboxes. Keep frozen uv bootstrap when no installed executable is available.
- Apply Codex `--ephemeral` only for `reuse-session: never`. Preserve native sessions for
  `correction-only` and `always`, independently of read-only workspace policy.
- Disable Git conversion filters in the read wrapper, reject symbolic skill files and equivalent
  target paths, preserve diagnostics for malformed YAML, and reject cross-collection skill name collisions.

### Added

- Optional recipe `when: {value, equals}` conditions using exact string equality and prior output/input
  references. Nested conditions gate all descendants; every branch remains validated and planned.
- `recipe advance` resolves typed placeholders, evaluates conditions immediately before execution and
  validates a sequential result journal with explicit skipped states and fail-fast behavior. Aggregation
  inputs receive skipped-state JSON text; final results preserve structured skips. Conditional plans declare
  `exact-equals-v1`; recipes without conditions retain their existing plan shape and on-disk protocol `1.0`.
- A packaged runtime schema, coordinator instructions, an Acme conditional-review example and condition regression tests.

- A packaged execution-plan schema requiring the complete policy, profile, handoff and session contract,
  plus cross-field consistency checks before any delegated process starts.
- A 900-second default execution deadline, adjustable with `--timeout`. Timeout exits 124 and kills the
  delegated process tree; SIGINT/SIGTERM cancel with 130/143 and terminate descendants, including those ignoring TERM.
- Native policy probes: Codex read-only/read-write filesystem and network checks, plus authenticated Claude
  edit and network-tool permission checks. Namespace-unavailable skips are explicitly reported, not passes.
- Structured resolved handoffs with skill snapshots, explicit planning status and policy/session data.
- `command execute` consumes delegated plans from stdin, supplies the core handoff and blocks accidental
  recursive planning through an inherited execution marker. Runtime output references must be resolved
  before execution. Native output and failure status are preserved.
- `command execute --resume-session <id> --correction` for native Codex correction sessions, retaining
  the original policy arguments. `never` rejects resume; `correction-only` requires a correction;
  `always` also permits ordinary resume.
- Regression tests for real kernel read-only restrictions, bootstrap, session policy, handoffs and native
  Claude → Codex execution/resume. Native authenticated tests are opt-in with `AI_EVO_LIVE_TESTS=1`.

### Operational notes

- Delegated execution now requires Linux kernel 5.3+, accessible procfs and child-subreaper/pidfd support.
  TERM has a two-second grace period, followed by KILL and up to two seconds for reaping.

- Bootstrap and dependency updates require `uv sync --frozen --project .ai-evo` in a writable context.
- Persistent native session storage must be writable outside the read-only worktree.
- The Git wrapper compares unfiltered content and omits submodules in `status`/`diff`.
- Execution JSON is trusted local input. The inherited no-replanning marker prevents accidental recursion;
  it is not a sandbox against deliberate bypass. The coordinator still owns sequencing and fail-fast.

## 0.1.0-beta.2

- Declare prompt delivery explicitly and use stdin for bundled Codex and Claude Code adapters.

## 0.1.0-beta.1

- First public beta of the CLI, schemas, adapters and project-local catalog layout.
