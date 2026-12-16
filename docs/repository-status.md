# Returning to a repository

Start without remembering a command area:

```bash
.ai-evo/bin/ai-evo-skills
.ai-evo/bin/ai-evo-skills status
.ai-evo/bin/ai-evo-skills info
```

No arguments prints orientation and exits successfully, including before the core
Python environment is installed. `status` and `info` are aliases for one read-only
local report. If the environment is missing, they explain how to open `core wizard`
instead of implicitly downloading dependencies.

The report separates required setup from optional or workflow-specific features:
core/environment, validated catalog, work area and ignore status, selected native
adapter executables, publication links, progression and native human-input MCP
registration when conversation mapping is present. Provider requirements come
from project `setup.yaml`; Discord is optional unless declared required.
Optional checks cover Discord channel settings, conversations and GitHub CLI.
A locally valid configuration does not prove account authentication, permissions,
MCP loading in a running client, remote freshness or a running bridge.

It also shows the current branch, dirty state, interrupted Git operations and
recorded active issue workflows from the shared work area. These issues are not
automatically attributed to the current branch. Existing workflow/progression
readers retain precedence of verified completions over historical activity.
The report does not select or execute the next recipe from partial evidence.
Use the displayed inspection command to inspect the relevant issue.

```bash
.ai-evo/bin/ai-evo-skills status --issue 123
.ai-evo/bin/ai-evo-skills info --format json
```

The JSON envelope has `schema_version: 1`, `scope: local-only`, `repository`, `git`,
`checks` (id, required, status, detail), `workflows` and `next_steps`.
Missing/invalid prerequisites appear as data; a successfully generated report exits
0 even when setup is incomplete. Invalid arguments or an inspection failure exit
nonzero. No files are repaired, no login is attempted, no model runs and no network
is contacted. Git status disables optional index locks and filesystem monitors.

Complete missing configuration explicitly with `core wizard`, `workspace setup`
or `workspace publish` as indicated. Optional features can be enabled later.

Implementation: `repository_status.py`; tests: `tests/test_repository_status.py`.
Run focused tests with `PYTHONPATH=tests:tooling/src .venv/bin/python -m unittest
 test_repository_status test_completed_supervisor_display` (on one shell line).
