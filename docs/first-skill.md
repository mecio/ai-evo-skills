# From a reusable prompt to your first skill

Checking workspace installation and configuration? Run `.ai-evo/bin/ai-evo-skills status`
(or `info`) for [required setup and optional integrations](repository-status.md).


For guided installation, catalog selection and optional integrations, run
`bin/ai-evo-skills core wizard`. See the [setup wizard guide](setup-wizard.md);
rerun it at any time to configure previously skipped options.


[Back to the README](../README.md)

This walkthrough installs the engine, publishes a complete review skill, and shows how to reuse it in recipes.
Use `acme` as the example namespace and run shell commands from the application repository after initialization.
Check the [requirements](../README.md#requirements) before starting.

To start from complete files, use the [Acme workflow catalog](../examples/acme/README.md): a production-style
GitHub delivery workflow with commands, recipes and configurable helper scripts. This walkthrough explains how to
author the pieces yourself.

## Install and initialize

Choose a tag from [GitHub Releases](https://github.com/mecio/ai-evo-skills/releases), preferring a stable release
when available. Read the selected release's notes and README. Replace `<release-tag>` with its exact tag,
then run initialization from the cloned core checkout. The command asks for the existing application Git root,
namespace, AI adapters and physical locations for the project and work directories. Press Enter at the directory
prompts to create sibling directories next to the core, named from the normalized application root directory:

```bash
git clone --branch '<release-tag>' https://github.com/mecio/ai-evo-skills /chosen/path/ai-evo-skills
/chosen/path/ai-evo-skills/bin/ai-evo-skills core install
cd /chosen/path/ai-evo-skills
bin/ai-evo-skills workspace init
cd /path/to/project
.ai-evo/bin/ai-evo-skills workspace setup
```

For automation, pass `--project-root /path/to/project --namespace acme --adapter codex --adapter claude` to
`workspace init`; `--project-dir` and `--work-dir` override the sibling defaults. The target must already be an
application Git repository. The command creates only directories and links for the AI areas; it does not run
`git init` in the project or work directories. An existing valid area link is reused; a conflicting path is
reported without replacement. Enable only the adapters you use. The namespace must contain 3–6 lowercase ASCII
letters; all examples below use `acme`. `workspace init` creates project configuration and missing client entrypoints. An existing
`AGENTS.md` must already reference `.ai-evo-prj/entrypoint.md`; initialization checks it. Existing
`CLAUDE.md` files are accepted without that reference, and both files preserve their contents.

From the core checkout, `workspace init` links `.ai-evo`, `.ai-evo-prj` and `.ai-evo-work` into the target. It
creates the physical project and work directories beside the core by default, initializes the project templates,
and writes Git ignore rules in the application, project and work directories. Git versioning of the latter two
is a separate choice. Invoking `workspace init` from an already linked application checkout remains supported;
that mode uses existing paths and creates missing project and work directories in the checkout.
`workspace setup` checks the core, project and work prerequisites, then the developer-local providers declared or
detected by the project. The initial manifest is empty, so a new project reports ready without creating provider
secrets. Optional integrations can be skipped for the current run;
missing non-skipped values stop with an exact guide link. See [developer-local setup](setup-sync.md).

The generated catalog separates public entrypoints from recipe internals. Commands live under
`skills/catalog/commands`, shared recipes directly under `skills/catalog/recipes`, recipe-only steps under
`skills/catalog/recipes/_steps`, and nested technical recipes under `skills/catalog/recipes/_iterations`.
Only commands and recipe entrypoints are published to the client skill directories.

Put shared project guidance in `.ai-evo-prj/entrypoint.md` and its directives. To reuse an existing external
specification directory, supply its path at the project-directory prompt or with `--project-dir`; an already
valid `.ai-evo-prj` link is also reused. See [project setup](project-setup.md) for the
full layout, shared worktrees and publication settings.

## Create your first skill

Suppose your team repeatedly asks for a review of a Git diff, with findings supported by file and line
references. Store that prompt once as a command:

```bash
./.ai-evo/bin/ai-evo-skills catalog create command review
```

Open `.ai-evo-prj/skills/catalog/commands/acme-cmd-review/SKILL.md` and replace its generated draft with this complete
example. **Purpose**, the review steps in **Procedure**, and **Expected output** capture the reusable prompt;
**Interface** declares what changes between invocations. The first procedure steps preserve the engine handoff.

````markdown
---
name: acme-cmd-review
description: Review a Git diff without modifying files and report actionable findings with evidence.
metadata:
  ai-evo-kind: command
  ai-evo-version: "1.0"
  ai-evo-recipe-only: false
---

# Review a Git diff

## Purpose

Find actionable regressions in tracked changes relative to a Git target, using the team's review criteria.

## Interface

```yaml ai-evo-interface
execution-policy:
  workspace: read-only
  network: disabled
input-schema: references/input.schema.json
output-schema: references/output.schema.json
execution: references/execution.json
output-template: references/output.tpl.json
output-markdown: references/output.md.tpl
```

## Procedure

1. If an `ai-evo-execution-handoff` is supplied, use its resolved inputs, working directory, policy and
   profile instructions; continue at step 4 without planning again.
2. Otherwise run `.ai-evo/bin/ai-evo-skills runtime command plan acme-cmd-review` with `--adapter` set to the current
   adapter, each received input passed as `--input key=value`, and any requested `--ai-effort-profile`.
   Stop if planning or validation fails.
3. Pass the complete resolved plan JSON to `.ai-evo/bin/ai-evo-skills runtime command execute` on stdin.
   Return its output and stop; the delegated AI performs the review below.
4. Read `.ai-evo-prj/entrypoint.md` and the project directives relevant to the changed files and focus.
5. Use `.ai-evo/bin/ai-evo-git-read rev-parse "<target>"` to resolve the supplied target to a commit;
   replace the placeholder with the input value and stop if resolution fails. Use the same wrapper's
   `status` and `diff "<resolved-commit>"` operations to inspect the tracked changes. Follow the resolved
   policy instructions for all reads.
6. Check the changed code and directly affected callers for regressions, emphasizing `focus`.
   Report only findings supported by concrete evidence. Mention untracked files as outside this review.
7. Produce the report below. State verification limits; do not run checks requiring writes or network.
8. For current-AI execution, finalize the resolved plan and report with `runtime command finalize
   --plan plan.json --input native.stdout --artifacts-dir result-01`; return stdout only on exit 0.
   Delegated execution performs the same validation automatically. Never repeat effects to repair formatting.

## Expected output

A Markdown report identifying the target and focus, with findings ordered by priority. Each finding includes
file and line references, its impact and supporting evidence. If none are found, say so and list review limits.

## Constraints

- Do not modify files or access the network.
- Keep exploration focused on the diff and its relevant dependencies.

## Success criteria

- Every reported finding is supported by the inspected code.
- The report distinguishes completed checks from limitations and leaves the working tree unchanged.

## Examples

```text
$acme-cmd-review target=HEAD focus=security
/acme-cmd-review target=HEAD focus=security
```
````

Keep the scaffolded `execution.json` with `kind: ai`. Replace the following generated reference files
so they match the review protocol, and register `target` and `focus` in the input glossary.

<!-- first-skill-file: references/input.schema.json -->
`references/input.schema.json`:

```json
{"type":"object","additionalProperties":false,"properties":{"target":{"type":"string","minLength":1,"description":"Local Git commit or ref"},"focus":{"type":"string","description":"Review focus","default":"correctness"}},"required":["target"]}
```

<!-- first-skill-file: references/output.schema.json -->
`references/output.schema.json`:

```json
{"type":"string","x-ai-evo-output-format":"text","minLength":1,"description":"Markdown review report; preserve the text protocol."}
```

<!-- first-skill-file: references/output.tpl.json -->
`references/output.tpl.json`:

```json
{"$value":"${{ steps.command.output }}"}
```

<!-- first-skill-file: references/output.md.tpl -->
`references/output.md.tpl`:

```text
{{ markdown }}
```

Validate the completed skill, preview publication, then synchronize it:

```bash
./.ai-evo/bin/ai-evo-skills catalog validate
./.ai-evo/bin/ai-evo-skills workspace publish --dry-run
./.ai-evo/bin/ai-evo-skills workspace publish
```

In a client session opened in the application repository, invoke it with:

| Client | Invocation |
|---|---|
| Codex | `$acme-cmd-review target=HEAD focus=security` |
| Claude Code | `/acme-cmd-review target=HEAD focus=security` |

`HEAD` reviews staged and unstaged tracked changes against the latest commit. Use another local ref to change
the comparison. Next time, invoke the same skill with new inputs; its review instructions remain in the catalog.
Update that source when the team's prompt improves, then validate and synchronize again.

### Shorter invocations with fixed choices

> [!TIP]
> Put recurring choices in the skill or recipe input schema so callers can omit them. Remove `target`
> from `required`, give its property `default: HEAD`, and set the `focus` property default to `security`. With these defaults, `$acme-cmd-review` is enough; explicit inputs can still override them.
>
> For a fixed specialization, a recipe can pass literal `target: HEAD` and `focus: security` in a step's
> `with` mapping to a command or nested recipe that accepts those inputs, without exposing them as recipe
> inputs. A specialized command can instead state those fixed choices in its procedure and omit the
> corresponding inputs from its interface.
>
> Give the variant a descriptive name, such as `acme-cmd-review-security` or `acme-recipe-review-security-head`,
> so its invocation communicates the built-in choices. The name describes the behavior; the defaults,
> mappings or instructions implement it. Keep the artifact name and its references consistent when renaming.
>
> For example, create a recipe with `create recipe review-security-head --catalog`, complete its generated
> `SKILL.md`, and use this `recipe.yaml` to reuse the `acme-cmd-review` command above:
>
> ```yaml
> version: "1.0"
> name: acme-recipe-review-security-head
> input-schema: references/input.schema.json
> steps:
>   - id: review
>     uses: acme-cmd-review
>     with:
>       target: HEAD
>       focus: security
> outputs:
>   result:
>     value: "${{ steps.review.output }}"
> ```
>
> Set that recipe input schema to an object with empty `properties` and `additionalProperties: false`.
> After `catalog validate` and `workspace publish`, invoke `$acme-recipe-review-security-head` in Codex or
> `/acme-recipe-review-security-head` in Claude Code. Both choices are already stored in the recipe;
> callers supply no parameters and the review prompt stays in the shared command.

## Compose skills into recipes

A recipe reuses command prompts and passes results between steps, including steps executed by different AIs.
For example, Claude can review a change, Codex can verify its findings, and Claude can revise the report
using Codex's feedback. The AI where you invoke the recipe coordinates all three calls.

Use commands for reusable operations that are meaningful on their own. Use `create step <name>` when an atomic
service only makes sense inside recipe coordination; the generated source is stored under
`skills/catalog/recipes/_steps` and will not appear as a native skill. Use an `_iterations` recipe when the
internal unit is itself a composition, such as one complete work-item cycle repeated with `for_each`.

```bash
./.ai-evo/bin/ai-evo-skills catalog create recipe reviewed-change --catalog
```

This creates `acme-recipe-reviewed-change` with a `SKILL.md` and `recipe.yaml`. Complete the generated
`SKILL.md` descriptions while preserving its coordinator procedure. The following illustrative `recipe.yaml`
assumes three completed shared commands:

- `acme-cmd-review`, accepting `target`, produces the initial review.
- `acme-cmd-verify`, accepting `target` and `review`, checks each finding against the diff and returns
  feedback identifying supported findings, unsupported claims and required corrections.
- `acme-cmd-revise-review`, accepting `review` and `feedback`, revises the original report using that feedback
  and returns the final review. Its prompt should preserve supported findings and remove or correct unsupported claims.

Author the verification and revision commands with those input contracts and instructions; recipe creation
does not create them. Leave executor declarations out of command interfaces and enable both adapters.
The recipe chooses the executor for each call. Define `target` in its external input schema as a
required nonempty string, using the command schema above without `focus`.

```yaml
version: "1.0"
name: acme-recipe-reviewed-change
input-schema: references/input.schema.json
steps:
  - id: review
    uses: acme-cmd-review
    executor: claude
    with:
      target: "${{ inputs.target }}"
  - id: verify
    uses: acme-cmd-verify
    executor: codex
    with:
      target: "${{ inputs.target }}"
      review: "${{ steps.review.output }}"
  - id: revise
    uses: acme-cmd-revise-review
    executor: claude
    with:
      review: "${{ steps.review.output }}"
      feedback: "${{ steps.verify.output }}"
outputs:
  result:
    value: "${{ steps.revise.output }}"
```

After completing all three commands and the recipe, run `catalog validate` and `workspace publish`, then invoke
`$acme-recipe-reviewed-change target=HEAD` in Codex or `/acme-recipe-reviewed-change target=HEAD` in Claude.
The invoking AI remains the coordinator regardless of the executors selected for individual steps.

The coordinator records Claude's complete review output. The engine resolves `steps.review.output` into
the verification command's `review` input, so Codex can inspect those findings. The final Claude step receives
both the original review and Codex's feedback as explicit inputs. The recipe returns the revised report.
These inputs carry the exchange; conversation history is not automatically shared between executors.

Feedback rounds are declared steps: another verification or revision requires another step with its own id
and references to earlier results. The recipe does not automatically repeat until an AI is satisfied.
Steps run in declared order and stop on failure; forward references and dependency cycles are rejected.
See [how AIs exchange results](recipe-runtime.md#how-ais-exchange-results) for the coordinator's runtime responsibilities.

For a workflow combining AI judgment with deterministic tools, try the
[runtime-tests example](../examples/runtime-tests/README.md): a command calls a script to identify the PHP
context, the recipe selects applicable test suites, and a reporting command consumes their results.
The [script guide](command-scripts.md) also describes reusable patterns for project command scripts.

Without `--catalog`, recipes are created under `skills/custom/recipes` and ignored by Git. Commands always
belong to the shared catalog. Recipe names use `<namespace>-recipe-<name>`; command names use
`<namespace>-cmd-<name>`. Pass only the short name to `catalog create`. See [authoring](authoring.md) for contracts,
effort profiles and draft completion, and [recipe naming migration](recipe-naming-migration.md) for older catalogs.
