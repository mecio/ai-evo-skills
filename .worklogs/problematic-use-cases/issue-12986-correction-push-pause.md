# Issue #12986: approved push must resume the same correction recipe

Recipe 04 correction recorded `correct_implementation` and its checkpoint, then
the direct `publish_branch` command paused at the remote-effect gate. The
supervisor displayed `!investigate-error` because the generic handoff mapping
hid the pending approval. After approval, the catalog had no journal recovery
for this recipe and a new run would risk repeating the correction.

The catalog supplies the exact typed request ID. The core compares it with the
pending gate and presents its frozen question in the active adapter. A new
supervisor assignment may recover only the exact, still-active correction
journal after approval. It preserves the original plan and two successful
results; the host runs only the direct suffix, with project revalidation before
execution and the existing remote version gate at push time. An unapproved,
revoked, changed or already consumed request cannot authorize recovery.

Focused checks: `test_supervisor_effect_pause_presents_exact_pending_gate_without_oracle_fallback`,
`tests.test_correction_effect_recovery`, and the catalog's real gated push tests.
