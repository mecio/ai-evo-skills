---
name: <namespace>-cmd-<skill-name>
description: "TODO: explain when the AI must use this atomic command and what result it produces."
metadata:
  ai-evo-kind: command
  ai-evo-version: "1.0"
  ai-evo-recipe-only: false
---

# TODO: command title

## Purpose

TODO

## Interface

Choose input keys from `../../recipe-input-glossary.yaml`. Define missing keys
there before adding them to this interface; `catalog validate` rejects unknown
keys.
When invoked with only `--help`, run `.ai-evo/bin/ai-evo-skills catalog describe cmd <namespace>-cmd-<skill-name> --format markdown`
and return its stdout without planning or executing the command.

```yaml ai-evo-interface
execution-policy:
  workspace: read-write
  network: auto
execution: references/execution.json
input-schema: references/input.schema.json
output-schema: references/output.schema.json
output-template: references/output.tpl.json
output-markdown: references/output.md.tpl
```

## Procedure

1. When an `ai-evo-execution-handoff` is supplied, execute its resolved task directly and skip steps 2-4.
2. Otherwise run `.ai-evo/bin/ai-evo-skills runtime command plan <namespace>-cmd-<skill-name>` with the current adapter, the received
   inputs and the optional `--ai-effort-profile`.
3. Stop if planning or validation fails.
4. Apply the returned working directory, execution mode, native CLI arguments, prompt delivery, policy
   instructions and profile instructions. When `prompt_delivery` is `stdin`, send the complete prompt through
   standard input and never append it to the CLI arguments. For delegated execution, pass the complete
   resolved plan JSON to `.ai-evo/bin/ai-evo-skills runtime command execute` on stdin.
5. TODO
6. For `mode: current`, save the native result and finalize it using the resolved plan:
   `.ai-evo/bin/ai-evo-skills runtime command finalize --plan plan.json --input native.stdout --artifacts-dir result-01`.
   Return its stdout only on exit 0; exit 3 is a pause. Preserve artifacts on failure and
   correct the output without repeating effects. Delegated execution already finalizes its result.

## Expected output

TODO

## Constraints

- TODO

## Success criteria

- TODO

## Examples

```text
/<namespace>-cmd-<skill-name>
```
