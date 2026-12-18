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

## Released run without a recovery checkpoint

After the catalog accepted the single-issue output and recognized the saved
native artifact, two `!resume` requests still failed with a preparation error.
The core routing accepted a released run only through an existing recovery
checkpoint, WIP adoption or failed workspace preparation. The original 04 had
none of these: it stopped after producing a commit but before recording step 3.
The project now maps its local recovery report and recovery recipe. The core
checks that the report describes the current issue/session/profile and mapped
recipe, then routes to the existing supervisor recovery action. Catalog gates
are rechecked before work. `test_resume_uses_project_verified_recovery_for_released_native_output`
protects the routing, while the catalog's saved-native recovery test exercises
report, inspect, test receipt, checkpoint and finalize on local repositories.
