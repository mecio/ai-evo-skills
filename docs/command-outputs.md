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
