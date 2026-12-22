# Open recipe 01 question had no answer path

When a project refinement command returned `user-decision-required`, the runner
had to pause before the worklog recorder. The conversation core previously
treated the paused JSON as an ordinary completed skill response. The user had
no registered way to answer in the active issue conversation and resume the
same recipe and attempt.

The core now records one question with its private pause artifact digest,
session and attempt. A text reply or `refine --answer` from the same owner,
adapter and conversation re-invokes only the project mapped refinement recipe.
The catalog verifies the recorded pause before reusing the session. A changed
question, advanced attempt or completed checkpoint rejects replay. Remote
effect gates remain separate.

Focused checks: `tests/test_conversation_refine.py` in core,
`tests/test_refinement_answer.py` and the recipe 01 case in
`tests/workflows/test_initial_workflow_entry.py` in specs-enabu.

Direct Codex and Claude recipe sessions now use `answer_refinement_question` on
the local human-input MCP server. The tool reads the actual `command-paused`
artifact and asks in the active native client. Its answer receipt is bound to
the local Assignee, adapter, MCP session, source digest, recipe session and
attempt. The catalog resolver validates that receipt before replanning. The
native workflow test covers both adapters and a symlinked shared worklog;
`test_native_human_confirmation.py` checks refusal of model-supplied answers
and a Discord-owned question.

After the analysis checkpoint, `record_issue_base` may itself pause on a
structured branch/OID choice. The core now keeps that final-command pause
separate from the earlier open refinement question. `recipe_suffix_resume.load`
checks the original plan, result artifacts, worklog checkpoint, session and
attempt; the runner reuses the verified prefix and retries only the final
command. Discord/CLI resume after `confirm-catalog` (or `resume-base` for a
retry); Codex/Claude use `resume_recipe_suffix`. The base command still
rechecks its snapshot and human choice. Focused checks are
`test_recipe_suffix_resume.py`, `test_conversation_refine.py`,
`test_native_recipe_suffix_resume.py`, and the catalog base gate test.
