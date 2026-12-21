# Authoring commands, recipes and profiles

[Back to the README](../README.md)

Start with the [first skill walkthrough](first-skill.md#create-your-first-skill), then use this reference
when extending the catalog. Keep the generated planning and handoff instructions when replacing task prompts.

## Create artifacts

```bash
./.ai-evo/bin/ai-evo-skills catalog create command review
./.ai-evo/bin/ai-evo-skills catalog create step approval
./.ai-evo/bin/ai-evo-skills catalog create recipe reviewed-change
./.ai-evo/bin/ai-evo-skills catalog create recipe team-review --catalog
./.ai-evo/bin/ai-evo-skills catalog create effort-profile careful
```

Commands and steps are always created in the shared catalog. `create command` writes to
`skills/catalog/commands`; `create step` writes to `skills/catalog/recipes/_steps`. Commands are directly
invocable, while steps are atomic services available only through recipes and are not published to native
skill directories. Recipes default to the local, Git-ignored `skills/custom/recipes`; `--catalog` creates a
directly invocable shared recipe under `skills/catalog/recipes`. Templates live under `.ai-evo/templates/`,
organized by artifact type. Generated `TODO` markers must be completed before validation and synchronization can succeed.
Creation validates project integration, storage and reserved names, but allows incomplete draft content.
For command and recipe inputs, select keys from `skills/catalog/recipe-input-glossary.yaml` or define them there first.
When a project has a glossary, `catalog validate` rejects unknown command and recipe input keys.
Use `./.ai-evo/bin/ai-evo-skills catalog describe recipe <name> --format markdown` or
`catalog describe cmd <name> --format text` to render the frontmatter description,
input requirements, defaults, types and finite choices without executing the skill.
Use `--format discord` for compact Discord Markdown with `!` invocation syntax. In a Discord
conversation, `<skill> --help` uses this format and posts the result in the current thread.
You can create several commands, recipes and profiles before completing them. All generated YAML is parsable;
`catalog validate`, `workspace publish` and planners still reject unresolved TODOs and invalid contracts.
Examples under `.ai-evo/examples/` are documentation and are never installed by `workspace init`.

Recipe names must be `<namespace>-recipe-<name>` in public, iteration and personal collections; directory
names, `SKILL.md` frontmatter, `recipe.yaml` and references to nested recipes must agree. New commands use
`<namespace>-cmd-<name>` and new steps use `<namespace>-step-<name>` consistently in their directory and
frontmatter. The complete skill name must fit within 64 characters, including its marker.

Pass short names to `catalog create`; it adds the namespace and the `cmd-`, `step-` or `recipe-` marker.
For commands, `create command review` produces `<namespace>-cmd-review`. Already prefixed names such as
`cmd-review` or `<namespace>-cmd-review` are rejected; pass `review`. Existing commands with legacy names
remain valid. To rename one, update its directory, frontmatter, planning instructions, invocations and recipe
`uses` references, then run `catalog validate` and `workspace publish`. See the
[naming rules and migration guide](recipe-naming-migration.md) for rejected forms and existing recipes.

## Command contract

Every command directory contains `SKILL.md` and `references/input.schema.json`. The formal interface links the input schema:

```yaml ai-evo-interface
input-schema: references/input.schema.json
execution-policy:
  workspace: read-only
  network: disabled
```

The schema is the single source of names, descriptions, required inputs, typed defaults and explicit codecs. Each property has a description and is either required or has a default. See [command input schemas](command-inputs.md) for a complete example and legacy compatibility. Unknown, duplicate and missing required inputs stop planning. Invocation uses `key=value`; quote values that contain spaces. Inline `inputs` remain supported for existing commands and steps.

Every command and step `SKILL.md` must contain exactly one H1 title, followed by these non-empty H2 sections
once and in this order: `Purpose`, `Interface`, `Procedure`, `Expected output`, `Constraints`, `Success criteria`
and `Examples`. Use the generated template as the starting point; do not add extra H2 sections or move these
sections to suit an individual skill.

Commands declare `execution: references/execution.json` with `kind: ai` or `kind: script`. Their interfaces contain `input-schema`, `execution-policy` and output contracts;
an `executor` field is invalid, including `executor: current`. Choose another executor only on a recipe
step to reuse the same command with different AIs.

Execution restrictions and native prompt delivery are described in the [execution reference](execution.md).

## Step contract

A step has the same formal interface and execution policy as a command, but lives under
`skills/catalog/recipes/_steps`, declares `ai-evo-kind: step` and `ai-evo-recipe-only: true`, and uses an
`<namespace>-step-<name>` name. A command must instead declare `ai-evo-recipe-only: false`.

Steps can appear in a recipe's `uses` field and are planned with that recipe. `runtime command plan` rejects them and
`workspace publish` does not publish them as directly invocable native skills. Use a step for approval preparation, worklog
management and gates whose meaning depends on outputs from other recipe calls.

> [!TIP]
> A useful way to recognize a step is to count its upstream results. If an operation requires outputs produced
> by two or more earlier commands or steps, model it as a recipe-only step. The recipe is responsible for
> coordinating those results and passing them together. Keep it as a command when direct invocation remains
> meaningful and it depends on at most one earlier operation.

### Calling project scripts

A command's `Procedure` may invoke a project script for deterministic detection, name generation,
validation or test execution. Store helpers under `.ai-evo-prj/scripts/` or use existing application tools;
keep command directories limited to `SKILL.md`. Document argv/stdin inputs, working directory, dependencies,
stdout format, failure statuses and side effects. Preserve exact tokens or JSON when another step consumes them.

The AI executes the helper under its resolved policy; recipes do not support shell steps. Confirm that the
selected adapter permits the script. The bundled restrictive Claude policies only allow the Git read wrapper,
so the [runtime-tests example](../examples/runtime-tests/README.md) selects Codex for project-script calls.
See [command scripts](command-scripts.md) for output contracts, verification and reusable patterns.

## Recipe contract

### Prefer direct, bounded recipes

Default to a directly invocable recipe with one to three meaningful operations and a result a developer can
review before choosing the next run. Good boundaries include issue specification, technical planning, one
work item, one review, or final verification. Keep inputs stable during that run and record the final
artifact as its checkpoint.

Nested recipes, loops, approval chains and recovery remain available for advanced integrations. Use them only
when the child unit is independently bounded and its inputs, outputs and retry behavior are stable. Do not use
them to automate an entire evolving issue: changed decisions otherwise invalidate a long prefix.

A recipe directory contains `SKILL.md` for its purpose, coordinator procedure and expected result, plus
`recipe.yaml` for its formal inputs, ordered steps and output. It may also contain a real `references/` directory
with supporting documents that the coordinator reads only when the recipe procedure calls for them. Reference
entries may be regular files or directories and may not be symbolic links. Other recipe-local files and
directories remain invalid. Start with the generated template and the
[review, verification and revision example](first-skill.md#compose-skills-into-recipes).

New recipes use `input-schema: references/input.schema.json` as the single source for names, descriptions, required fields, typed defaults and explicit codecs. See [recipe input schemas](recipe-inputs.md). Existing inline `inputs` mappings keep their original description and required/default rules. Each step has a unique
`id`, a `uses` reference to a command, step or recipe, and a `with` mapping matching that child's inputs.
`${{ inputs.name }}` reads a recipe input; `${{ steps.id.output }}` reads an earlier step's output.
Recipes form a directed acyclic graph and execute in declared sequence. Unknown skills, unknown inputs,
forward references, duplicate step ids and direct or indirect cycles are validation errors.
`outputs.result.value` is the single public recipe result.

Recipe `SKILL.md` files use the same H1 and ordered H2-section contract as commands and steps. In `with`,
`when.value` and `for_each.items`, a `${{ ... }}` reference must occupy the complete value.
`outputs.result.value` must likewise be a complete reference to an existing step output. For example,
`issue: "${{ inputs.issue }}"` is valid, while `constraints: "Review issue ${{ inputs.issue }}"` is invalid.
Pass the referenced value as its own child input, or use a literal value when the surrounding text is fixed.

Store a recipe under `skills/catalog/recipes/_iterations/<recipe-name>` when it represents a technical unit
consumed by another recipe and its inputs do not form a useful direct invocation. The engine validates and
expands these recipes through `uses`, but rejects them as root plans and does not publish them to native skill
directories. Their directory still contains the same `SKILL.md`, `recipe.yaml` and optional `references/`
contract as other recipes.

There is no separate `create iteration` command. Create the recipe with `create recipe <name> --catalog`, then
move its complete directory from `skills/catalog/recipes/<recipe-name>` into
`skills/catalog/recipes/_iterations/<recipe-name>` before other recipes reference it. Keep the recipe name
unchanged. Run `catalog validate` after the move; `workspace publish --dry-run` should omit both `_iterations` recipes and `_steps`.

The two underscore directories are reserved collections:

| Collection | Kind | Root planning | Native publication |
|---|---|---|---|
| `recipes/<recipe-name>` | Shared recipe entrypoint | Allowed | Published |
| `recipes/_iterations/<recipe-name>` | Nested technical recipe | Rejected | Not published |
| `recipes/_steps/<step-name>` | Atomic recipe-only step | Rejected | Not published |
| `custom/recipes/<recipe-name>` | Personal recipe entrypoint | Allowed | Published locally |

### Executor selection

A directly invocable recipe always uses the invoking AI as its coordinator and is published to every enabled
AI. A top-level `executor` field is invalid, including `executor: current`. Each step may declare a literal
`executor: claude`, `executor: codex`, another installed adapter
ID, or `executor: current`. To select the executor when a recipe is invoked, a step may instead reference one
of that recipe's inputs, for example `executor: "${{ inputs.command_executor }}"`. The input must resolve to
`current` or to an installed adapter ID. Executor is recipe metadata, never a command input.

```yaml
steps:
  - id: review
    uses: acme-cmd-review
    executor: claude
    with:
      target: HEAD
  - id: verify
    uses: acme-cmd-verify
    executor: codex
    with:
      review: "${{ steps.review.output }}"
```

An omitted step executor uses the calling recipe's AI.
Use an omitted executor when a command should inherit the recipe's AI; use the shared `command_executor` input
only when the caller must be able to override the AI for the recipe's commands.
For a nested recipe, an explicit adapter selects that call's AI context; steps without their own executor
inherit it, including through further nesting. `current` means the calling recipe's AI context. Overrides
are local to the call and do not affect later sibling steps or standalone invocations. The root coordinator
continues driving the flattened plan; commands assigned to an explicit adapter run through delegated execution.
Command execution policies and the selected effort profile still apply to the resolved adapter.

For a complete Claude → Codex → Claude feedback round, see the
[recipe walkthrough](first-skill.md#compose-skills-into-recipes). It passes Codex's verification output back
to a Claude revision step alongside the original review. Declare each further round as additional steps;
the [runtime protocol](recipe-runtime.md#how-ais-exchange-results) explains how the coordinator supplies
inputs and records outputs.

All referenced executors must be known to the engine, and all adapters reachable from a published recipe
must be enabled, even in skipped branches. Command and recipe publication is independent of step executors.

### Migrating existing executor declarations

Remove `executor` from command interfaces and the top level of `recipe.yaml`. Place any required delegation
on the calling recipe steps. A command invoked directly always uses the invoking AI; recipes likewise have
no fixed coordinator. The validator rejects old declarations without rewriting them. After updating the
catalog, regenerate plans and run `catalog validate` and `workspace publish`. This is an incompatible beta change within protocol `1.0`.

### Conditions

Steps may declare `when` to compare an input or earlier result with a literal string. Equality is exact by
default; optional `normalize: trim` tolerates outer whitespace without changing the recorded output.
All branches are validated before execution, including branches that will be skipped. Keep the generated
`runtime recipe advance` coordinator loop to resolve outputs and evaluate conditions. The [runtime protocol](recipe-runtime.md)
defines the condition syntax, typed placeholders, nested recipes and skipped results.

### Sequential iteration

A recipe may invoke a child recipe once for every item in a JSON array produced by an input or an earlier
step. Declare `for_each.items` on the child recipe call and map the complete current item with `${{ item }}`:

```yaml
steps:
  - id: discover
    uses: acme-cmd-discover-work
  - id: implement
    uses: acme-recipe-implement-work
    for_each:
      items: "${{ steps.discover.output }}"
    with:
      work_item: "${{ item }}"
```

`for_each` accepts only a complete reference and may invoke only a recipe. The referenced value must resolve
at runtime to a JSON array. Items run in array order and each child recipe completes before the next begins.
String items are passed unchanged; every other JSON item is passed as canonical compact JSON. The loop output
is a JSON array containing each child recipe result in the same order. An empty array produces `[]` without
running the child. `when` cannot be combined with `for_each`, and nested `for_each` is not supported.

Use iteration when the number of work items is known only after an analysis step. Keep a fixed sequence as
ordinary recipe steps when its size is known while authoring.

## Effort profiles

`--ai-effort-profile=<name>` selects one complete profile for a command or entire recipe. When omitted, the
planner uses `<namespace>-default`. Profiles are isolated: they do not inherit from one another.

A project may enable `skills/config/model-routing.yaml` with `policy.selection: enforced`. The command
planner then selects the native model for the command's profile and adapter, and recipe planning makes this
choice independently for every command step. It also applies that command's reasoning level. A routed step runs in delegated mode so that its `--model`
argument takes effect. Commands listed in `current_mode_commands` remain in the invoking AI session when
their resolved executor is `current`; use this only for commands that must hold a live dialogue. A conversation
turn is already delegated and still receives the routed model. The project must list every catalog command
when enforcement is enabled. The model route does not change the command's capability policy.

For conversation turns without an enforced catalog command route, the bridge can override the model and
reasoning effort by conversation role in its adapter-specific `model-routing.json`. An enforced catalog
route supplies both choices for that command. The conversation bridge can select a separate catalog AI for direct issue skill invocations and supervisor-planned recipes; explicit recipe step executors still take precedence. See [conversation model and reasoning routing](conversation-channels.md#conversation-model-and-reasoning-routing).

For a command listed in `escalations.deep.commands`, `runtime command plan --deep-reason TEXT` selects the
deep model for that one invocation. For a recipe, pass `runtime recipe plan --deep-step STEP_ID=REASON` for each
eligible command step requiring the deeper model. A missing reason, unknown step, or ineligible command is
rejected. The ordinary steps of that recipe keep their own lower-cost models.

| Parameter | Values | Purpose |
|---|---|---|
| `reasoning.level` | `low`, `medium`, `high` | Requested reasoning depth |
| `resources.subagents` | `disabled`, `enabled`, `auto` | Whether delegated subagents may be used |
| `resources.network` | `disabled`, `enabled`, `auto` | Network resource preference; command policy may be stricter |
| `execution.concurrent-on-same-worktree` | boolean | Whether concurrent work may share one checkout |
| `execution.reuse-session` | `never`, `correction-only`, `always` | When a delegated session may be resumed |
| `output.delivery` | `final-only`, `streaming` | Final-only or intermediate output delivery |
| `output.verbose-logs` | `full`, `summarize`, `errors-only` | Amount of command and tool output reported |
| `tests.strategy` | `minimal`, `necessary`, `full` | Expected breadth of verification |
| `tests.repeat-passed` | boolean | Whether unchanged successful tests may run again |
| `context.repeat-readable-content` | boolean | Whether worktree content may be copied into prompts |
| `context.repository-exploration` | `targeted`, `auto`, `exhaustive` | Breadth of repository exploration |
| `report.profile-application` | `none`, `summary`, `full` | Amount of profile detail reported |

Here, `auto` leaves the resource decision to the executing AI. Effort profiles express resource and reporting
strategy; command execution policies express mandatory restrictions.

### Project capabilities for fixed local operations

When the core needs a catalog-specific operation, map its semantic role in the
project configuration. `execution-capabilities.yaml` accepts `skill_roles`
(role to existing catalog skill), `capability_roles` (role to declared
capability), and `script_roles` (role to executable in `.ai-evo-prj/scripts`).
The loader rejects references to missing targets. Conversation-specific command
roles, such as `handoffs.issue_base_record`, belong in
`skills/config/conversation-routing.yaml` and must resolve to an existing command.
See the Acme configuration for available role names; projects declare only the
roles their workflows use.

A project can declare `skills/config/execution-capabilities.yaml` (schema:
`schemas/project-capabilities.schema.json`). Capability names must use the project
namespace. Each entry names an executable basename under `.ai-evo-prj/scripts`,
a fixed operation, whether arguments are accepted, and supported workspace modes:

```yaml
version: '1.0'
capabilities:
  acme.local-commit:
    script: acme-git-local
    operation: commit
    arguments: true
    workspaces: [read-write]
```

A command requires it through `execution-policy.capabilities`. The Claude adapter
constructs a scoped Bash allow rule for that operation; it never grants generic
Bash. The project script must validate data arguments and perform only the declared
operation without accepting arbitrary commands. Missing executables, unsupported
adapters, incompatible workspace modes and conflicting denies fail planning.
Adapter policy baselines incorporate these grants; profile and invocation ceilings
remain restrictive.

Use a hybrid policy: recipe instructions define the authorized objective and
local-only writes, capabilities grant required operations, and
`deny-capabilities: [git.remote-write, github.remote-write]` veto known publication
and remote mutation commands. Denies take precedence. These mappings are command
patterns, not a network firewall or an exhaustive classification of remote writes.
Authorized scripts and configured Git hooks remain trusted code. Remote reads can
use the dedicated read capabilities without authorizing remote writes.

## Compiled recipe outputs

New recipes declare `outputs.result.template`, `outputs.result.schema` and optional
`outputs.result.presentations.markdown`, relative to the recipe directory. Files
must be regular files inside that directory, without symlink components. Legacy
`outputs.result.value` remains supported, mutually exclusive with templates.

JSON templates are JSON values. A reference is an object containing `$value` with
an entire `${{ inputs.name }}` or `${{ steps.id.output }}` expression, optional
`decode: json` and optional `pointer: /field/0`. Other objects and arrays are
compiled recursively. Raw references preserve their type; JSON decoding is
explicit and rejects malformed JSON. Missing fields are errors; explicit JSON
null is preserved. Skipped steps remain typed markers, never invented success
values. A schema must explicitly accept a marker if a recipe can finish that way.
Loops expose their aggregated output; template-local step names are unavailable
outside the loop. There is no expression evaluation or output-to-output reference.

Catalog validation loads all files, checks schemas and references. Plans snapshot
the contracts and bind references to expanded step IDs, including nested recipes
and loop iterations. Runtime compilation validates before completing. Schemas use
Draft 2020-12 and local fragment references only; remote retrieval is forbidden.
The canonical machine result remains `complete.output`, a JSON string, preserving
the transport contract. JSON whitespace is canonicalized; step journals and their
hashes remain unchanged. Nested recipes supply this same validated JSON string.

Markdown templates are rendered by `ai_evo_skills.output_markdown`, also used by
`recipe_output.present`. The standalone script validates JSON against the schema
and builds the complete presentation before writing stdout:

```bash
.venv/bin/python -m ai_evo_skills.output_markdown \
  --json result.json --schema output.schema.json --template output.md.tpl
```

- `{{ /field }}`: escaped scalar; null becomes an em dash, booleans Sì/No.
- `{{ list /items }}`: bullet list, including recursively formatted objects.
- `{{ fields /object }}`: labeled fields, with nested lists for structured data.
- `{{ table /items | Name=/name | Result=/result }}`: explicit columns. Optional
  missing cells become em dashes; pipes are escaped and line breaks use `<br>`.
- `{{#has /field}}...{{/has}}`: optionally nested section, rendered when the
  pointer exists and is not null. False, zero and empty arrays are present values.
- `{{ markdown /report }}`: explicit insertion of already-authored Markdown.
  This is an opt-in to preserve content formatting, not HTML sanitization.

Pointers follow JSON Pointer escaping (`~0`, `~1`). The only operations are these
fixed directives: no expressions, includes or executable code. Missing ordinary
placeholders, invalid syntax and incompatible types fail rendering. Empty lists
and tables show “Nessuno.”. Legacy whole-result placeholders remain supported but
render structured values as labeled lists instead of JSON. Template validation
runs during catalog loading and snapshot validation as well as standalone use.

The runtime exposes `presentations.markdown`. The host runner persists
`complete.json` and `output.md`; downstream machine consumers retain JSON.


### Discord recipe results

The same Markdown template can target Discord with `--format discord`. Pipe tables
become labeled records; pre-authored Markdown tables are adapted too, while fenced
code is preserved. No second data source or project-specific formatter is needed.
The runtime adds `presentations.discord`, and the host writes `output.discord.md`.

Explicit recipe invocations on Discord use the verified presentation when available.
For supervisor runs with autopilot disabled, completed host recipe results from the
current turn precede the supervisor's next-step guidance. The bridge recomputes each
presentation from `plan.json` and `results.json` and compares its machine output to
`complete.json`; missing, partial or mismatched receipts are not presented as success.
Autopilot keeps the existing concise supervisor replies. Plan revision and plan-info
retain their specialized validation and action handling. The normal Discord delivery
layer still splits long responses and disables unsolicited mentions. This is a local
code change; running bridges need their normal update/restart before using it.


### Reusable output transformers

See the [core component map](component-map.md) to choose between catalog help,
JSON compilation, template rendering, reusable transformers and message delivery.

`ai_evo_skills.output_transformers` exposes `MarkdownTransformer`,
`DiscordTransformer` and the `OutputTransformer` protocol. They accept resolved
values, not JSON pointers, templates or filenames:

```python
from ai_evo_skills.output_transformers import DiscordTransformer

transformer = DiscordTransformer()
text = transformer.table(["Branch", "Verified"], [["feature", True]])
text += "\n\n" + transformer.list(["Tests passed", "Ready for review"])
```

Both classes provide `value`, `list`, `fields`, `table(headers, rows)` and
`markdown`. Structured cells remain readable; empty tables and lists retain the
existing placeholder text. Rows must have the same width as the headers. The
`markdown` method explicitly handles pre-authored Markdown, including Discord's
adaptation of tables outside code fences.

`output_markdown.render(template, value, format="discord")` selects the class
through `get_transformer`; callers may instead pass `transformer=instance` to
reuse or extend the protocol. When supplied, the instance takes precedence over
`format`. Parsing, pointer resolution and optional sections stay in the template
renderer. CLI file/schema handling remains in `output_markdown.main`. Recipe
runtime rendering and the Discord receipt reader use the same path. Existing
CLI arguments, template syntax and helper imports remain compatible.

### Direct mechanical commands

Declare `input-schema` and `execution` next to `output-schema`, and use `kind: script` in the execution file to execute a project capability without invoking an AI. The complete file layout, typed codecs, argument grammar, trust boundary and migration checklist are in [Deterministic command scripts](command-scripts.md). Legacy declarations keep their existing execution path. New commands use the [general execution contract](command-execution.md).

New commands use [external input schemas](command-inputs.md) as their single source of metadata, defaults and codecs, whether executed by an AI or script. Existing inline interfaces remain supported.

Command output schemas and templates work independently of the executor; see [command output contracts](command-outputs.md), including explicitly preserved text protocols.
