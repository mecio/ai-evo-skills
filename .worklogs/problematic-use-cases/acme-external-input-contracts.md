# ACME external input contracts and fixed scripts

After moving recipe inputs to references/input.schema.json, the example workflow
resolver still scanned inline YAML and rejected valid recipes with "no readable
inputs block". Read the declared schema through acme_recipe_inputs; keep legacy
inline support and refuse ambiguous sources, traversal, symlinks and duplicate keys.

The local inspection example also exposed a core loader assumption that every
direct capability accepts arguments. A capability with arguments:false is valid
only for an empty execution argument list and no stdin mapping. Do not broaden its
grant to make the example pass; preserve the fixed operation and reject added data.

Focused regressions:
- tests/test_acme_acceptance.py: test_external_contracts_and_direct_planning
- tests/test_script_execution.py: test_no_argument_capability_executes_only_without_arguments_or_stdin

The permanent ACME contracts scenario executes the resolver from a fresh installed
catalog under mandatory network isolation, so metadata-only validation cannot hide
this failure again.
