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

For `issue-pending-2` or a later pending session, use its exact name in both commands. Promote only after verifying the created issue number. Promotion is idempotent for the same issue and rejects a different issue when no new decision exists. After promotion, the pending `autopilot.json` is removed; the issue keeps a minimal `autopilot-pending.json` receipt with the decision ID. A new recipe 00 can then reuse `issue-pending`. A retry for an older issue does not consume a new decision in that root. After an explicit answer, recipe 01 can use `enable` or `disable` with `--source recipe-01`. An absent answer must not trigger a toggle.

Before recipe 00 selects a pending root, it can clean proven promoted legacy records:

```text
.ai-evo/bin/ai-evo-skills work autopilot migrate-pending
```

This local, idempotent command reports `cleaned` session names and `retained` sessions with reasons. It creates a missing issue receipt only when the legacy pending record and issue record agree on repository, issue and pending session. It leaves unpromoted or inconsistent records intact. The catalog removes empty pending directories after this command. A missing decision must not trigger `promote-pending`; that command does not create a pending directory when no decision exists.

Remote helpers can check authorization with:

```text
.ai-evo/bin/ai-evo-skills work autopilot check --issue N --attempt attempt-01 --operation push_branch --target-issue N
```

The command returns `allowed: true` with exit code 0, or `allowed: false` and a structured reason with exit code 1. Call it immediately before the remote effect. This is an **authorization** check; the helper must independently validate the branch, remote, ref, OID, and other operation limits. The existing recipe 04 helper uses this legacy form. New helpers should pass `--scope-json` with a versioned resource claim:

```json
{
  "schema_version": 1,
  "issue": 12543,
  "attempt": "attempt-01",
  "operation": "push_branch",
  "target_issue": 12543,
  "target_kind": "branch",
  "target_id": "feature-branch",
  "git": {
    "branch": "feature-branch",
    "remote": "origin",
    "ref": "refs/heads/feature-branch",
    "local_oid": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "expected_remote_oid": "absent"
  },
  "resource_version": "not_applicable"
}
```

For GitHub resources without a Git ref, use `"git": "not_applicable"`, an exact `target_kind` (`issue` or `pull_request`), a `target_id`, and a nonempty `resource_version`. The core validates the claims' shape and delegation scope; the helper must establish their truth against the remote resource. `push_branch` currently requires an absent remote ref. The known Enabu operation names are `issue_update`, `issue_label`, `issue_create_child`, `issue_link_child`, `push_stack`, `pr_submit`, `pr_draft`, `pr_create`, `pr_update`, `issue_comment`, `issue_close`, and `push_atomic_stack`. **All are disabled.** `deploy_write` is outside the delegation. Add an operation to the active allowlist only with a guard at its effect site. A plan may display the state, but the helper must read it again at execution time.

Before each phase transition, the coordinator can call:

```text
.ai-evo/bin/ai-evo-skills work autopilot phase --issue N --attempt attempt-01
```

It returns `ready: true` with exit code 0 or `ready: false` and a reason with exit code 1. It rereads the issue record; it does not select or start a recipe. The Enabu worklog resolver must select the canonical next phase in the same attempt. The coordinator must separately evaluate open decisions, tests, scope changes, remote divergence, and unsupported effects before continuing.

When the workflow finishes or is archived:

```text
.ai-evo/bin/ai-evo-skills work autopilot complete --issue N
```

`complete` prevents re-enabling the same attempt. An issue worklog anywhere below `archive/` cannot be re-enabled, whether it uses the legacy direct path `archive/issue-<N>` or a categorized path such as `archive/generica/issue-<N>` or `archive/release/18.19.0/issue-<N>`. Discovery is local and recursive through real category directories, stops at each `issue-N` root, rejects duplicate issue roots and does not follow symbolic links. A new attempt needs a new explicit decision. The reasons `disabled`, `completed`, `archived_issue`, `stale_attempt`, `attempt_mismatch`, and `target_mismatch` do not authorize remote operations. Do not automatically repeat a failed remote write.

The `.ai-evo-prj` catalog still needs to connect these interfaces to recipes 00/01, remote helpers, and phase coordination. Until then, autopilot does not execute an autonomous workflow.

For a `waiting` activity event, use the existing `work activity note` command with a stable note ID and a structured, secret-free reason in the message. Add a later `progress` note when the reason is resolved. To distinguish the local note from Discord delivery evidence, query:

```text
.ai-evo/bin/ai-evo-skills work activity delivery --issue N --event-id EVENT_ID
```

The report includes `local_event`, `publisher_configured`, `publisher_lock_held`, `activity_muted`, `delivery`, and `message_id`. `confirmed` means the local publisher state records that exact event and its Discord message ID. `local_only`, `pending_confirmation`, `skipped_or_unknown`, and `not_individually_confirmed` do not prove delivery. A configured publisher or a held process lock does not prove delivery either. This command only inspects local evidence; it does not query Discord. Event IDs are scoped to sessions; pass `--session` if an ID occurs in multiple sessions.
