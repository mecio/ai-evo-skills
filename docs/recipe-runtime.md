# Recipe conditions, iteration and runtime protocol

Recipe orchestration remains the coordinator's responsibility. The core supplies deterministic planning,
condition evaluation and transitions; `runtime recipe advance` never starts an AI process. Use the same flow with
Codex or Claude as coordinator. Execution snapshots and journals are trusted local data, not a security boundary.

The runtime supports nested and iterative plans, but they are advanced features. The recommended default is a
direct recipe that reaches one reviewable checkpoint in a few operations. A developer or outer workflow then
starts the next independent recipe with the approved artifact. This limits context drift and makes recovery
local to the failed phase.

Recipe names, including the root `plan.recipe`, must use `<namespace>-recipe-<name>`. Nested `uses` references
name the full recipe; flattened executable steps still refer to atomic commands with their unchanged names.
Migrate legacy recipe names and regenerate snapshots as described in the [migration guide](recipe-naming-migration.md).

Root planning is available for shared recipes stored directly under `skills/catalog/recipes` and for personal
recipes under `skills/custom/recipes`. Recipes under `skills/catalog/recipes/_iterations` are nested-only:
the planner expands them when reached through `uses` but rejects their name as a root plan. Atomic steps under
`skills/catalog/recipes/_steps` follow the same nested-only boundary and are flattened into the resolved plan.
Neither internal collection is published to native client skill directories.

## Shared recipe entry

`runtime recipe plan` creates a `RecipeEntry` for the selected project catalog.
It checks that the public recipe exists and the requested AI adapter is enabled,
then applies the existing input resolver and the recipe's catalog-owned input
schema. Explicit inputs are checked before the resolver; the completed values
are checked again before the planner expands steps. A failed check produces no
plan. The object contains no project-specific field names or routing values.

CLI, native Codex and Claude sessions invoke this planning command directly.
The conversation host uses the same command through `execute_resolved_recipe`,
including for a Discord pending recipe resolved by `ProjectRecipeBus`.
Adapter transport, identity, draft state, human consent and remote-effect gates
remain in their existing components. The same validated entry precedes the
ordinary recipe journal and runtime for every adapter.

A project may map `handoffs.native_recipe_closure` to a local verifier in
`conversation-routing.yaml`. For a directly coordinated Codex or Claude
recipe, the coordinator saves the original plan, ordered results and command
artifacts under the issue work area. If its closure is interrupted, the
`resume_recipe_closure` MCP tool takes only the issue and that artifact
directory. The core asks the mapped project verifier to check the original
journal, session, attempt and current dependencies, then uses `recover_prefix`
and the ordinary recipe runtime for the verified suffix. The project is
queried again immediately before execution. The core permits only direct
scripts and host worklog checkpoints in this suffix; it cannot rerun AI steps
or infer missing results. This route is optional and contains no project
recipe names in the core.

For a pending issue-creation dialogue, the host supplies a bound step guard
with the prior draft, session and exact adapter action. The conversation
runner resolves the catalog's `dialogue` area to its single step and applies
the core's state, digest and confirmation checks immediately after that
step's schema-valid output. A rejected turn cannot execute the recipe's
closure step. After closure and final output validation succeed, the host
persists the new pending state and presents the next action. Both confirmation
turns and the subsequent creation phase retain the original pending session;
the guard does not replace the catalog's input/output contracts or effect gates.

## Declared macro areas

A catalog recipe may declare `flow.areas` and `flow.transitions` in its
`recipe.yaml`. Areas group the recipe's existing root step IDs; every root
step must belong to exactly one area. Transitions name the allowed moves
between areas. For example:

```yaml
flow:
  areas:
    entry: [verify_context]
    analysis: [analyze]
    closure: [report]
  transitions:
    - { from: entry, to: analysis }
    - { from: analysis, to: closure }
```

Each recipe declares only the areas it uses; the ACME issue creation example
uses analysis, creation and closure for its direct path. It has no managed
dialogue phase or `issue_creation` conversation handoff; see its
[adoption checklist](../examples/acme/recipe-00-adoption.md) before enabling one.
`RecipeCoordinator` in the core validates this mapping during catalog
validation and planning, carries it in the runtime plan, and checks each
boundary against the ordered result journal before returning a ready step.
Only steps whose conditions are true count as visited. Nested and iterative
steps inherit the area of their root recipe step. A missing edge stops the
recipe before the next command runs. Recipes without `flow` keep the existing
runtime behavior. The coordinator does not execute commands or replace step
conditions, input/output schemas, human consent, remote-effect gates, or the
separate oracle between recipes. The project owns the area mapping; the core
contains no project-specific recipe names.

## Input resolvers

A directly invocable recipe can declare an `input-resolver` for deterministic, project-owned recovery of
inputs before `runtime recipe plan` applies required-input checks or defaults. The resolver names a command that
declares exactly one project-script capability; the engine runs that capability's script and operation from
the repository root, passing each mapped recipe input as `--kebab-case-option value`. A `with` value can also
be a non-empty literal, which is passed unchanged; use it for recipe-owned constants such as the name of the
recipe being planned. References to inputs still receive only explicit values, because the resolver precedes
defaults.

```yaml
input-resolver:
  uses: acme-cmd-report-workflow
  with:
    issue: "${{ inputs.issue }}"
    requested_recipe: "acme-recipe-example"
```

The resolver returns a JSON object with `recommended_recipe`, `resolved_inputs` and `missing_inputs`.
The planned recipe must equal `recommended_recipe`. Explicit `--input` values win over `resolved_inputs`,
which win over recipe defaults. If a name remains in `missing_inputs` and was not supplied explicitly,
planning stops naming only those inputs. Resolver commands do not start an AI subprocess.

## How AIs exchange results

The AI where a recipe is invoked remains its coordinator. A step's `executor` selects the AI that performs
that task; the coordinator drives the plan even when successive steps use different executors. A step without
an executor inherits the recipe AI. A step can use a recipe input such as
`executor: "${{ inputs.command_executor }}"`; the resolved value is `current` by default or an installed adapter.
The [review, verification and revision example](first-skill.md#compose-skills-into-recipes) shows a complete
Claude → Codex → Claude recipe.

A command that coordinates a recipe from an already resolved command handoff must declare
`metadata.ai-evo-recipe-coordinator: true` in its `SKILL.md` frontmatter. The core validates this boolean
metadata on commands only. Its execution process retains `AI_EVO_EXECUTION_HANDOFF=resolved` and receives
`AI_EVO_EXECUTION_SCOPE=recipe-coordinator`, allowing `recipe plan`, `runtime recipe advance`,
`runtime recipe recover` and `runtime command execute`. `command plan` remains blocked. The scope is included
in the execution envelope and is removed from every delegated child, including one using the same adapter.
Ordinary commands and recipe steps keep the existing no-replanning guard.

The exchange follows the same protocol for each step:

1. The coordinator supplies the plan and recorded results to `runtime recipe advance`. The core resolves references
   such as `${{ steps.review.output }}` into the next step's named `with` inputs.
2. For a delegated step, the coordinator sends the resolved step to `runtime command execute`. The executor receives
   a handoff containing the command's skill snapshot, resolved inputs, working directory, execution policy
   and effort profile. It performs that task and returns its output. For current mode, the coordinator
   performs the resolved task directly.
3. The coordinator records a successful step's complete output string in the result journal, preserving
   whitespace. Later steps receive that result only where their inputs reference it; the coordinator must
   not rewrite or summarize the recorded output. To produce feedback or a summary, declare a command step
   that does so and pass its output onward.

The handoff does not automatically include the coordinator's conversation history or every prior result.
For a revision task, explicitly pass both the original report and the feedback it needs. Selecting the same
executor again does not itself establish a shared conversation; session handling follows the separate
[execution policy](execution.md#session-reuse).

Feedback rounds must be represented as subsequent steps with distinct ids and references to earlier outputs.
Conditions can skip declared steps; they do not create new steps or repeat a sequence until an AI approves.
The coordinator loop below advances this declared sequence. Correction after an execution failure follows
the session policy and is separate from a successful review producing feedback for a later revision step.

## Optional progress weights

A recipe may assign positive integer weights to its own step IDs. Omitted steps weigh 1:

```yaml
progress:
  weights:
    implement_issue: 8
    checkpoint_implementation: 1
```

Catalog validation rejects unknown step IDs. Planning copies the effective weights into the immutable
execution plan; nested recipe weights multiply along the step path. A `for_each` step gives the same weight
to every materialized child command. `runtime recipe advance` derives a small progress receipt from each
validated plan and result journal when issue coordinates are available. The receipt contains counts, weights
and the current command, never command outputs. Skipped steps leave the denominator, and an unresolved
`for_each` leaves the internal percentage unavailable until its item count is known. These percentages count
workflow steps, not elapsed time. The activity feed remains best effort.

## Authoring a condition

```yaml
when:
  value: "${{ steps.detect.output }}"
  equals: "changed"
```

`when` is optional and requires `value` and `equals`, with optional `normalize: trim`. `value` must be a complete reference to an
existing recipe input (`${{ inputs.change_state }}`) or the output of a strictly earlier step. `equals` is a literal
string, including the empty string; it is never interpreted as an expression. References in `with`, `when.value`,
`for_each.items` and `outputs.result.value` must each occupy the complete value: partial interpolation such as
`"issue ${{ inputs.issue }}"` is unsupported. No other operators, Boolean expressions, regular expressions or
executable expressions are supported.

By default the comparison is exact equality of decoded Unicode strings. There is no trimming, newline conversion,
case folding or Unicode normalization. `changed`, `changed\n` and ` changed` differ. JSON escape spelling does not
matter: `"changed"` and `"\u0063hanged"` decode to the same string. Preserve complete successful step outputs.

To tolerate client-added outer whitespace, declare normalization explicitly:

```yaml
when:
  value: "${{ steps.detect.output }}"
  normalize: trim
  equals: "changed"
```

`trim` removes leading and trailing Unicode whitespace from the compared value (Python `str.strip()`),
including spaces, tabs, CR and LF. It does not change `equals`, internal whitespace, case or Unicode
normalization. The original output, journal, downstream inputs and final result remain unchanged. Without
`normalize`, comparison retains the exact previous behavior. Other normalization values are rejected during
authoring and runtime validation. Each nested condition applies only its own normalization; skipped states
remain structured and never become strings for comparison.

The Acme example opts into `trim`: both `changed` and the native CLI output `changed\n` enable the security review.
The detector must still return only `changed` or `clean`, without explanations or Markdown fences.

Both `catalog validate` and `runtime recipe plan` check references used by `when`. Strictly earlier output references exclude
self-dependencies, forward dependencies and all step dependency cycles, including cycles mixing `with` and
`when`. Recipe composition cycles remain errors even under a false condition. Every possible child, profile
and configured adapter is validated before producing the plan; false conditions never hide invalid branches.

## Planned representation

Input references are resolved during planning. Output references remain typed objects:

```json
{
  "id": "review",
  "uses": "acme-cmd-review",
  "when": {
    "all": [
      {"value": {"type": "ai-evo-step-output", "step": "detect"}, "normalize": "trim", "equals": "changed"}
    ]
  }
}
```

The actual step also contains `skill_path`, `with`, `application` and `handoff`, as before. Conditional
plans declare `execution.conditions: "exact-equals-v1"`. No step is pruned at planning time, including
conditions already known from inputs. Consumers must support this capability and use `runtime recipe advance`.

Conditions on nested recipe invocations apply to all expanded command descendants. Their `when.all` lists
contain outer conditions followed by inner ones, in evaluation order. All must match. Evaluation short-circuits
at the first false condition, so a skipped outer branch never requires evaluation of its inner conditions.
Flattened ids remain dot-separated (`branch.review`). A nested recipe's output continues to alias its
declared final descendant; a skip marker identifies that actual descendant, not a synthetic container step.

## Sequential `for_each`

An iterative plan declares `execution.iterations: "json-array-sequential-v1"`. The plan keeps one loop node
with an unresolved `for_each.items` value and a child recipe template. `runtime recipe advance` resolves the value
only after all earlier results are present, parses it as a JSON array and materializes one iteration at a time.

Runtime step ids insert the zero-based array index between the loop id and child id, for example
`implement.0.cover` and `implement.1.cover`. These ids are stable across resume because the original plan and
the recorded producer output are immutable. Each materialized command has `${{ item }}` replaced by the
current item: strings remain unchanged and objects, arrays, numbers, booleans and null use canonical compact
JSON with sorted object keys.

Iterations are ordered and fail-fast. Every command in index 0 completes before index 1 starts. A failed
command stops the whole recipe, and the journal cannot contain later iterations. After all items complete,
the loop exposes a compact JSON array of the declared child recipe result for each iteration. Downstream steps
may reference that aggregate through the ordinary `${{ steps.id.output }}` syntax. An empty source array
produces `[]`. A non-array or invalid JSON source is a runtime error.

Version 1 supports a single iteration level. A child recipe expanded by `for_each` cannot contain another
`for_each`, and a loop call cannot also declare `when`.

## Coordinator loop

### Issue activity feed

For an issue workflow, `runtime recipe advance` finds the issue and canonical session from a planned
`worklog_session_name` or `session_name` command input. When deriving coordinates from the plan, all such
inputs must identify the same coordinates; conflicting values are an error. When the plan has no coordinates, pass
`--activity-issue <number> --activity-session <worklog_session_name>` explicitly to every `runtime recipe advance`
call. Explicit coordinates are also useful when the session is owned by the outer workflow. The session must
contain the same final `issue-<number>` component as `--activity-issue`.

When coordinates are available, every `ready` step contains the same structured `activity` object in
`current` and `delegated` mode. `runtime command execute` preserves it in the delegated handoff. A materialized
`for_each` step carries its indexed runtime id, such as `implement.1.cover`:

```json
{
  "type": "ai-evo-activity-context",
  "version": "1.0",
  "issue": 42,
  "session": "issue-42/attempt-01/04-implement",
  "recipe": "acme-recipe-implement",
  "step": "implement.1.cover",
  "command": "acme-cmd-cover",
  "note_context": "v1.eyJjb21tYW5kIjoiLi4uIn0"
}
```

The fields contain coordinates and names only: they never contain command output, credentials or secrets.
If neither the plan nor `runtime recipe advance` supplies coordinates, the `activity` object is absent; the core does
not infer an issue from the branch, current directory or AI response. A directly planned command follows the
same rule. Use `command plan ... --activity-issue <number> --activity-session <session>` to opt in explicitly;
its context has `recipe` and `step` set to `null`. Omitting those options produces no activity context.
Notes from direct commands are stored with an empty `recipe` field and their full command name. The Discord
publisher accepts this form and displays the command without a recipe line.

During a long step, the recommended executor interface is to pass the received token rather than copying five
coordinate fields:

```sh
./.ai-evo/bin/ai-evo-skills work activity note \
  --context "$NOTE_CONTEXT" \
  --note-id controller-scan \
  --status progress \
  --message "Checking controller behavior"
```

`NOTE_CONTEXT` is the exact `step.activity.note_context` value. `--note-id` names one logical note within the
step and uses 1–64 lowercase letters, digits, dots, underscores or hyphens. Keep the same note id and message
when retrying or resuming the same observation. The core derives a stable `event_id` from the issue, session,
recipe, materialized step id, command and note id. Consequently a retry is idempotent, different `for_each`
iterations remain distinct, and multiple notes in one step use different note ids. A new workflow attempt has
a new session and therefore a separate identity. Do not use a timestamp or fresh UUID as the only retry
identity.

The deduplication key remains `(session, event_id)`. Repeating an identical event returns the existing event.
Reusing that key with a different message, status, command or recipe returns an explicit conflict and leaves
both `events.jsonl` and `current.json` unchanged. In context mode the command reports
`recorded: false`, `conflict: true` on stdout, writes the diagnostic to stderr and exits successfully so an
observability failure does not fail the command being observed. Other feed write failures have the same
best-effort result with `conflict: false`. Invalid caller input or an invalid context token still exits nonzero.
The executor should surface the diagnostic and continue its primary task.

The existing explicit interface remains supported for callers that already own event ids:
`activity note --issue <number> --session <session> --recipe <recipe> --command <command> --status progress
--event-id <stable-id> --message <description>`. It is strict: a conflicting explicit id exits nonzero. Use
`waiting` when a decision is needed and `failed` for an observed problem. Activity messages must be concise
descriptions, never raw command output, credentials or secrets.

A command that has just verified creation of a GitHub pull request may add
`--status completed --pull-request-url https://github.com/<owner>/<repo>/pull/<number>`. The URL is validated as a
canonical GitHub PR URL, stored as a modeled event field and therefore included in conflict detection. Use one
stable note id per PR, such as `pull-request-123-published`; retrying the same note is idempotent, while changing its
URL is a conflict. The Discord publisher renders the value on a separate clickable `Pull request:` line.

The core records automatic recipe and command start/completion/failure events under
`.ai-evo-work/issue-<number>/activity/events.jsonl` and updates the reconstructible `current.json` view.
Repeating the same transition does not duplicate its events. A command event reports invocation execution (`completed` or `failed`). A separate recipe event reports the validated outcome when the result has `schema_version: 1`, a typed `status`, and `reason`: `completed`/`adopted` map to completed, `input-required`/`incomplete` to waiting, and `blocked` to failed. That recipe event carries the optional, validated `outcome_status` enum; no new skill input or input-glossary key is created. The event is presentation evidence; the supervisor still checks its report and receipts before advancing. An automatic logger failure is reported on
stderr and does not change the recipe transition. Activity writes refuse an issue already found anywhere below
`archive/`, including categorized milestone paths, and never recreate its active `issue-<number>` root.

`runtime recipe advance` and `work activity note` write local worklog state only; neither calls Discord or any other
external service.

The optional [Discord issue activity publisher](discord-publisher.md) consumes this feed in a separate process.
It has its own retry and recovery state under the issue worklog and is never called by `runtime recipe advance`; recipe
execution therefore does not depend on Discord availability.

Keep the unmodified recipe plan and an ordered `results` array, initially empty. Immediately before each
execution, pass this JSON on stdin to `.ai-evo/bin/ai-evo-skills runtime recipe advance`:

```json
{"plan": "<the complete plan object, not a string>", "results": []}
```

The illustrative `plan` string above must be replaced by the actual JSON object. The command returns one
`ai-evo-recipe-transition` object with `version: "1.0"` and one of these statuses:

| Status | Payload | Coordinator action |
|---|---|---|
| `ready` | `step`: resolved command step | Execute only this step, then append its result record. |
| `skipped` | `result`: complete skipped record | Append it unchanged. Invoke no command and continue. |
| `failed` | `result`: first failed record | Stop. No later step may execute. CLI exits 1. |
| `complete` | `output`: recipe result | Return this string or structured skipped state unchanged. |

`ready`, `skipped` and `complete` exit 0. Invalid plans or journals exit 1 with a diagnostic on stderr and
no transition. A false condition is checked before resolving command inputs. For a ready step, the core
resolves every `with` reference and removes the consumed `when`; the authoritative original plan retains it.
Unresolved conditional steps are rejected by `runtime command execute` with an instruction to use `runtime recipe advance`.

For `application.mode: delegated`, send the entire returned step to `runtime command execute` on stdin. For `current`,
perform its resolved handoff directly. Do not replan either kind. Delegated children may not call `runtime recipe advance`.

Successful and failed records have these exact shapes:

```json
{"step": "detect", "status": "succeeded", "output": "complete command output"}
```

```json
{"step": "detect", "status": "failed", "exit_code": 17}
```

Use a nonzero exit code in 1–255; a current-mode failure without a native code can use 1. Stop immediately on
failure. Calling `runtime recipe advance` with that final failed record returns `failed`; adding any later record is
invalid. If correction is attempted under the existing session policy, resolve the failure before advancing
and keep one final outcome per step; the journal is not a retry history.

Journals must be a sequential prefix of planned steps, without duplicates, future results or missing output
fields. Success outputs must be strings; empty strings are valid. Missing or invalid outputs are errors,
never implicitly empty strings or false conditions. A failure or runtime validation error activates fail-fast.

For commands that call scripts, record the command's promised result: an exact token/JSON string or a report
based on the runner's evidence. Script failures must become task failures even if the native AI CLI exits 0.
The core does not validate command-specific token values or JSON fields. See the
[script output contract](command-scripts.md#define-the-script-and-command-contracts) and the
[context-dependent test example](../examples/runtime-tests/README.md).

## Skips and aggregation

A skipped record is generated by the core:

```json
{
  "step": "review",
  "status": "skipped",
  "output": {"type": "ai-evo-step-skipped", "step": "review", "reason": "condition-false"}
}
```

A skip is not a failure. Independent later steps still run. A condition reading a skipped output is false;
it never compares against the textual JSON of the marker. Conditions read prior result states, not the strings
prepared for command arguments. The core checks that recorded skips agree with the original conditions.

An unconditional downstream command may read a skipped output. Since command inputs remain strings, the core
serializes that marker as compact JSON text with sorted keys and no extra whitespace. Successful outputs pass
through unchanged. An aggregation command must explicitly handle this documented marker format as an omitted
branch and must not claim the skipped review completed. There is no implicit empty string, `null` or success result.
The typed journal remains authoritative: a successful command that happens to emit identical JSON is still a
success string in the journal, so aggregators should consume only outputs from commands they trust.

If the recipe's final reference points to a skipped step, `complete.output` is the structured marker itself,
not a JSON string. References to potentially skipped outputs are legal; they use these rules consistently,
including nested recipes. See the complete [Acme example](../examples/acme/README.md).

## Schemas and compatibility

The authoring schema remains `schemas/recipe.schema.json`. Runtime requests are checked against the packaged
`recipe-runtime.schema.json`; the core registers its `planned-step` URN locally, deriving it from
`execution-plan.schema.json` with typed unresolved inputs, optional conditions and current mode. No schema
lookup uses the network. Semantic checks additionally enforce reference ordering, session consistency,
condition and iteration capabilities, journal order and fail-fast.

On-disk protocol `1.0` remains unchanged: `when` is an optional, additive feature and does not itself require
migration. The separate mandatory recipe naming rule does require the migration linked above.
Plans without conditions retain their existing fields and behavior; existing coordinators may
continue their old loop for those plans. Older engines reject `when` under their strict authoring schema;
they cannot safely run conditional recipes. Update the engine and coordinator instructions together when
adopting this capability, available in engine `0.1.0-beta.3`.
`normalize` is another optional extension within this capability. Earlier engines reject that field through
their strict schemas rather than silently ignoring it; they must be updated to use conditions with `trim`.
`for_each` is also additive within protocol `1.0`; iterative plans advertise
`json-array-sequential-v1`. Coordinators must reject that capability unless they drive every transition through
`runtime recipe advance`. Earlier engines reject iterative authoring or runtime plans through their strict schemas.
The release keeps on-disk protocol `1.0`; regenerate execution snapshots when upgrading the engine.

## Typed outcome resolution

For a compiled recipe result whose output schema declares `x-ai-evo-resolution`,
`runtime recipe advance` adds a `resolution` object to its completion transition.
The host saves the same object as `resolution.json`. This describes the validated
result status, not whether the recipe is operationally finished. The command
execution receipt, recipe outcome and supervisor gate remain distinct. An action
from the resolution is only a suggested route; the next invocation rechecks its
input schema, current attempt, receipts and effect gates.
