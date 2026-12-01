# Claude human-input waits in issue activity

Claude Code can ask for a workspace choice, plan approval, tool permission or other developer input from the
terminal or its IDE integration. `PreToolUse` records `AskUserQuestion` and `ExitPlanMode` waits;
`PermissionRequest` records tool approvals. `Notification` covers permission or elicitation dialogs that have
waited several seconds. A completed tool, failed tool, resolved tool batch or ended session records that the
wait ended. The Discord publisher sends those notes like other activity.
When Claude ends its response with a direct question, the `Stop` hook also records a `waiting` note. This
covers confirmations written in ordinary chat, such as “Do you confirm this push?”, without a tool dialog. The
next `UserPromptSubmit` records that the wait ended. This is a text heuristic: a final question can create
a note even when Claude could continue without an answer, and a request without a final question mark can
be missed.
The hooks never approve or deny a request, and they do not copy shell commands, tool output or secrets into notes.

## Install in each worktree

From the application worktree, run:

```sh
.ai-evo/bin/ai-evo-skills work activity install-claude-hooks
```

This merges eleven hooks into `.claude/settings.local.json`, preserving existing settings. Run it in each
worktree where you use Claude, including worktrees opened in the IDE. Repeating it makes no changes.
Claude Code reads the same project settings in the terminal and JetBrains IDE integration.

## Associate the Claude session with an issue

The hook never guesses an issue from the directory name, branch or newest activity: several issues may share
one `.ai-evo-work`. For a slash recipe invocation containing one issue number, such as
`/acme-recipe-04-implement-github-issue 12543`, `UserPromptSubmit` binds the session before the first workspace
question. A prompt with zero or multiple issue numbers is not bound this way. When Claude runs
`runtime recipe advance` or `runtime command plan` through its Bash tool,
the `PostToolUse` hook reads the returned JSON and binds the native session to its `activity.note_context`
automatically. If Claude receives the plan through another channel, run the following **from Claude's Bash tool**
before a permission request:

```sh
.ai-evo/bin/ai-evo-skills work activity bind-claude --context '<note_context>'
```

Replace `<note_context>` with the exact token from the active plan. Claude Code provides its native session ID
to Bash tools, so the binding is specific to that Claude session, even if other sessions use the same worktree.
Rebind when moving to a different step or issue. A session without a binding produces no approval notes;
an active approval must finish before rebinding. The project Claude entrypoint template explains the manual
fallback. Existing `CLAUDE.md` files need that fallback instruction added manually if desired.
The binding follows the same native Claude session across worktrees that share the same `.ai-evo-work`.
An intervention before either an unambiguous recipe invocation or a plan context is available cannot be
attributed to an issue and is intentionally not recorded.

The hook processes events locally. It reports an approved wait as ended when the tool finishes, and a denied
wait when the tool batch or session ends; it cannot timestamp the exact click on Yes or No. A plain-text question
wait ends when the next user prompt is submitted. If the host does not deliver a `PermissionRequest` event,
the permission dialog itself cannot be reported; the final-question rule applies only to a completed response.
Hook failures are reported on stderr and do not change the permission decision.

## Codex feasibility

Codex also exposes `PermissionRequest` and `PostToolUse` hooks with a native `session_id` in the event payload.
A Codex adapter could reuse the same issue activity feed and explicit session binding. Codex loads trusted
project hooks from `.codex/hooks.json` and requires users to review and trust non-managed hooks before they run.
This Claude implementation does not install Codex hooks or assume that Claude's Bash-only
`CLAUDE_CODE_SESSION_ID` binding mechanism exists in Codex. The Codex binding and its behavior in the IDE
need a separate integration test before enabling it.

References: [Claude Code hooks](https://code.claude.com/docs/en/hooks#permissionrequest),
[Codex hooks](https://developers.openai.com/codex/hooks).
