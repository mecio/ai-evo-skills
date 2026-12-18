# Verified outcome resolution candidates

The active rules come only from the catalog output schema's
`x-ai-evo-resolution` policy. A rule with `fallback: true` identifies a known
stop status without claiming to know its cause. Both `fallback` and `unmapped`
outcomes can start an investigation. A specific reviewed rule takes precedence
when it is placed before the fallback.

The local candidate cache is under
`.ai-evo-work/issue-N/attempt-N/resolution-candidates/`. It is evidence for a
catalog review, never a source of runtime authority. The core resolver does not
read this directory. The cache cannot execute commands, approve effects, create
attempts or change catalog policy.

On an issue thread, `!investigate-error` remains a read-only diagnosis. When the
latest attempt contains a replayable fallback or explicitly stopped unmapped
artifact, the core passes its path to the catalog discussion command. The AI may return an optional
`resolution_proposal` in its validated JSON; the core then records only the
candidate and tells the developer its ID. No proposed action is run by that
reply. CLI, Codex and Claude can use the same `work resolutions` commands below.

## Record a proposal

First inspect a command or recipe artifact directory with `plan.json`, a
validated result and `resolution.json`. For recipes the directory also has
`results.json` and `complete.json`; the core replays the journal. For commands
it checks `output.json` and a successful or declared-pause `diagnostic.json`
against the snapshotted output contract. The source must have mapping `fallback`
or `unmapped`.

Write a JSON file matching
[`outcome-resolution-proposal.schema.json`](../tooling/src/ai_evo_skills/outcome-resolution-proposal.schema.json):

```json
{
  "schema_version": 1,
  "action": "sync_base",
  "reason_code": "base_local_behind",
  "match": {"phase": "base-verification"},
  "rationale": "The current base is behind its verified local remote ref.",
  "expected_status": "ready",
  "evidence": ["runs/run-001/assessment.json"]
}
```

`match` contains exact typed fields from the source result, never the prose
`reason`. Evidence paths are relative to the issue attempt and are hashed.
The action is a route identifier, not a shell command or authorization.

```bash
.ai-evo/bin/ai-evo-skills work resolutions propose \
  --issue 12986 --attempt attempt-01 \
  --source .ai-evo-work/issue-12986/attempt-01/runs/run-001/host-recipe-001 \
  --proposal proposal.json
```

The returned candidate ID is a content digest. Repeating the same proposal is
idempotent. A changed proposal creates a different candidate.

## Observe the postcondition

Run the proposed route through its ordinary command or adapter. Its normal input
schema, attempt, lock, human and remote-effect gates remain in force. Then
provide a later runtime result and a JSON receipt for the attempted action:

```bash
.ai-evo/bin/ai-evo-skills work resolutions verify \
  --issue 12986 --attempt attempt-01 --candidate-id DIGEST \
  --after .ai-evo-work/issue-12986/attempt-01/runs/run-002/host-recipe-001 \
  --action-evidence runs/run-002/action-receipt.json
```

The core replays or revalidates the later result, checks that the status
changed to the expected value and hashes the action receipt. It records `postcondition-observed` with
`review_required: true`. This proves that the documented result was observed;
it does not by itself prove causation or grant permission to reuse the route.
Changed source, evidence, candidate or later result is rejected.

## Review and activate in the catalog

```bash
.ai-evo/bin/ai-evo-skills work resolutions review-bundle \
  --issue 12986 --attempt attempt-01 --candidate-id DIGEST > review-bundle.json
```

The bundle contains an inactive `draft_catalog_rule`, source and action evidence,
and the observed postcondition. A reviewer checks the causal claim, scope and
freshness; narrows the `when` predicates if needed; adds the rule before the
fallback in the relevant catalog `output.schema.json`; and runs the contract and
workflow tests. This normal catalog code review is the activation step. The core
never copies a candidate into a policy at runtime. Do not commit raw private
artifacts or secrets from `.ai-evo-work` into the catalog.
