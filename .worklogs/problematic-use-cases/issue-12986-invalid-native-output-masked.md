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

## Interrupted first recovery turn before tests

The next `!resume` correctly selected implementation recovery and recorded begin
without re-running the implementation. The test recorder stopped before creating
a receipt because it treated an uninitialized Git submodule as unsupported. The
host runtime ended, but the supervisor assignment remained active without a
checkpoint, so the usual release failed. A later `!resume` would otherwise see
an active assignment and stop.

The catalog now hashes the gitlink OID, accepts an absent or empty uninitialized
submodule, and verifies the OID and clean state of an initialized one. It can
inspect an interrupted first recovery segment only when the begin, assignment,
origin, recorded decision and unchanged Git state match and no tests or finalize
exist. The core auto-interrupts an orphaned assignment only for a completed host
runtime, matching turn and first recovery begin with no test receipt or
checkpoint. It does not release a run or manufacture test evidence.

Focused regressions: `test_implementation_recovery_submodule`,
`test_interrupted_begin_without_test_receipt_reuses_saved_native_phase`, and
`test_finished_recovery_without_checkpoint_interrupts_only_matching_turn`.

## Typed recovery outcome projected as green activity

The recovery command returned a schema-valid `input-required` outcome. The recipe
runner marked its step execution `succeeded` and its transition `complete`, so
the activity feed emitted green step and recipe completion events even though
no test receipt or checkpoint existed. The command event now retains its technical
completion, while the separate recipe event maps the structured output status to
waiting or failed and records the exact `outcome_status` without reading the
free-text reason. Supervisor receipts and the catalog report still decide whether
the workflow may advance.
`test_typed_input_required_is_waiting_not_completed` protects the projection.

## Interrupted recovery ancestor hidden by status

After run-016 was interrupted following its begin receipt, run-017 recorded the
consolidation test checkpoint and was released. `!status` showed no next step:
the core rejected the ancestry because it assumed every interrupted recovery
ancestor had no begin receipt and every released origin required WIP adoption.
The current chain instead starts at run-015's failed native output. The core now
accepts this exact shape only when the interrupted begin matches the attempt,
turn, origin, branch, OIDs and status digest, has no test/finalize receipt, and
the released origin records an implementation decision and runtime stop.
A verified checkpoint supersedes generic advice from an older pause and exposes
`!resume` in Discord. The catalog still validates the checkpoint and Git state
before execution. Focused regressions:
`test_released_recovery_checkpoint_accepts_verified_interrupted_begin_origin`,
`test_status_offers_resume_for_verified_released_checkpoint`, and
`test_resume_delegates_only_consistent_interrupted_assignment`.

## Assessment digest transcription after a verified checkpoint

Run-018 stopped before recording a transition because the semantic model copied
one SHA-256 evidence ID with a missing character. The command output schema
correctly rejected it; no recipe was executed. The project assessor may now
return only semantic fields. The host binds the snapshot ID and ordered evidence
IDs from the verified view before the project lifecycle gate, and rejects any
legacy fields that differ. A zero-event released assessment turn cannot erase
the preceding recovery checkpoint: the core checks its host journal, matching
assignment and profile, recovery report status, and absence of an in-flight
recipe before offering resume. Tests cover exact binding, mismatches and the
zero-event lineage; the local catalog workflow executes the real runner and
validators with fixture AI output.

## Multiple assessment-only releases before recovery

Run-019 followed run-018, which had zero supervisor events after its invalid
semantic output. The catalog reporter compared the run-017 checkpoint only to
run-018 and returned `manual-assessment-required`; prepare then detected a
changed report and stopped. The catalog and core now traverse a bounded chain
of released, zero-event assessment turns only when each host journal proves
its identity, recovery request, blocked result and absence of an in-flight
recipe. The catalog keeps the latest released run as the next assignment's
predecessor while using run-017 as the checkpoint source. The report must be
stable before and after the next assignment begins. Focused regressions are
`test_checkpoint_retries_only_with_same_git_state_and_released_assignment`
in the catalog and
`test_released_recovery_checkpoint_accepts_verified_interrupted_begin_origin`
in the core.
