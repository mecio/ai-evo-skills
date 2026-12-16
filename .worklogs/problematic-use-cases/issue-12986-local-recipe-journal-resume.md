# Issue #12986: preserve completed breakdown on resume

The host journal had succeeded breakdown_issue and checkpoint_breakdown, but the
next recorder input contract rejected the producer output. Replanning alone would
repeat AI, while validating the pending old step blocked recovery itself.

Validate recorded results independently of the unexecuted suffix. Preserve output,
step-equivalence and dependency checks and require the complete expected prefix.
Never accept a shorter prefix and execute the AI again. The project certifies
checkpoint/analysis/checkout/run lineage; the host runs only an offline direct
suffix under the new supervisor assignment. A mid-recovery crash still fails closed.

Tests: core `test_recovery`, `test_supervisor_runtime`; catalog permanent offline
`resume-local-breakdown` reproduces the old schema failure through real Discord,
runner and runtime, then resumes with a new plan without additional AI calls.
