# Command execution contracts

Every new command declares `execution: references/execution.json` in its
`ai-evo-interface`, alongside `input-schema` and `output-schema`. All execution
kinds use existing command names, recipe `uses`, input validation and output
contracts. Generate a complete command with the existing command scaffold.

## AI execution

```json
{
  "kind": "ai",
  "instructions": "SKILL.md",
  "model": "catalog",
  "policy": "interface",
  "output": "contract"
}
```

These are validated source selectors, not free-form instructions:

| Field | Source used by the runtime |
| --- | --- |
| `instructions` | The command's existing `SKILL.md` and referenced instructions |
| `model` | Existing catalog model routing, adapter and profile selection |
| `policy` | Existing interface `execution-policy` and profile restrictions |
| `output` | Declared output schema and optional JSON/Markdown presentation templates |

Do not duplicate a prompt, model name or permission grant here. Current/delegated
execution, session reuse, coordinator behavior and escalation rules are unchanged.
The declaration identifies AI execution; it cannot make generated content
deterministic. Input validation and output compilation remain deterministic.
Legacy host plans declared as AI retain their mapped dispatch rules.

## Script execution

Use `kind: script` plus the capability, argument mapping and output template
fields described in [command scripts](command-scripts.md). The runtime resolves
and snapshots the granted capability and executes it directly. It does not choose
an AI model. The JSON/Markdown templates remain in the script definition, while
AI presentation paths remain in the command interface.

The [general schema](../tooling/src/ai_evo_skills/command-execution.schema.json)
reuses the [script schema](../tooling/src/ai_evo_skills/script-execution.schema.json)
through a local registry. No schema download is needed.

## Host execution

```json
{"kind":"host","handler":"save_worklog_output","policy":"interface","output":"contract"}
```

Only `save_worklog_output` and `supervisor_workflow` are supported handlers. They
select fixed core entrypoints, never arbitrary scripts or shell commands. Each must
match the catalog's validated `skill_roles` mapping; the supervisor also requires
coordinator metadata. The runtime validates these bindings while loading/planning
and again before execution. New host plans use the executable delegated envelope,
but do not launch the command's model. Existing adapter/profile fields remain for
compatibility and for the supervisor's child commands.

The recorder uses the existing mapped local capability and returns its original
UTF-8 text, including CRLF and trailing whitespace. JSON/Markdown are presentations;
they must not replace the bytes hashed by the recorder. The supervisor uses its
existing durable host loop and delegates only semantic tasks to AI commands.
Host declarations require the updated core. Old AI/implicit host snapshots remain
accepted through their existing mapped paths; no public command or recipe is renamed.

## Compatibility and maintenance

- Legacy implicit AI commands and `script-execution` declarations still load.
  Legacy script files can omit `kind`. Old resolved plans remain accepted.
- To migrate a script, rename the interface key to `execution` and add
  `"kind": "script"` to its JSON file. Keep its capability, arguments and templates.
- Explicit execution requires external input and output schemas. Remove legacy
  inline input definitions before migration; keep defaults and codecs in the schema.
- Never declare both `execution` and `script-execution`. Unknown kinds, extra AI
  fields, source overrides, missing contracts and unsafe file paths fail validation.
- Resolved plans carry `application.execution`; the validator rejects a kind that
  contradicts the resolved executor or lacks resolved input/output contracts.
  Script executable hashes, grants and snapshots are still rechecked before effects.
- Validate the catalog, inspect the command plan, then run focused contract and
  helper tests. Split judgment and mechanical effects into separate recipe steps
  when a command cannot safely become one fixed script invocation.

See [component map](component-map.md), [command inputs](command-inputs.md) and
[command outputs](command-outputs.md). This contract does not authorize deployment.

For current-AI execution, complete the task with [command finalize](command-outputs.md#finalize-current-ai-output). Delegated and script executors use the same result pipeline automatically.
