# Supervisor loop replay

The host coordinator must not repeat a recipe after losing its result: a push or PR
write may already have completed. Persist inflight before calling the existing recipe
runtime, recover only a complete result from its saved plan/results, and otherwise
release through project recovery guards and stop for reconciliation.

Workflow closure precedes daily reporting. A daily failure or crash must preserve the
durable completed summary and return a pending daily result. A restart must not rerun
finalization or blindly retry the daily publisher. The same rules apply to Codex and
Claude. `test_supervisor_runtime.py` covers these boundaries without real remote effects.
