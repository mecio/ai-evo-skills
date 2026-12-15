# Host supervisor runtime

The coordinator declares `kind: host`, handler `supervisor_workflow`; older AI declarations remain compatible.
A catalog opts in through skill roles `supervisor_workflow`, `supervisor_assessment`,
`supervisor_daily_report` and script role `supervisor_lifecycle` in its validated
execution-capabilities mapping. The semantic command must be read-only, network-disabled
and grant no capabilities. Core never embeds project skill names or workflow policy.

`runtime command execute` intercepts the mapped coordinator before launching an AI.
Use the ordinary delegated command plan (`--conversation-origin` when planning the
public coordinator) and an artifact directory. Both Codex and Claude execute through
the existing host recipe runtime. The public result uses its existing output contract
and Markdown/Discord presentations. Unmapped catalogs keep legacy behavior.

The private `supervisor-runtime/state.json` journal records start, inspection, semantic
assessment, preparation, execution, outcome, finalization and daily reporting. Reusing
its directory with another request or adapter is rejected. Recipe inflight is recorded
before execution. On restart only a completed result reconstructed by recipe advance
from the saved plan/results can continue; an uncertain effect is never automatically
repeated. Preparation and outcome replay are project protocol responsibilities.

The project implements JSON stdin/stdout operations: start returns context and transition
limit and reserves the assignment for the host runtime ID under its lock; inspect returns evidence; prepare returns decision/receipt/public pause; verify
rechecks evidence and reserves the receipt for the same host journal before execution; outcome returns a terminal public result or updated
inputs; finalize returns durable summary and daily inputs; finish renders public closure;
abort releases through existing project recovery guards. The core validates role bindings,
recipe identities and final public outputs. Keep project protocol schemas in the catalog.

Daily reporting starts after durable workflow closure. Its failure or uncertain result
becomes pending without changing completed workflow status. Recovery guards may refuse
release of uncheckpointed WIP; leave that assignment for existing owned interruption and
recovery. Human approvals remain with existing adapter/core handlers, never semantic AI.

Maintenance checks: both adapters, request/owner binding, stale evidence, pause code 3,
crash before/after effects, final-summary replay, daily failure and digest-bound human
choices. Do not introduce a second scheduler or arbitrary shell callbacks.
