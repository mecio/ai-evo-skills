# #12986: invalid native output masked as failed delivery

## Observation

The single-issue 04 native command completed and committed its implementation, but
returned `layer_id: null`. The catalog output schema previously allowed only a
string. The step diagnostic recorded `invalid-output` with native exit code 0.
The conversation runner then attempted failed-delivery recovery for every runtime
error, so Discord showed `output recovery requires a completed native command and
failed delivery` instead of the original schema violation.

## Invariant

Only a diagnostic with `code=output-delivery-failed` may enter delivery recovery.
For `invalid-output`, preserve the original runtime error so the violated field
and contract remain visible. A rejected output does not establish a completed
recipe step and must not trigger native command re-execution. The catalog handles
this exact committed-work state through its verified implementation recovery.

## Focused regression

`test_recipe_pause.RecipePauseTest.test_invalid_output_reports_original_schema_violation_without_delivery_recovery`
checks the visible error and proves the recovery helper is not called. The
adjacent `test_host_recovers_valid_native_output_when_only_delivery_failed`
and `test_output_contract.OutputContractTest.test_recovers_completed_native_output_after_broken_delivery_only`
preserve valid broken-pipe recovery.
