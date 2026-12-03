# Developer work Git synchronization

`work git` periodically synchronizes the developer-owned `.ai-evo-work` repository. The directory must itself be a Git repository with a current branch, upstream, and configured Git commit identity. The application repository is not synchronized by this command.

```bash
.ai-evo/bin/ai-evo-skills work git once
.ai-evo/bin/ai-evo-skills work git start
.ai-evo/bin/ai-evo-skills work git status
.ai-evo/bin/ai-evo-skills work git restart --interval 120
.ai-evo/bin/ai-evo-skills work git stop
```

`start` launches a detached process. `run` runs the same loop in the foreground. The default interval is 60 seconds; `--interval` accepts a positive number of seconds on `start`, `restart`, and `run`. On errors the loop retries with exponential delay up to `--max-backoff` (default 300 seconds). A cycle runs `git pull --rebase --autostash`, restores private permissions on conversation state, stages work repository changes, commits them when present, then runs `git push`. The temporary autostash allows the pull to run with local changes; a conflict still requires manual resolution. The service does not force push. Inspect `.ai-evo-work/integrations/git-sync/runtime/sync.log` if a cycle fails.

The service skips known plaintext connector configuration, Claude sessions, logs, locks, PIDs, and runtime directories. It adds `runtime/`, `*.log`, `*.pid`, and `*.lock` to the work repository's `.gitignore`. If `conversations/runtime/discord.log` or `discord.pid` was tracked previously, the next cycle removes it from the Git index and remote history going forward while retaining the local file. It refuses to commit previously tracked plaintext credentials or staged runtime content. Keep private files ignored in the `.ai-evo-work` repository itself and use a private remote. Git authentication must work unattended for detached operation.
