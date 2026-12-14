# Command input schemas

New commands declare `input-schema: references/input.schema.json` in their `ai-evo-interface` block, without an inline `inputs` mapping. This works for AI commands and direct scripts. Keep execution policy in the interface; execution kind does not determine whether inputs can be validated. New commands declare the [general execution contract](command-execution.md).

The schema is the single source of names, descriptions, required fields, typed defaults, codecs and constraints. The format is shared with [recipe inputs](recipe-inputs.md): an object root, declared properties, `additionalProperties: false`, a description on each property, and exactly one presence rule (required or default). Use `x-ai-evo-codec` for explicit `integer`, `boolean` or `json` decoding. Optional empty sentinels must be admitted by the schema and marked `x-ai-evo-allow-empty: true`.

```json
{
  "type": "object",
  "additionalProperties": false,
  "properties": {
    "issue": {"type": "integer", "minimum": 1, "description": "Issue number", "x-ai-evo-codec": "integer"},
    "dry_run": {"type": "boolean", "description": "Preview effects", "default": true, "x-ai-evo-codec": "boolean"}
  },
  "required": ["issue"]
}
```

Defaults are converted to the existing string transport. Supplied strings remain unchanged; validation decodes a copy. Both CLI help and project catalog descriptions derive metadata from the local schema. The glossary remains a key vocabulary, not a second source of local types or defaults.

`runtime command plan` validates resolved inputs and snapshots `application.input_contract`. Command execution validates that snapshot. Recipe advance validates resolved command inputs before any handoff, including current-AI execution and foreach iterations. Defaults are filled during planning, not silently by JSON Schema. A schema checks structure; provenance and authorization still require domain checks.

For direct scripts, omit `codecs` in `execution.json`: the loader derives them from the input schema. If supplied, they must agree exactly. The script snapshot requires the complete resolved input object, including values supplied by defaults.

## Compatibility

- Legacy inline interfaces and old plans continue to work.
- The original direct-script interface (`inputs` plus `input-schema`, with `codecs` in `execution.json`) remains readable. Its schema continues to describe all resolved fields. Do not use this dual-source format for new commands.
- AI interfaces cannot declare both input sources. Missing files, traversal, symlinks, invalid schemas and invalid defaults fail catalog loading.
- Replan after migration to include the new validation contract in snapshots. See [execution contracts](command-execution.md) for AI/script declarations and [outputs](command-outputs.md) for result compilation.

## Maintenance

Use `catalog create command` to scaffold the interface and external schema. Update properties and their defaults together, then check help, standalone planning, recipe references and the real producers/consumers. Preserve raw text and artifact-path inputs where those are the established protocol. Run focused `test_command_input_schema`, `test_input_contract`, `test_script_execution` and affected project catalog tests; do not run the entire suite as a generic check.
