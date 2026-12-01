# Publishers after a workflow

A project may generate a report, update an index, or start an integration after the workflow reaches a verified outcome. This effect is accessory: it is outside the transaction determining the recipe or supervisor outcome, and its failure cannot turn a successful workflow into a failed one.

## Recommended contract

- Accept only persisted evidence as input: issue, outcome, summary path, and Git or PR identifiers.
- Be idempotent on a stable key, for example `issue + workflow attempt + outcome`.
- Use a lock for the individual destination artifact, not the supervisor or entire worklog lock.
- Read current state, build new content outside the lock, and recheck the version before writing; update local files by atomic replacement.
- Record `created`, `updated`, `unchanged`, or `pending` separately without changing immutable checkpoints or the primary workflow summary.
- Make retries safe: the same input must not duplicate rows, notifications, deployments, or other remote effects.

The serial coordinator decides when to invoke the publisher but does not embed its logic. Each project declares a dedicated capability and explicitly bounds filesystem, network, and remote effects. Irreversible or operationally significant actions such as deployment need separate authorization; workflow completion does not imply it.

## Sequence

1. Complete and persist the primary workflow.
2. Release the supervisor's exclusive assignment.
3. Invoke the publisher with references to immutable evidence.
4. Record the accessory outcome separately; on error leave a recoverable `pending` state.

This separation permits project-specific integrations without making the `acme` catalog depend on a particular project's report formats, deployment environments, or services.
