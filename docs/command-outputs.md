# Command output contracts and presentations

Every executor can use a declared output schema. Non-script commands may additionally declare both `output-template` and `output-markdown` in `ai-evo-interface`, alongside `output-schema`. Direct scripts keep their template declarations in `execution.json`; declaring both locations is rejected.

```yaml ai-evo-interface
input-schema: references/input.schema.json
output-schema: references/output.schema.json
output-template: references/output.tpl.json
output-markdown: references/output.md.tpl
execution-policy:
  workspace: read-only
  network: disabled
```

The template references `${{ steps.command.output }}` (the parsed native result). An identity template preserves all validated fields. JSON commands accept one unambiguous JSON document or fenced block, validate it, compile the template and validate the final value. Markdown and Discord derive only from that value, using the reusable transformers. Output templates have no shell or code evaluation. Contract paths must remain under `references/` without symlinks.

## Explicit text protocols

Existing token, branch-name, Markdown and byte-preserving recorder protocols may use a schema with `type: string` and `x-ai-evo-output-format: text`. Use a pattern for token protocols, including only the trailing newline forms the producer accepts. Arbitrary string schemas without this annotation remain rejected. JSON schemas still require an object or array root.

Text validation operates on UTF-8 stdout without stripping or JSON decoding. The runner emits the same text bytes; `output.json` is a derived JSON string and must not replace the original wire value in checkpoints or digest calculations. A text identity template can be presented with `{{ markdown }}` (the whole root string). Empty recorder output can explicitly omit `minLength`. Schema validity cannot prove that Markdown claims are factually correct.

## Execution and current-AI use

Catalog loading validates the files and references. Plans include `application.output_contract.presentation` independently of the executor, and `format: text` for explicit text contracts. Delegated execution persists `native.stdout`, `native.stderr`, `diagnostic.json`, `output.json`, `output.md` and `output.discord.md`. Delivery recovery recompiles the validated native result without rerunning effects and preserves the text wire representation.

For commands carrying new presentation snapshots, recipe advance validates and renders succeeded results before allowing consumers to proceed, including current-AI results. Declared pause statuses cannot be recorded as success. Failed and condition-skipped steps retain their existing handling; old snapshots without presentation contracts retain compatibility.

To validate and render an already acquired current-AI result without executing it again:

```bash
PYTHONPATH=tooling/src .venv/bin/python -m ai_evo_skills.output_contract \
  --plan command-plan.json --input native.stdout --format discord
```

Supported formats are `json` (a JSON document), `wire` (the established transport), `markdown` and `discord`. Rendering completes before stdout is written. `format_command_output` exposes the same operation to other Python callers. The [general execution contract](command-execution.md) selects AI or script execution while reusing existing model and permission configuration.

`catalog create command` creates input and output schemas plus JSON/Markdown templates. Replace the sample completed/summary result with the domain contract before publishing the command.

## Maintenance

Update schema, templates, instructions and affected consumers together. Keep token conditions and byte-sensitive recorders on their existing protocol unless explicitly migrated. The schema path declared in the interface is authoritative; filenames need not be standardized retroactively. Tests: `test_command_output_presentation`, `test_output_contract`, `test_script_execution`, plus affected catalog producer/consumer tests. Preserve failed-delivery recovery and pause invariants.


## Finalize current-AI output

Save the fully resolved command plan (or the ready recipe step) and the native
output to files, then run:

```bash
.ai-evo/bin/ai-evo-skills runtime command finalize --plan plan.json --input native.stdout --artifacts-dir result-01
```

This command validates resolved inputs, compiles native output exactly once,
validates the public result and renders Markdown/Discord before reporting success.
It does not run an AI, invoke a capability, replan, or repeat domain effects.
It accepts only current-AI plans with output contracts. Use `command execute` for
delegated/script plans, which already finalize their result.

The new artifact directory contains `plan.json`, `native.stdout`, `output.json`,
presentations when declared, and `diagnostic.json` with `source: current-ai`.
No native process exit code is invented. Exit 0 means a validated result, exit 3
means a declared pause (`pause.json`), and exit 1 means failure. Never record a
pause or failed result as a successful recipe step. Failed output/rendering keeps
native evidence; invalid inputs are rejected before creating the directory.

Return the successful stdout unchanged to the recipe journal. Journal output is
the **compiled public result**; it is validated and rendered but never passed
through the JSON transformation again. This also applies to script output and to
explicit execution contracts without presentation templates. Legacy schema-only
recipe snapshots retain their earlier acceptance behavior.

`prepare_result(raw, contract, compiled=False)` is the shared Python API used by
runners, finalization, formatting and recovery. Pass `compiled=True` only for an
already compiled public result. Its value, JSON, wire text, presentations and pause
flag are prepared before persistence through `persist_result`.

If delivery fails, preserve the attempt directory and use the existing formatter
on its `native.stdout` to recover the result without repeating effects. For a
current-AI attempt inspect its diagnostic and pause flag before recording success;
process-only automatic recovery still requires native exit 0 and failed delivery.
Use a new directory when correcting output; do not overwrite the original attempt.
The contract proves shape and consistency, not that AI claims describe real effects.

## Typed outcome resolution

An output schema may declare `x-ai-evo-resolution` with ordered rules. Each rule
matches a validated `status` and optional exact predicates over typed output or
trusted context fields. The current command and recipe runners pass only the
validated output; integrations that provide context must verify its provenance.
The core derives `reason_code` and `next_actions` without
reading the human `reason`. It writes `resolution.json` beside command artifacts;
the public command JSON and existing wire protocol remain unchanged. A generic rule marked `fallback: true` remains eligible for investigation; an
unmatched status produces `mapping: unmapped` and no action. Actions are navigation hints,
never grants to write, publish, approve, or bypass a gate. The target command must
revalidate its normal preconditions.

The reusable resolver is `outcome_resolution.py`; its sidecar contract is
`outcome-resolution.schema.json`. Catalogs own the rules. A newly investigated
resolution must be verified against current evidence and reviewed as a catalog
change before it can become a reusable rule. A local history of attempts is not
an authority source.

For fallback or unmapped outcomes, see the [resolution candidate cache](outcome-resolution-cache.md).
