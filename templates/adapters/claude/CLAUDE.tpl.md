# Project instructions

Before working in this repository, read `.ai-evo-prj/entrypoint.md` completely and follow its selection and
operating rules.

When a planned command or recipe step provides `activity.note_context`, the installed Claude hooks bind the
session automatically if Claude runs the plan through `runtime recipe advance` or `runtime command plan`.
If the plan arrives through another channel, bind this Claude session before asking for any tool approval:

```sh
.ai-evo/bin/ai-evo-skills work activity bind-claude --context '<note_context>'
```

Use the exact token from the current step. The binding allows the local Claude permission hooks to record
developer approval waits on the correct issue. If no activity context exists, do not infer an issue.
