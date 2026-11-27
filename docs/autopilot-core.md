# Issue autopilot: core contract

Autopilot is revocable state stored in `.ai-evo-work/issue-<N>/autopilot.json` and shared across worktrees. It is bound to the repository identity and the current workflow attempt. `enable` does not start a recipe or grant general Bash or Git access.

```text
.ai-evo/bin/ai-evo-skills work autopilot enable --issue N
.ai-evo/bin/ai-evo-skills work autopilot disable --issue N
.ai-evo/bin/ai-evo-skills work autopilot status --issue N
```

Recipe 00 must record a separate, literal answer about delegation:

```text
.ai-evo/bin/ai-evo-skills work autopilot decide-pending --session issue-pending --answer yes|no
.ai-evo/bin/ai-evo-skills work autopilot promote-pending --session issue-pending --issue N
```

For `issue-pending-2` or a later pending session, use its exact name in both commands. Promote only after verifying the created issue number. Promotion is idempotent for the same issue and rejects a different issue. After an explicit answer, recipe 01 can use `enable` or `disable` with `--source recipe-01`. An absent answer must not trigger a toggle.

Remote helpers can check authorization with:

```text
.ai-evo/bin/ai-evo-skills work autopilot check --issue N --attempt attempt-01 --operation push_branch --target-issue N
```

The command returns `allowed: true` with exit code 0, or `allowed: false` and a structured reason with exit code 1. Call it immediately before the remote effect. This is an **authorization** check; the helper must independently validate the branch, remote, ref, OID, and other operation limits. The core currently recognizes only `push_branch`. Add another operation only while wiring a specific guard at its effect site. A plan may display the state, but the helper must read it again at execution time.

When the workflow finishes or is archived:

```text
.ai-evo/bin/ai-evo-skills work autopilot complete --issue N
```

`complete` prevents re-enabling the same attempt. An issue worklog already under `archive/issue-<N>` cannot be re-enabled. A new attempt needs a new explicit decision. The reasons `disabled`, `completed`, `archived_issue`, `stale_attempt`, `attempt_mismatch`, and `target_mismatch` do not authorize remote operations. Do not automatically repeat a failed remote write.

The `.ai-evo-prj` catalog still needs to connect these interfaces to recipes 00/01, remote helpers, and phase coordination. Until then, autopilot does not execute an autonomous workflow.
