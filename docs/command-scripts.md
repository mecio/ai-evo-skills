# Deterministic command scripts

[Component map](component-map.md) · [Authoring](authoring.md) · [Execution](execution.md)

Use a direct script command when the operation is fully specified by inputs and observed state. Use an AI command when requirements, implementation, review or a decision still require judgment. Both keep the same `runtime command plan/execute` and recipe `uses` interfaces.

## Execution contract

```mermaid
flowchart LR
    A[Resolved string inputs] --> B[Explicit codecs]
    B --> C[Input JSON Schema]
    C --> D[Catalog identity and capability check]
    D --> E[Project script: fixed operation and argv or stdin]
    E --> F[Strict native JSON]
    F --> G[JSON template and output schema]
    G --> H[Machine JSON]
    G --> I[MarkdownTransformer]
    G --> J[DiscordTransformer]
```

The runtime invokes the project capability directly, without starting an AI process. Scripts are trusted project code, with the same host trust boundary as project capabilities. The declaration is not an operating-system sandbox: helpers must implement their state checks, allowed effects and remote authorization gates. A schema checks structure, not the truth of a claim or permission to publish.

## Files and ownership

| File | Purpose | Owner |
| --- | --- | --- |
| `SKILL.md` | Execution policy and links to contracts | Command author |
| `references/execution.json` | Capability, argument mapping, JSON and Markdown template paths | Command author |
| `references/input.schema.json` | Descriptions, required fields, defaults, codecs and constraints; reject unknown keys | Command author |
| `references/output.schema.json` | Complete final machine result, including variants and stop statuses | Command author |
| `references/output.tpl.json` | Deterministic transformation of native JSON | Command author |
| `references/output.md.tpl` | Human presentation; shared Markdown and Discord transformers | Command author |
| `skills/config/execution-capabilities.yaml` | Allowed script, fixed operation, arguments and workspace policies | Project maintainer |
| `scripts/<helper>` | Domain validation, provenance, effects, atomic writes and receipts | Project maintainer |
| Core `script_execution.py` | Generic validation, snapshots and process invocation | Core maintainer |

Helpers stay outside command directories. Paths to contract files must remain under `references/`; symlink contract files and traversal are rejected. JSON Schema references must be local fragments. Package dependencies and interpreters belong to the project helper.

## Declare a command

```yaml ai-evo-interface
input-schema: references/input.schema.json
output-schema: references/output.schema.json
execution: references/execution.json
execution-policy:
  workspace: read-write
  network: disabled
  capabilities: [acme.record]
```

The matching project capability fixes the executable and operation:

```yaml
version: '1.0'
capabilities:
  acme.record:
    script: acme-record
    operation: record
    arguments: true
    workspaces: [read-write]
```

`references/execution.json` follows the core's [formal schema](../tooling/src/ai_evo_skills/script-execution.schema.json):

```json
{
  "kind": "script",
  "capability": "acme.record",
  "arguments": ["--issue", {"input": "issue"}, "--report", "-"],
  "stdin": "report",
  "output-template": "references/output.tpl.json",
  "output-markdown": "references/output.md.tpl"
}
```

`references/input.schema.json` defines required caller inputs and typed defaults for optional inputs:

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "type": "object",
  "additionalProperties": false,
  "required": ["issue", "report"],
  "properties": {
    "issue": {"type": "integer", "minimum": 1, "description": "Positive issue number", "x-ai-evo-codec": "integer"},
    "report": {
      "description": "Verified report",
      "x-ai-evo-codec": "json",
      "type": "object",
      "additionalProperties": false,
      "required": ["status", "summary"],
      "properties": {
        "status": {"const": "ready"},
        "summary": {"type": "string", "minLength": 1}
      }
    }
  }
}
```

Inputs remain strings at the public CLI and recipe boundary. The runtime applies declared defaults, then explicit codecs, then the schema. It validates again after recipe references are resolved and before execution. It does not infer a type from text or insert schema defaults.

| Codec | Accepted input | Normalized value |
| --- | --- | --- |
| Omitted | String without NUL | Unchanged string |
| `integer` | Decimal digits, including zero-padded attempt numbers | Integer; schema sets allowed range |
| `boolean` | Exactly `true` or `false` | Boolean |
| `json` | Exactly one JSON document | Parsed JSON; duplicate keys and non-finite numbers rejected |

## Argument forms

The fixed executable and operation come exclusively from the capability. No shell is used.

| Declaration | Result |
| --- | --- |
| `"--issue"` | One literal argv item |
| `{"input":"issue"}` | One normalized value; objects, arrays, numbers and booleans are serialized as JSON |
| `{"json":{"attempt":"epic_attempt","issue":"issue"}}` | One JSON argument, explicitly renaming input fields |
| `{"flag":"--local-only","input":"local_only"}` | Literal flag only when that boolean input is true |
| `{"context":"adapter"}` | Current resolved adapter identifier |
| `{"context":"note_context"}` | Runtime activity token, or the declared input when there is no runtime token |
| Top-level `"stdin":"report"` | That normalized input as stdin, without a temporary file |

Empty strings are not automatically omitted. An optional flag requires the explicit boolean form. Input data never chooses an executable, shell fragment or capability operation.

## Output contracts and presentation

For an unchanged native result, use this JSON template:

```json
{"$value":"${{ steps.script.output }}","decode":"json"}
```

To extract an envelope, add `"pointer":"/result"`. To reshape a result, place references inside an object or array. Only `steps.script.output` is available; script templates cannot read arbitrary files or other recipe steps. Define the **final** shape in `output.schema.json` with `type: object` or `type: array`. Native stdout must contain a single JSON document: fenced JSON or explanatory prose is rejected. Put progress and diagnostics on stderr.

For example:

```markdown
# Result

{{#has /status}}
Status: {{ /status }}
{{/has}}

{{#has /items}}
## Items

{{ table /items | Name=/name | Outcome=/outcome }}
{{/has}}
```

Use `list`, `fields`, `table`, optional `has` sections and explicitly authored `markdown` fields. Objects and arrays render as readable structures. Discord tables become labeled records through the reusable transformer. The CLI formatter remains available independently:

```bash
python -m ai_evo_skills.output_markdown \
  --json attempt/output.json \
  --schema references/output.schema.json \
  --template references/output.md.tpl --format discord
```

The conversation bridge recomputes verified direct-command presentations for human delivery (Markdown for CLI, Discord formatting for Discord). The saved machine result stays JSON.

Catalog `describe --format discord` continues to format **help**, not command results.

## Run and inspect

```bash
.ai-evo/bin/ai-evo-skills catalog validate
.ai-evo/bin/ai-evo-skills runtime command plan acme-record \
  --adapter codex --input issue=42 --input 'report={"status":"ready","summary":"Verified"}' \
  > /tmp/record-plan.json
.ai-evo/bin/ai-evo-skills runtime command execute \
  --artifacts-dir /tmp/record-attempt < /tmp/record-plan.json
```

Use a new artifacts directory for each attempt. A direct command is planned as `delegated` even with the current executor; this means the runtime executes it, not that an AI is started. Adapter/profile compatibility and capability grants still apply. AI session resume and correction options are rejected for scripts.

| Artifact | Meaning |
| --- | --- |
| `native.stdout`, `native.stderr` | Original process evidence |
| `output.json` | Fully transformed, validated JSON, written before delivery |
| `output.md`, `output.discord.md` | Presentations generated from that same JSON |
| `diagnostic.json` | Native status, runtime status and failure code |
| `pause.json` | Valid result whose status requires a pause |

A nonzero process status is a failure even if stdout resembles a valid result. A zero status with malformed JSON, an invalid schema result or a broken template also fails. `x-ai-evo-stop-statuses` preserves the existing pause protocol (exit 3); timeouts return 124. Structured failures are evidence, not successful downstream input.

A plan snapshots the contract, executable path and SHA-256. Execution reloads the catalog and compares policy, schema, template and capability binding before effects. Replan after any mismatch. The digest covers the entrypoint, **not all transitive imports**: version helpers and their libraries together.

Delivery recovery is allowed only for a native exit 0 followed by `output-delivery-failed`. The runtime recompiles the saved native stdout with the same contract; it does not rerun the script. Other failures require inspecting state and evidence before deciding how to resume.

## Maintain and migrate

1. Decide whether all choices are already inputs or facts that the helper can verify. Keep semantic analysis in a separate AI command.
2. Implement domain checks before writes: current attempt, ownership, digest, branch/OID, receipt and remote gate as applicable. Never treat a schema-valid claim as provenance.
3. Define complete input and output schemas, including failure/pause variants. Reuse an upstream contract through a local `$defs` snapshot and keep it synchronized when that producer changes.
4. Declare the capability and argv/stdin mapping. Preserve existing helper CLI forms when adding an operation alias.
5. Create readable templates and inspect representative variants in both formats.
6. Run catalog validation and focused tests: valid execution, invalid input before effects, nonzero exit, malformed output, stale snapshot, pause, and delivery recovery. For domain changes, run the relevant helper tests too.
7. Update the project's command execution map and this guide if the protocol changes.

Existing commands without `script-execution` retain the AI route and existing output contracts. Older specialized worklog recording remains compatible because its exact byte-preserving output can be non-JSON. Migrate such boundaries explicitly with their consumers; do not silently change a scalar token into a JSON object.

## Shared recipe input validation

Command normalization is now implemented in `input_contract.py` and re-exported by `script_execution.py` for compatibility. Recipes use the same validator with a single external schema; see [recipe input schemas](recipe-inputs.md). Existing command interface files and codec declarations remain compatible.

New commands use [single-source command input schemas](command-inputs.md), including AI commands. Legacy inline/script interfaces remain supported; new execution files derive codecs from the input schema.

New declarations use the [general execution contract](command-execution.md). Legacy
`script-execution` declarations and script files without `kind` remain supported.


## Text-producing scripts

A script may return exact UTF-8 text when the output schema declares
`"type": "string"` and `"x-ai-evo-output-format": "text"`. Use an identity JSON
template `{"$value": "${{ steps.script.output }}"}` without `decode` or pointers.
The loader and runtime reject other transformations for this protocol.
The schema validates the native text; stdout retains every byte, including LF or
CRLF. `output.json` contains the derived JSON string and Markdown/Discord use the
same presentation renderer. Existing JSON scripts and snapshots remain unchanged.
Keep recipe token comparisons compatible (for example an explicit `normalize: trim`)
and test the real helper, invalid tokens, nonzero exits and delivery recovery.

A direct script may use a capability with `arguments: false` only when its execution
contract has an empty `arguments` list and no `stdin` mapping. The fixed operation
is still passed by the core; additional arguments or standard input fail validation.
