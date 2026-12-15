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


The core is the session wrapper. Catalog commands and recipes provide validated
inputs and structured results, including questions; they do not choose UI tools
or output adapters. For direct script commands in an interactive native session,
use the core MCP `execute_catalog_command` tool when available, passing the catalog
command name and its declared inputs. The wrapper validates execution, transports
structured human requests through this active adapter, and formats the result.
If a structured `human_request` of kind `wip-adoption` reaches this native session
through an existing runner, the core `confirm_wip_adoption` bridge handles it in
this same adapter. Never synthesize confirmation arguments, read agent-writable
stdin as consent, or send the user to another channel. If native human input is
unavailable, retain the structured pause and report the missing core adapter setup.
