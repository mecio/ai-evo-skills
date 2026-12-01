# Issue workflow supervisor

The supervisor coordinates an issue workflow by applying declarative policy to structured fields from `acme-cmd-report-github-issue-workflow`. It does not interpret `suggested_invocation`, replace recipe logic, or infer missing authorization.

`config.yaml` defines shared invariants, states, and rules. Files under `profiles/` describe the target, allowed effects, and behavior for each recipe. Recipe-specific policy takes precedence over `default`, but cannot expand the effects allowed by the general configuration.

The initial `supervised-local` profile brings the issue through verified implementation, a local commit, and a clean worktree. It runs recipe 04 with `publish_branch: "false"` and stops before recipes 07 and 08. Each run acquires an exclusive assignment per issue, proceeds in run-to-pause mode, and stores its final summary under `.ai-evo-work/issue-<n>/supervisor/runs/run-<nnn>/`. The boilerplate does not require project-specific reports or publishers. After a final outcome, a project may attach an accessory publisher under the contract in `../post-workflow-publishers.md`; its failure does not alter the already verified workflow outcome.

When explicitly selected, `supervised-draft-prs` enables pushes in recipe 04, publishes the verified stack with recipe 07, and creates or updates draft stacked PRs with recipe 08. Explicit profile selection authorizes `publication_authorized` and `submit_authorized`. Force pushes, ready-for-review conversion, merges, and undeclared remote effects remain prohibited. After draft PR verification, the supervisor stops with outcome `completed-draft-prs`.

The current assignment is recorded in `.ai-evo-work/issue-<n>/supervisor/state.json`; immutable details and history are under `runs/run-<nnn>/assignment.json`. There is no automatic expiration: a supervisor must explicitly release its assignment before returning control. After a crash, an operator manually changes the assignment from `active` to `interrupted`. Only then can another AI, even on a different computer, create the next run. Every resumption creates a new `run-<nnn>`, even when the AI name is the same.

Manual recovery after a crash:

```text
acme-supervisor-github-issue-workflow interrupt --issue 1234 --assignment-id run-001 \
  --interrupted-by mario --reason "Computer crashed during recipe 04"
```

On different computers, the entire `.ai-evo-work/issue-<n>` directory must be transferred or shared before resuming; unsynchronized local copies cannot provide a distributed lock.

Expected invocation:

```text
$acme-cmd-supervise-github-issue-workflow issue="1234" profile="supervised-local"
$acme-cmd-supervise-github-issue-workflow issue="1234" profile="supervised-draft-prs"
```
