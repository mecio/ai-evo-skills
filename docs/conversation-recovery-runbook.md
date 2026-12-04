# Operational recovery runbook

`!status` reports local facts and suggests a command only when the records support it. The open recipe stage appears on the Workflow line. A `started` event without an outcome does not prove that the process has stopped. The bot does not infer AI process liveness from activity notes.

| Evidence | `!status` guidance | Check before acting |
| --- | --- | --- |
| Supervisor `interrupted`, consistent assignment and run, no pending turn, stop or input | `!resume` for the Assignee in the owning channel | The catalog checks the worktree, checkpoint and context before continuing the incomplete stage. |
| Stage 04 `incomplete`, `04-implementation-recovery.json` checkpoint consistent with the latest `released` assignment | Another `!resume` for the Assignee in the owning channel | The core checks the checkpoint and assignment chain; the catalog revalidates the worktree, Git and journal. |
| Supervisor `interrupted`, pending question | Answer the question | The response follows the saved profile and question. |
| Supervisor `interrupted`, turn still recorded or stop pending | Check the process or complete recovery | Do not start a second run. |
| Supervisor `interrupted`, inconsistent assignment records | Inspect the worklog | Do not suggest `!resume` until the records are reconciled. |
| Recovery checkpoint missing, expired or inconsistent with the `released` assignment | Inspect the worklog | Do not suggest `!resume` based only on the `incomplete` outcome. |
| Supervisor `active`, conversation inactive | Reconcile the assignment | An `active` record can remain after a stop; `!status` does not certify that the process has died. |
| Activity note with an open stage but no `interrupted` assignment | Inspect the worklog | Do not suggest `!resume` based only on activity notes. |

The core decides whether to suggest a command. The catalog decides how to resume the specific stage and retains its checkpoints. When adding a case observed during a stage, record verifiable evidence, the guard that prevents an unsafe repeat, the action or question for the developer, and a test of the suggestion.
