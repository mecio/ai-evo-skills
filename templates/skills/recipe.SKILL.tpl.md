---
name: <namespace>-recipe-<skill-name>
description: "TODO: explain when the AI must use this recipe and what final result it produces."
metadata:
  ai-evo-kind: recipe
  ai-evo-version: "1.0"
---

# TODO: recipe title

## Purpose

TODO

## Interface

The formal interface is defined in `recipe.yaml`. Choose input keys from
`../../recipe-input-glossary.yaml` for shared recipes, or from the same project
glossary under `skills/catalog/` for personal recipes. Define missing keys in
the glossary before using them in `recipe.yaml`; `catalog validate` rejects
unknown keys.
The recipe's `flow.areas` groups every root step once; `flow.transitions`
declares allowed moves between areas. `RecipeEntry` validates the inputs
through the catalog schema before the runtime plans the steps.
When invoked with only `--help`, run `.ai-evo/bin/ai-evo-skills catalog describe recipe <namespace>-recipe-<skill-name> --format markdown`
and return its stdout without planning or executing steps.

## Procedure

1. Run `.ai-evo/bin/ai-evo-skills runtime recipe plan <namespace>-recipe-<skill-name>` with the current adapter, the received
   inputs and the optional `--ai-effort-profile`.
2. Keep the complete plan and an initially empty ordered `results` array. Before each step, send
   `{"plan": <complete plan>, "results": <recorded results>}` as JSON on stdin to
   `.ai-evo/bin/ai-evo-skills runtime recipe advance`. The core resolves typed output references and evaluates `when`
   using exact string equality and any explicit `normalize: trim`; never alter recorded output or evaluate conditions yourself.
3. On `skipped`, append the returned `result` unchanged and continue without invoking the command.
   On `ready`, execute only the returned `step`: send it to `.ai-evo/bin/ai-evo-skills runtime command execute` on stdin
   for delegated mode, or apply its resolved handoff directly for current mode. Do not replan children.
4. Record success as `{"step": "<id>", "status": "succeeded", "output": "<complete output>"}`. Preserve
   whitespace. A skipped upstream output is passed to command inputs as JSON text describing the skip;
   aggregation commands must interpret that text as an omitted branch, not a successful test result.
5. On failure, record `{"step": "<id>", "status": "failed", "exit_code": <nonzero code>}` and stop.
   Never execute later steps after a failure or a runtime validation error. A skip is not a failure.
6. Repeat `runtime recipe advance` until `complete`, then return its `output` unchanged, including a structured
   skipped result if the recipe's final output names a skipped step. Read `.ai-evo/docs/recipe-runtime.md`
   for the full protocol, including nested recipe conditions.

## Expected output

TODO

## Constraints

- TODO

## Success criteria

- TODO

## Examples

```text
/<namespace>-recipe-<skill-name>
```

For structured results, declare JSON template/schema and optional Markdown
presentation in recipe.yaml. The runtime compiles the result; do not ask the AI
to produce the final recipe output. See the compiled-output contract in authoring.

For a managed conversation, model each turn as a phase of this same recipe and
keep the pending session and attempt stable. Declare the dialogue step in its
own area, validate its structured output, and report the outcome after the
dialogue guard. Register the station's handoff in project conversation routing
only once those phases, checkpoints, and gates work for every adapter.
