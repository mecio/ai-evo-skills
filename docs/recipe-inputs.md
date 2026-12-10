# Recipe input schemas

[Authoring](authoring.md) · [Component map](component-map.md) · [Command scripts](command-scripts.md)

New recipes declare a single input contract file:

```yaml
version: '1.0'
name: acme-recipe-record
input-schema: references/input.schema.json
steps:
  - id: record
    uses: acme-record
    with:
      issue: '${{ inputs.issue }}'
      report: '${{ inputs.report }}'
outputs:
  result:
    value: '${{ steps.record.output }}'
```

The schema is the only source for input names, descriptions, required fields, defaults, types and constraints:

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "type": "object",
  "additionalProperties": false,
  "required": ["issue", "report"],
  "properties": {
    "issue": {
      "type": "integer",
      "minimum": 1,
      "description": "Issue number.",
      "x-ai-evo-codec": "integer"
    },
    "report": {
      "type": "object",
      "required": ["status"],
      "properties": {"status": {"const": "ready"}},
      "additionalProperties": false,
      "description": "Verified report.",
      "x-ai-evo-codec": "json"
    },
    "publish": {
      "type": "boolean",
      "description": "Whether publication was requested.",
      "default": false,
      "x-ai-evo-codec": "boolean"
    }
  }
}
```

## Rules

| Concern | Contract |
| --- | --- |
| Input source | Exactly one of `input-schema` or legacy `inputs`; never both |
| Root | Object schema with `properties` and `additionalProperties: false` |
| Input names | Existing lowercase input identifier syntax |
| Required inputs | Root `required` lists supplied/resolver-provided fields |
| Optional inputs | Every other property has a typed JSON `default` |
| Required plus default | Rejected, preserving the existing presence contract |
| Descriptions | Nonempty `description` on each property |
| Decoding | Explicit property `x-ai-evo-codec`: `integer`, `boolean`, or `json`; omitted means raw string |
| References | Local JSON pointers only; no external schema fetching |
| Files | Under the recipe's `references/`, no traversal or symlink components, at most 1 MiB |

Types are not guessed. `integer` accepts decimal digits, including zero-padded attempt identifiers; the schema defines the range. `boolean` accepts exactly `true` or `false`. `json` rejects duplicate keys, non-finite numbers and malformed documents. Validate structured content with object/array schemas and locally embedded `$defs`.

## Preserve transport compatibility

CLI inputs and recipe references remain **strings**. Validation decodes a temporary copy; the original supplied bytes, JSON whitespace and number spelling remain unchanged in step inputs, conditions and worklog handoffs. Schema defaults are converted to wire strings: `false` becomes `"false"`, and object/array defaults become compact JSON. Help displays those effective wire defaults.

Some existing interfaces use an empty string to mean “not selected yet.” Declare this explicitly:

```json
{
  "description": "Optional structured layer.",
  "anyOf": [{"type": "object"}, {"const": ""}],
  "default": "",
  "x-ai-evo-codec": "json",
  "x-ai-evo-allow-empty": true
}
```

The empty-string bypass does not admit malformed nonempty JSON. Do not silently introduce it for required inputs. Required fields can allow empty strings only if that is deliberately part of their schema.

## Validation boundaries

1. Catalog loading checks the schema, metadata and defaults. Help derives types, choices and descriptions from this local schema; the project glossary only controls the shared vocabulary for external-schema recipes.
2. Planning validates explicitly supplied fields before a resolver can run. At this stage missing fields and cross-field constraints are deferred.
3. A resolver's returned values are checked before explicit overrides. After resolution and defaults, the complete object is validated, including cross-field constraints. Direct-script resolver commands also use their existing input and output contracts.
4. Planning snapshots recipe contracts in command-step `input_checks`. This includes nested recipe inputs, even when they are not forwarded to a command.
5. Runtime resolves those references, including foreach item bindings, and validates before returning an applicable step. Skipped calls and empty iteration bodies do not execute. Direct command execution validates the resolved frames again.

Pure recipes have no extra validation step in their result journal. Existing step identifiers, conditions, result references and worklog hashes retain their meanings. The snapshots carry contracts so replay does not have to read a changed catalog.

Schema validation establishes shape and allowed values; it does not prove that an artifact belongs to an issue or that a user authorized a remote effect. Keep receipt, digest, attempt, ownership and authorization checks in the domain helpers.

## Shared implementation and compatibility

`input_contract.py` owns reference loading, explicit decoding, schema validation, default-to-wire conversion and recipe metadata derivation. `script_execution.py` imports the same `normalize_inputs` function and preserves its existing import/API for command consumers. Command execution schemas and codecs do not need to be migrated to adopt this change.

Legacy recipe `inputs` mappings remain supported. Old plans without `input_checks` remain valid. New recipe scaffolds create both `recipe.yaml` and `references/input.schema.json`. Scripts that directly read YAML must read the declared schema instead of assuming an inline input block.

## Maintain a recipe

- Edit its input schema and adjust step mappings if input names change; do not duplicate declarations in YAML.
- Keep descriptions specific: an artifact **path** is a string even when the file contains JSON; an inline document needs the `json` codec.
- Review embedded producer/consumer schemas when those contracts change. Rebase local `$ref` pointers when embedding a contract.
- Preserve required/default behavior and meaningful empty sentinels. Check the effective CLI defaults when changing typed defaults.
- Test valid and invalid inputs, resolver output, nested/foreach boundaries and legacy compatibility. Run `catalog validate`, inspect `catalog describe recipe NAME --format markdown`, and execute focused tests for the affected workflow.

Focused core checks: `test_recipe_input_schema`, `test_input_contract`, `test_script_execution`, and the relevant recipe condition/foreach or resolver regression tests.
