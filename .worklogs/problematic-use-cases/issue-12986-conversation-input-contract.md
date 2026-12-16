# Issue #12986: conversation metadata rejected as catalog input

After selecting context, `!run supervised-draft-prs` failed before host execution.
The runner injected `response_language` into an already validated `with` object;
the supervisor's closed input schema correctly rejected that undeclared property.
No runtime artifacts existed because validation happened before their creation.

Keep language/adapter in `application.conversation_presentation`, validated by the
execution-plan schema. Copy only explicitly declared properties into catalog inputs
and validate them again. The host forwards presentation metadata to its AI commands.
Do not relax additionalProperties or add core transport fields to every catalog.

Regressions: `test_presentation_metadata_preserves_closed_catalog_input_contract`,
`test_declared_output_adapter_is_validated_and_propagated` in `test_command_execution.py`,
`test_catalog_runner_plans_and_executes_a_structured_turn` in `test_conversation_core.py`,
and `test_host_entry_routes_semantics_recipes_and_daily_for_both_adapters` in
`test_supervisor_runtime.py`. Failed child processes retain private runner diagnostics.
